# Wave Dispatch Workflow

Script template for dispatching **one wave** of PRs through a single
Claude Code [Workflow](https://code.claude.com/docs/en/workflows) call
(requires Claude Code v2.1.154+, paid plans). The orchestrator uses this only
when a `Workflow` tool is present in its session; otherwise it falls back to
per-PR `Agent` dispatch (see `orchestrator.md` Step 2b).

Moving the deterministic parts into one script call removes the orchestrator's
hand-tracked retry bookkeeping: the per-PR retry loop, the parallel-safety
file-overlap check, the hand-off between a PR's two stages, and schema
validation of each agent's result all run inside the script. Everything that
needs filesystem or git state stays in the orchestrator session — see "What
stays in the orchestrator" below.

**Each PR runs as two agents in sequence** — an implement agent, then a review
agent that starts with a fresh context (see `pr-subagent-template.md`). The
split is about cost, not correctness: the review loop makes dozens of model
calls and each one re-reads the whole context, so it must not inherit the
implementation's history. Measurements and reasoning:
`docs/spec/2026-12-10-autopilot-staged-dispatch.md`.

## Args contract

The orchestrator passes `args` as a real JSON value, exposed verbatim to the
script as the global `args`. **In practice the Workflow tool may deliver `args`
as a JSON-encoded string rather than an object**; the script parses defensively:

```json
{
  "prs": [
    {
      "id": "pr1",
      "branch": "feature/xxx-pr1",
      "title": "feat(scope): description",
      "subagent": "ai-engineer",
      "prompt": "<assembled implement-stage prompt>",
      "review_prompt": "<assembled review-stage prompt>",
      "files": ["path/a.py", "path/b.py"]
    }
  ],
  "max_retries": 2
}
```

| Field | Meaning |
|-------|---------|
| `prs[].id` | Canonical plan id (used for labels and result keying). |
| `prs[].branch` | Target branch name (the implement agent renames its worktree to this). |
| `prs[].title` | PR title; already baked into `prompt`. Part of the contract for parity with plan.yaml — the script itself does not read it (the label uses `id` + `branch`). |
| `prs[].subagent` | Same string the Agent tool takes as `subagent_type`. Used for the implement stage only. |
| `prs[].prompt` | The **implement-stage** prompt, fully assembled: Standard Prefix + spec + Implement Suffix + Stage 1 hand-off (see `pr-subagent-template.md`). |
| `prs[].review_prompt` | The **review-stage** prompt, fully assembled: Review Prefix + Review Suffix — except `{PR_NUMBER}` and `{WORKTREE_PATH}`, which stay as literals. Only the implement stage knows those two values, so the script fills them in from its hand-off. |
| `prs[].files` | Repo-relative create/modify paths for the overlap check. From plan.yaml `prs[].files`, or derived from the spec's "Files to Create/Modify" section when absent. |
| `max_retries` | Extra implement attempts per PR beyond the first (default 2 → up to 3 total). |

## Script behavior, in order

1. **Prompt check.** A PR whose `prompt` or `review_prompt` is not a non-blank
   string throws before any agent runs, so the launch fails instead of opening a
   PR nobody reviews.
2. **Pairwise file-overlap check** across `input.prs`. If any two PRs share a
   repo-relative path, return `{ error: "file-overlap", pairs: [...] }`
   **without dispatching any agent**. The orchestrator then runs the
   overlapping PRs in separate sequential waves.
3. **Dispatch all PRs via `parallel()`**, each through a per-PR chain of two
   stages:
   - **Implement** — `agent(pr.prompt, { isolation: 'worktree', agentType:
     pr.subagent, schema: IMPL_SCHEMA, … })`. It plans, implements, opens the PR,
     and hands off `{ github_number, worktree_path }`; `success` here means "PR
     open, head pushed, worktree clean", not merged. It is re-dispatched only on
     a *clean pre-PR failure* — a `null` return (agent died or was skipped), or a
     non-`success` result that opened no PR — up to `max_retries` extra attempts.
     Any attempt that already opened a PR is terminal: retrying would re-run the
     same branch push / `gh pr create` and collide with the existing PR. An
     `agent()` call that throws is terminal too — the throw may have come after
     the attempt left a branch or a PR — and the row keeps what an earlier
     attempt reported.
   - **Review** — only after an implement `success` that carries both a PR number
     and a worktree path: `agent(<review_prompt with the two values filled in>,
     { agentType: 'general-purpose', schema: RESULT_SCHEMA, … })`. It runs
     `/greenlight`, the CI gate and the merge inside the implement stage's
     worktree. **No `isolation`** — a second worktree could not check out the
     PR's branch. The script never retries it: the PR exists, and while it is
     open `/greenlight` can simply be run on it again. (The
     orchestrator does re-dispatch it after a transient reviewer outage —
     `orchestrator.md` Step 3.) A review agent that dies and an `agent()` call
     that throws are reported alike: `failed`, keeping the PR number and the
     worktree path.
4. **Return** `{ results: [{ pr_id, stage, status, github_number, worktree_path,
   review_summary, error, attempts }] }`. `github_number` and `worktree_path`
   always come from the implement stage; `status` is the review stage's when it
   ran, the implement stage's otherwise — except that a review `success` naming
   a different PR is reported `blocked`.

The return is **dual-shaped**: `{ error, pairs }` when the overlap check
refuses the wave (no agent ran), or `{ results }` otherwise. The orchestrator
branches on whether `error` is present.

## Schemas

Both are `const`s in the script, enforced by the runtime as structured output
(it retries an agent on a mismatch):

- `IMPL_SCHEMA` — the implement stage's hand-off: `pr_id`, `status`,
  `github_number`, `worktree_path`, `error`.
- `RESULT_SCHEMA` — the review stage's Result JSON. It mirrors the copy shown
  to the agent in `pr-subagent-template.md` **exactly**; the two are duplicated
  on purpose (the script has no filesystem access and cannot read that file),
  and `tests/wave-workflow.test.mjs` fails when they drift.

## Result mapping (workflow result → state.json)

The orchestrator consumes each element of `results` and writes state.json
(Step 3). `attempts` counts implement attempts: 1 for a first-try PR, up to
`max_retries + 1` when retries are exhausted.

| Workflow result field | Maps to state.json | Notes |
|-----------------------|--------------------|-------|
| `status == "success"` | PR status → `merged` | Merged path (the review agent merged the PR) — once the orchestrator has confirmed the PR's state is `MERGED` (`orchestrator.md` Step 3). |
| `status != "success"` | PR status → `blocked` | **Final** for the wave — in-script retries already happened; do NOT re-queue to `pending`. One exception: a `transient-dependency` review halt, which the orchestrator re-dispatches first (`orchestrator.md` Step 3). |
| `stage` | — (not stored) | `implement` or `review`: which stage produced the row. Only a `review` row can be a transient review halt (`orchestrator.md` Step 3). |
| `github_number` | `number` | May be non-null even for a blocked PR (it was opened, then stuck). |
| `worktree_path` | `worktree` | Where the PR's worktree is; null when no implement attempt reported one. A blocked PR that has one can be finished there by hand. |
| `review_summary` | `review_summary` | Object or null. |
| `error` | `error` | Failure reason string. |
| `attempts` | `retry_count` = `max(attempts - 1, 0)` | Clamped; the outer null guard reports `attempts: 0` in the rare thunk-throw case. |

## What stays in the orchestrator

The script has **no filesystem, git, or Node.js API access** — it only spawns
agents and shapes their results. So the orchestrator session still owns, around
each Workflow call:

- **state.json writes** — set every dispatched PR to `implementing` only after
  the workflow confirms launch (a `taskId`), then apply the returned `results`
  once the wave completes. state.json is the sole source of progress recovery.
- **`git pull origin main --ff-only`** once per wave, after applying results, to
  absorb the merges from this wave.
- **Worktree cleanup** — leftover worktrees from failed/retried attempts are
  handled by Phase 0 cleanup on the next run; the script adds no cleanup logic.

The Workflow tool is **asynchronous**: the call returns a launcher response
(`{ status: "async_launched", taskId, error? }`) immediately, and the value this
script `return`s (`{ results }`, or `{ error: "file-overlap" }`) is delivered
later as a task-completion event whose `output_file` the orchestrator reads —
see `orchestrator.md` Step 2a. The script just returns the object; it never sees
`taskId` or the event. A script syntax-check failure surfaces as `error` on the
immediate launcher response, and the wave never launches.

Because state.json is written only between waves, crash recovery is at **wave
granularity**: a crash mid-wave resumes by re-running the whole wave from the
last persisted state.

## The script

Exactly one fenced `js` block. It is plain JavaScript, begins with a pure
`export const meta` literal, and runs inside the Workflow runtime's async
wrapper (top-level `await` and `return` are allowed). It uses no `Date.now()`,
`Math.random()`, `new Date()`, filesystem, or Node.js APIs.

```js
export const meta = {
  name: "autopilot-wave",
  description: "Dispatch one wave of PRs: implement each in its own worktree, then review and merge it in a fresh agent.",
  phases: [{ title: "Implement" }, { title: "Review" }]
};

// What the implement stage hands to the review stage. `success` here means
// "PR open, head pushed, worktree clean" — NOT merged. The runtime forces
// structured output and retries the agent on a schema mismatch, so a non-null
// return is always a well-formed object.
const IMPL_SCHEMA = {
  type: "object",
  additionalProperties: false,
  properties: {
    pr_id: { type: "string" },
    status: { type: "string", enum: ["success", "failed", "blocked"] },
    github_number: { type: ["integer", "null"], minimum: 1 },
    worktree_path: { type: ["string", "null"] },
    error: { type: ["string", "null"] }
  },
  required: ["pr_id", "status", "github_number", "worktree_path", "error"]
};

// JSON Schema the review stage's Result JSON is validated against. Mirrors the
// RESULT_SCHEMA block in pr-subagent-template.md exactly — the two MUST stay in
// sync (the script cannot read that file: no filesystem access), and
// tests/wave-workflow.test.mjs compares them.
const RESULT_SCHEMA = {
  type: "object",
  additionalProperties: false,
  properties: {
    pr_id: { type: "string" },
    status: { type: "string", enum: ["success", "failed", "blocked"] },
    github_number: { type: ["integer", "null"], minimum: 1 },
    // ponytail: additionalProperties stays open so a subagent may enrich this
    // (e.g. a `reviewer` key, per schemas.md), but the three core counts are
    // required + non-negative integers so a success result is always well-formed.
    review_summary: {
      type: ["object", "null"],
      required: ["rounds", "fixed", "pushed_back"],
      properties: {
        rounds: { type: "integer", minimum: 0 },
        fixed: { type: "integer", minimum: 0 },
        pushed_back: { type: "integer", minimum: 0 }
      }
    },
    error: { type: ["string", "null"] }
  },
  required: ["pr_id", "status", "github_number", "review_summary", "error"]
};

// The Workflow tool may deliver `args` as a JSON-encoded string instead of an
// object (recurring harness quirk, observed 7/7 times in production) — parse
// defensively before touching any field.
const input = typeof args === "string" ? JSON.parse(args) : args;
const prs = input.prs;
// max_retries is part of the contract, but default it so a missing value can
// never silently collapse the retry loop to zero attempts.
const maxRetries = input.max_retries ?? 2;

// Both prompts are required, as non-blank strings, before anything is
// dispatched. A PR without a usable review prompt would otherwise implement,
// open its PR, and only then fail — leaving an open PR nobody reviews. Prompt
// blocks handed over unjoined (an array) are the likely slip. Throwing here
// fails the launch instead.
prs.forEach(function (pr) {
  [pr.prompt, pr.review_prompt].forEach(function (text) {
    if (typeof text !== "string" || !text.trim()) {
      throw new Error("args.prs[" + pr.id + "] needs both prompt and review_prompt as non-blank strings");
    }
  });
});

// (a) Pairwise file-overlap check. Two PRs that write the same repo-relative
// path cannot run in parallel safely, so we refuse the whole wave before any
// agent spawns and let the orchestrator fall back to sequential handling. A PR
// with no `files` contributes an empty list (never overlaps). The guarantee is
// only as strong as the declared `files`: an agent that edits an undeclared
// path can still collide at merge time.
function sharedFiles(a, b) {
  const setB = new Set(b.files || []);
  return (a.files || []).filter(function (f) { return setB.has(f); });
}

const overlapPairs = [];
for (let i = 0; i < prs.length; i++) {
  for (let j = i + 1; j < prs.length; j++) {
    const shared = sharedFiles(prs[i], prs[j]);
    if (shared.length > 0) {
      overlapPairs.push({ a: prs[i].id, b: prs[j].id, files: shared });
    }
  }
}
if (overlapPairs.length > 0) {
  return { error: "file-overlap", pairs: overlapPairs };
}

// Fill the implement stage's hand-off values into the review prompt.
// split/join rather than replace(): it fills every occurrence, and a worktree
// path can never be read as a `$&`-style replacement pattern.
function fill(template, values) {
  return Object.keys(values).reduce(function (text, key) {
    return text.split("{" + key + "}").join(String(values[key]));
  }, template);
}

// (b) One PR, two stages. The loop lives per PR so one PR's retries never block
// a sibling. `pr_id` is always the canonical plan id (never the model-reported
// one, which could drift); only outcome fields come from the agents.
async function runPr(pr) {
  let attempts = 0;
  let impl = null;
  // Which stage a row comes from. The orchestrator retries a transient review
  // halt, and it must not mistake an implement failure whose error merely
  // quotes the same words for one.
  let stage = "implement";
  function result(status, githubNumber, reviewSummary, error) {
    return {
      pr_id: pr.id,
      stage: stage,
      status: status,
      github_number: githubNumber,
      // Where the PR's worktree is, so the orchestrator can record it and a
      // stuck PR can be picked up by hand. Null when no attempt reported one.
      worktree_path: impl ? impl.worktree_path : null,
      review_summary: reviewSummary,
      error: error,
      attempts: attempts
    };
  }

  // Stage 1 — implement and open the PR. One attempt == one agent() spawn in a
  // fresh worktree. A null return (agent died or was skipped) or a non-success
  // that opened no PR is a clean pre-PR failure and is re-dispatched, up to
  // maxRetries EXTRA attempts. We keep the last NON-null result so a
  // final-attempt null cannot erase a richer earlier one.
  let implThrew = null;
  while (attempts <= maxRetries) {
    attempts++;
    let r = null;
    try {
      r = await agent(pr.prompt, {
        isolation: "worktree",
        agentType: pr.subagent,
        schema: IMPL_SCHEMA,
        label: pr.id + ":" + pr.branch,
        phase: "Implement"
      });
    } catch (e) {
      // agent() itself can throw (the turn's token budget, say). Catch it here,
      // so what an earlier attempt reported — a kept worktree — is not lost to
      // the outer guard, which knows nothing about this PR. A throw also ENDS
      // the attempts: unlike a null return it may come after the attempt pushed
      // its branch or opened its PR, and a fresh attempt would collide with that.
      implThrew = e && e.message ? e.message : String(e);
      break;
    }
    if (r != null) {
      // A later failure that kept no worktree must not erase the path an
      // earlier attempt reported — that worktree is still on disk. Never for a
      // success: it has to name its own.
      if (!r.worktree_path && r.status !== "success" && impl && impl.worktree_path) {
        r = Object.assign({}, r, { worktree_path: impl.worktree_path });
      }
      impl = r;
    }
    // Stop once the outcome is terminal: a success, OR any attempt that already
    // opened a PR (non-null github_number). Retrying a PR-opened attempt would
    // re-run the same `git branch -m` / `gh pr create` and collide with the
    // existing remote branch/PR.
    if (r && (r.status === "success" || r.github_number != null)) {
      break;
    }
  }
  if (implThrew !== null) {
    // Keep the PR number an earlier attempt reported, if any; the worktree
    // path comes from `impl` inside result().
    return result("failed", impl ? impl.github_number : null, null,
      "implement agent threw: " + implThrew + " — check for a branch or PR it left behind");
  }
  if (impl == null) {
    // Every attempt died at the runtime level — synthesize a failed result so
    // the orchestrator still gets a row for this PR.
    return result("failed", null, null, "agent returned null (died or skipped) on all attempts");
  }
  if (impl.status !== "success") {
    return result(impl.status, impl.github_number, null, impl.error);
  }
  // A success must say which PR it opened and where its worktree is — the
  // review stage can do nothing without both. A success missing either broke
  // its contract: surface it as blocked (needs a human) rather than guessing.
  if (impl.github_number == null || !impl.worktree_path) {
    return result("blocked", impl.github_number, null,
      "implement stage reported success without a PR number and a worktree path");
  }

  // Stage 2 — review, CI and merge, in a FRESH agent. The review loop makes
  // dozens of model calls and each one re-reads the whole context, so it must
  // not inherit the implementation's history. No `isolation`: the agent works
  // in the implement stage's worktree by absolute path, because a second
  // worktree could not check out the PR's branch. That relies on Claude Code
  // keeping a subagent worktree that has new commits (it removes only a clean,
  // commit-less one).
  // ponytail: no retry — the PR exists and /greenlight is re-entrant, so a
  // human can resume it; add one if dead review agents turn out to be common.
  stage = "review";
  let review = null;
  let reviewDied = "returned null (died or skipped)";
  try {
    review = await agent(
      fill(pr.review_prompt, { PR_NUMBER: impl.github_number, WORKTREE_PATH: impl.worktree_path }),
      {
        agentType: "general-purpose",
        schema: RESULT_SCHEMA,
        label: pr.id + ":review#" + impl.github_number,
        phase: "Review"
      }
    );
  } catch (e) {
    // agent() itself can throw — e.g. once the turn's token budget is spent.
    // The PR exists either way, so its number must survive: letting this
    // propagate would reach the null guard in (d), which knows no PR number.
    reviewDied = "threw: " + (e && e.message ? e.message : String(e));
  }
  if (review === null) {
    // The agent may have died after merging, so ask for a look at the PR
    // rather than asserting it is still open.
    return result("failed", impl.github_number, null,
      "review agent " + reviewDied + "; check PR #" + impl.github_number +
      " — if it is still open, finish it with /greenlight and merge it by hand once CI is green");
  }
  // The PR number is the implement stage's: it opened the PR, and a
  // model-reported copy from the review stage could drift. But a success that
  // names a DIFFERENT PR is not passed on as a merge of this one — the
  // orchestrator would mark this PR merged and start its dependents.
  if (review.status === "success" && review.github_number != null &&
      review.github_number !== impl.github_number) {
    return result("blocked", impl.github_number, review.review_summary,
      "review agent reported success for PR #" + review.github_number + ", not #" +
      impl.github_number + " — check which PR was merged");
  }
  return result(review.status, impl.github_number, review.review_summary, review.error);
}

// (c) Dispatch every PR concurrently. parallel() is a barrier: it resolves only
// once all PRs settle, so the orchestrator processes the whole wave together —
// writing state.json once and pulling main once. parallel() preserves input
// order, so results[i] lines up with prs[i]; the null guard below relies on it.
const results = await parallel(prs.map(function (pr) {
  return function () { return runPr(pr); };
}));

// (d) Shape the wave result. parallel() yields null for a thunk that threw.
// runPr catches what its own agent() calls throw, so a null here is something
// unforeseen — the row keeps its shape anyway.
return {
  results: results.map(function (r, i) {
    if (r === null) {
      return {
        pr_id: prs[i].id,
        stage: "implement",
        status: "failed",
        github_number: null,
        worktree_path: null,
        review_summary: null,
        error: "wave thunk threw before returning a result",
        attempts: 0
      };
    }
    return r;
  })
};
```

## Notes and known limits

- **Do not remove the `typeof args === "string"` guard** — the Workflow tool
  delivers args as a JSON string in production (see inline comment in script).
- **Retry only clean pre-PR failures**: a `null` return, or a non-success that
  opened no PR, is retried up to `max_retries`; once an attempt opens a PR
  (non-null `github_number`), the result is terminal — retrying would re-run the
  same branch push / `gh pr create` and collide with the existing PR, so the
  orchestrator takes over (a blocked PR can still be finished by hand or by
  re-running `/greenlight` on it). The sandbox forbids `Date.now()` /
  `Math.random()`, so retries are back-to-back with no backoff.
- **Retry can still collide with a half-created PR** (residual): the
  terminal-on-PR-opened rule covers the common case, but a narrow window
  remains — an attempt that pushed `{BRANCH}` and then failed *before* reporting
  a `github_number` (e.g. `git push` succeeded but `gh pr create` failed, or the
  agent died just after pushing) looks like a clean pre-PR failure, so the retry
  re-runs the same branch rename/push and collides with the leftover remote
  branch. Phase 0 cleans local worktrees but not remote branches. A full fix is
  out of scope here — the script has no git access, so the upgrade path is one
  of: make the implement stage's push idempotent (`--force-with-lease` / adopt
  an existing branch), or add a "branch pushed" signal to its hand-off so the
  script hands such an attempt to the orchestrator instead of retrying. The
  Agent fallback has git access and checks before it retries
  (`orchestrator.md` Step 3).
- **Hung agents block the barrier**: `parallel()` resolves only when every PR
  settles, so a stuck agent stalls the wave. This relies on the Workflow
  runtime's own per-agent lifecycle; the script adds no timeout.
- **Overlap is declaration-bound**: the check only compares declared `files`.
  Two agents that both touch an undeclared path can still conflict at merge.
- **No cross-wave scheduling** (future improvement): waves stay
  orchestrator-driven — the script dispatches one barrier'd wave and returns.
  Pipeline-style "PR3 starts the moment PR1 merges" and budget integration are
  explicitly out of scope here.
