---
name: autopilot
description: |
  PR orchestration planner. Reads a task file, discusses PR splitting strategy
  with the user, produces plan + spec files, and either dispatches a worktree
  subagent in the current session (single PR, run now) or schedules execution
  via cron (multi-PR, or single-PR scheduled). Use when the user wants a task
  implemented, reviewed, and merged automatically — whether the scope fits in
  one PR or needs to be split. Triggers: "autopilot", "orchestrate", "batch
  implement", "split into PRs and run", or when the user provides a todo/spec
  and wants unattended PR execution.
---

# Autopilot

## Host profile

Before any other action, check whether `CODEX_THREAD_ID` is set and keep that
host profile for the whole run:

- **Claude Code:** the existing single-PR, multi-PR, run-now, and scheduled
  contracts below remain unchanged.
- **Codex V1:** only a single PR executed now from an up-to-date `main` branch
  is supported. If the natural plan needs multiple PRs, the caller is not on
  `main`, or the user asks to schedule the run, stop before writing artifacts,
  creating a worktree or PR, or spawning a child. Explain that stacked PRs,
  multi-PR waves, and scheduling are not shipped on Codex yet. Never emulate
  Claude's Workflow, Agent isolation, or Cron tools.

Planning phase for automated PR orchestration. Reads a task file, discusses splitting
strategy with the user, produces plan + spec files, and then either schedules execution
or dispatches inline (single-PR, run now).

This skill handles **planning** plus the **single-PR + run-now** dispatch. The
**scheduled** path (single-PR or multi-PR) hands off to the Orchestrator prompt
triggered via cron (see `references/orchestrator.md`).

## Flow Overview

```text
User provides todo file
  ↓
Step 0: Verify dependency skills are available
Step 1: Understand the task
Step 2: Plan PR(s) — natural split is 1 PR (single-PR branch) or N PRs (multi-PR branch)
Step 3: Write artifacts (varies by mode — see Step 3 table)
Step 4: User confirmation (single-PR adds a run-now / schedule choice)
Step 5: Execute
         ├─ Single-PR + run now  → inline-dispatch a worktree subagent in this session
         ├─ Single-PR + schedule → CronCreate → orchestrator (loop with N=1)
         └─ Multi-PR             → CronCreate → orchestrator
```

## Step 0: Verify Dependency Skills

Before proceeding, confirm that the execution-phase skills are available.

**Co-packaged in `solopreneur`** (always present alongside this skill —
no runtime check needed):
- `/greenlight` — Automated PR review loop
- `/plan-review` — Pre-implementation plan review (called by PR subagent
  after planning, in `internal` mode)

**External dependency** (must be verified at runtime):
- `/merge-pr` — PR merge workflow

Verification: check if `/merge-pr` appears in the current available skills
list (system-reminder). If it's missing, stop and tell the user what needs
to be installed.

On Codex, all three dependencies are part of the filtered publication. Verify
that `/greenlight`, `/plan-review`, and `/merge-pr` all appear in the current
available-skills list; if any is absent, stop before side effects and report the
missing skill. Do not substitute an unpublished sibling skill.

## Step 1: Understand the Task

**Input**: File path provided by the user (typically in `todos/backlog/` or `todos/doing/`)

1. Read the todo file
2. Read related codebase context (architecture docs, specs, existing code)
3. Summarize in one paragraph: "What this task does, which modules are affected,
   what the expected output is"
4. Confirm understanding is correct before proceeding to Step 2

If the todo lacks specificity (missing technical details, no clear acceptance criteria),
work with the user to fill in gaps before continuing.

## Step 2: Plan PR(s)

Based on the task content, propose a PR splitting strategy. The same principles
apply whether the result is 1 PR or N PRs:

1. **Splitting principles**:
   - Each PR should touch non-overlapping files where possible (enables parallelism)
   - Import dependencies require sequential ordering
   - Tests go in the same PR as their implementation
   - Documentation updates go in the final PR

2. **The resulting PR count branches the rest of the flow**:
   - Natural split is **1 PR** → single-PR sub-flow (descriptor below; no
     dependency graph, no parallel-safety check, no batch loop)
   - Natural split is **≥2 PRs** → multi-PR sub-flow (full dependency graph
     + parallel-safety validation)

The user can flip between branches at any time. If the natural split is 1 PR
but the user pushes back ("split it into 2"), restart Step 2 in multi-PR mode.
The reverse is also true.

### Single-PR descriptor (split = 1 PR)

Output a single PR descriptor instead of a graph:

```text
PR
  title:    feat(scope): <summary>
  branch:   feature/<short-name>
  files:
    - path/a.py (new)
    - path/b.py (modified)
  subagent: ai-engineer
  type:     code   # code | docs
  size:     m      # optional — S/M/L review hint for /greenlight (upward-only); omit to auto-classify

Reason: scope is contained to a single module / single purpose, no split needed.
```

`subagent` accepts the same values as multi-PR (see the multi-PR list below:
`ios-dev / android-dev / ai-engineer / neo4j-dev / marketer / designer`).

What is **dropped** in single-PR mode: dependency graph rendering, parallel
safety check, batch loop planning. Proceed to Step 3.

### Multi-PR descriptor (split ≥ 2 PRs)

For each PR, list:
   - Short title
   - Files to create/modify (paths)
   - Dependencies on other PRs
   - Required subagent type (ios-dev / android-dev / ai-engineer / neo4j-dev / marketer / designer)
   - Optional review size (`s` / `m` / `l`) — the S/M/L hint passed to `/greenlight`; omit to let it auto-classify from the diff

**Validate the dependency graph**:
   - For PRs declared parallel: confirm file paths don't overlap
   - For dependent PRs: confirm the dependency actually creates the required modules
   - Check for circular dependencies

**Present the dependency graph** for user confirmation:
```text
PR1 (models) ──→ PR3 (router, depends on PR1)
PR2 (worker) ──→ PR4 (docs, depends on all)
     ↑
Can run parallel with PR1
```

Proceed to Step 3 after user confirms.

## Step 3: Write Artifacts

**When to write — read this first:**

- **Multi-PR**: write artifacts now, then proceed to Step 4.
- **Single-PR (either run now or schedule)**: do **not** write any artifacts in
  this step. Defer all writes until after the user confirms execution mode in
  Step 4. This avoids leaving half-written `plan.yaml` / `state.json` / spec
  files on disk if the user cancels at the confirmation gate.

Output location is `docs/loops/<YYYY-MM-DD>_<short-name>/` — same convention regardless
of mode. What gets written depends on mode:

| Mode | Files written |
|---|---|
| Single-PR + run now | `pr1-<short>.md` only |
| Single-PR + schedule | `plan.yaml` (1 PR entry) + `state.json` + `pr1-<short>.md` |
| Multi-PR | `plan.yaml` + `state.json` + `pr1-<short>.md`, `pr2-<short>.md`, … |

On Codex run-now, hold the approved spec content in memory at this point. Step
5 creates and verifies the explicit worktree first, then writes the one spec
file inside that worktree. Do not write it in the caller's checkout: an
uncommitted parent-only file is invisible to a git worktree and would be left
behind after the PR lifecycle.

**Spec naming**: always `pr1-<short>.md`, `pr2-<short>.md`, … — the same convention
regardless of mode. Single-PR uses `pr1-<short>.md` (not `spec.md`) so that
`references/schemas.md` needs no exception, and a mid-flow pivot ("actually let's
add a PR2") doesn't require renaming the existing file.

Example tree (multi-PR):

```text
docs/loops/2026-03-29_mining-queries/
  ├── plan.yaml
  ├── state.json
  ├── pr1-models.md
  ├── pr2-worker.md
  └── pr3-router.md
```

### plan.yaml

Read `references/schemas.md` for the full plan.yaml schema. In single-PR + schedule
mode, `prs:` legitimately has one entry — no special handling needed. Key fields:

```yaml
name: "Short name"
source_todo: "todos/doing/xxx.md"
prs:
  - id: pr1
    branch: feature/xxx-pr1
    title: "feat(scope): description"
    type: code          # code | docs
    size: m             # optional — S/M/L review hint for /greenlight (upward-only); omit to auto-classify
    subagent: ai-engineer
    depends_on: []
    spec: pr1-models.md
    files:              # optional — used for the wave overlap check; omit to derive from spec
      - path/to/new_file.py
      - path/to/existing_file.py
```

### Spec Files

One .md file per PR. Format:

```markdown
# PR Title

## Requirements
- What to do (functional description, not pseudo code)
- Constraints (e.g., no dependency on FooService, all methods sync)

## Files to Read
- path/to/reference1.py (understand existing structure)
- path/to/reference2.py (reference this pattern)

## Files to Create/Modify
- path/to/new_file.py — description
- path/to/existing_file.py — what to modify

## Acceptance Criteria
- [ ] Test command: `cd xxx && uv run pytest tests/test_xxx.py -v`
- [ ] Specific verifiable condition 1
- [ ] Specific verifiable condition 2

## Notes
- Technical decision reminders (if any)
- Known pitfalls (if any)
```

Specs describe **what to do + how to verify completion**, not pseudo code.
Let the implementation subagent decide how to write the code.

### Spec quality gate (acceptance criteria)

Step 3 is where a fuzzy goal gets compiled into a loop contract, so gate the
acceptance criteria **before writing the spec**. This is a lightweight checklist
prompt — **no subagent**; the real enforcement is greenlight's verifier loop (see
`../greenlight/SKILL.md` "Inner verify loop"). Run it inline:

- **Every acceptance criterion must be an executable command or a verifiable
  assertion.** An executable command is something a shell can run and pass/fail on
  (`cd x && uv run pytest tests/test_x.py`, `grep -n "reason_class" file.md`); a
  verifiable assertion names an observable state or behavior ("stops within 60s of the
  shutdown event"). **Reject vague criteria** — "works correctly", "handles errors
  properly", "the UI looks right" have no verifier — and rewrite them into a command or
  an observable condition before proceeding.
- **`type: docs` PRs are exempt** (prose criteria are checklist assertions a reviewer
  judges, not runnable commands), **BUT cross-check the exemption against the mechanical
  S whitelist** from greenlight's sizing cascade
  (`../greenlight/SKILL.md` → "Mechanical cascade"): the pure-prose whitelist is
  `docs/**` (excluding `docs/loops/**`), `todos/**`, the repo-root `README.md`,
  `LICENSE`, `.gitignore`. If any path in the PR's `files` list falls **outside** that
  whitelist, the self-declared `type: docs` is not trustworthy — **override it to
  `code` (or at minimum flag it)** and apply the gate in full. A `SKILL.md` edit is not
  docs. This closes the gaming path where a mislabeled `docs` type buys both this
  exemption and the sizing PR's S light-review.

### state.json

Initial state (multi-PR or single-PR + schedule; **not** written for single-PR
+ run now, since there is no orchestrator loop to resume):

```json
{
  "status": "pending",
  "plan_dir": "docs/loops/2026-03-29_mining-queries",
  "prs": {
    "pr1": { "number": null, "status": "pending", "worktree": null },
    "pr2": { "number": null, "status": "pending", "worktree": null }
  }
}
```

## Step 4: User Confirmation

### Multi-PR

Present the final plan for user confirmation. Plan review is not run here — each
PR subagent runs `/plan-review internal` at execution time (Step 5):

```text
Plan: 4 PRs
  PR1 (models) + PR2 (worker) → parallel
  PR3 (router) → waits for PR1
  PR4 (docs) → waits for all

Plan review: runs per PR at execution time (`/plan-review internal`)

Schedule for automatic execution? Tell me when you'd like it to run.
```

### Single-PR

Present the plan summary, then directly ask「要現在跑嗎？」：

```text
Plan: 1 PR
  feat(scope): <summary>  (subagent: ai-engineer, branch: feature/<short-name>)
  Files: path/a.py, path/b.py
  Spec target: docs/loops/<YYYY-MM-DD>_<short-name>/pr1-<short>.md

要現在跑嗎？（約 10-30 分鐘，session 會被佔用；不跑的話可以排程）
```

After the user picks, write the artifacts per Step 3's table, then proceed to
Step 5. The Codex run-now exception above writes its spec during Step 5, after
the explicit worktree passes validation.

## Step 5: Execute

| Mode | Path |
|---|---|
| Single-PR + run now | New inline-dispatch path (below) |
| Single-PR + schedule | Existing CronCreate → orchestrator path. Orchestrator reads `plan.yaml` with N=1 and degenerates to a single iteration of the execution loop. |
| Multi-PR | Existing CronCreate → orchestrator path. |

### Single-PR + run now (inline dispatch)

#### Claude Code

1. Read `references/pr-subagent-template.md`. A PR runs as two agents —
   implement, then review in a fresh context — so there are two prompts to
   assemble (the template's Prompt Structure table).
2. Read the spec just written (`pr1-<short>.md`).
3. Resolve dispatch-time template variables:
   - `{BRANCH}`    = `feature/<short-name>`
   - `{TITLE}`     = `feat(scope): <summary>`
   - `{PR_ID}`     = `pr1`
   - `{PLAN_DIR}`  = `docs/loops/<YYYY-MM-DD>_<short-name>`
   - `{SPEC_FILE}` = `pr1-<short>.md`
   - `{SPEC_PATH}` = the absolute path of that spec file in this checkout (review
     prompt only)
   - `{SIZE}`      = the PR's `size` (`s`/`m`/`l`) when the descriptor set one — Step 5
     of the Review Suffix passes it to `/greenlight` as `size={SIZE}`. When unset, drop
     the `size={SIZE}` clause so no token is passed (greenlight then auto-classifies).
   - `{SELECT}`    = the PR's `select` — the planned reviewer selection as a
     comma-separated recipe list. Step 5 passes it as `select={SELECT}`. When the
     descriptor set none, drop the `select={SELECT}` clause entirely.
   - `{GATE}`      = the PR's `gate` — the recipe whose clean pass ends the review
     loop, passed as `gate={GATE}`. Drop the clause when unset, exactly as with
     `{SIZE}`.

   Fill `{SELECT}` / `{GATE}` only from a preference the user actually stated while
   planning. Autopilot does **not** resolve reviewers itself: greenlight owns that
   decision, degrades a stale id with a warning at run time, and falls back to the
   repo's `fallback_order` when neither token is passed.

   Leave `{PR_NUMBER}`, `{REPO_ROOT}`, `{WORKTREE_PATH}` as `{...}` literals. In
   the implement prompt the agent resolves them at runtime; in the review
   prompt `{PR_NUMBER}` and `{WORKTREE_PATH}` are filled from the implement
   stage's hand-off — by the wave script, or by you in the Agent fallback.
4. Assemble the two prompts by concatenating the inner contents of the
   template's fenced blocks (no markdown headers, no triple-backtick fences):
   - **implement prompt** = `Standard Prefix` + the spec content from step 2 +
     `Implement Suffix` + `Stage 1 Hand-off`
   - **review prompt** = `Review Prefix` + `Review Suffix`

   Substitute the variables from step 3 into both.
5. Dispatch — branch on **Workflow tool availability** (check whether a
   `Workflow` tool is present in this session's available tools):

   **Workflow tool available**: dispatch via the wave-workflow template
   (`references/wave-workflow.md`) as a single-PR batch:
   - `args.prs` = one entry: `{ id: "pr1", branch, title, subagent, prompt,
     review_prompt, files }`, where `prompt` and `review_prompt` are the two
     assembled prompts and `files` is this PR's create/modify list from the
     Step 2 descriptor. With one PR the overlap check trivially passes.
   - `args.max_retries` = 2.
   - Invoke the `Workflow` tool with the wave-workflow script and these args. The
     call is **async** (see orchestrator.md Step 2a): it returns a launcher
     response (`{ status, taskId, error? }`); if `error` is set the script failed
     its syntax check — fall back to the Agent path. Otherwise wait for the
     matching `task_notification` completion event and read the workflow result
     from its `output_file`. A `failed` or `stopped` event carries no result, and
     run-now never falls back on its own after a launch. `stopped`: someone
     stopped the run — report that and dispatch nothing. A script that refused
     its arguments (the error names `args.prs`) ran no agent — fix the prompt
     assembly and launch again. Any other failure: report it, with what
     `gh pr list --head <branch>` shows, and stop.
   - `results[0]` from that payload is this PR's result row (fields:
     `references/wave-workflow.md`, "Result mapping") — in-script retries and
     the hand-off between the two agents are already handled.

   **Workflow tool unavailable** (fallback): two Agent calls in sequence. Follow
   `references/orchestrator.md` Step 2b items 1–3 for this one PR — the implement
   agent, the hand-off rules (an incomplete `success` is `blocked`; the PR
   number always stays the hand-off's), then the review agent — skipping only
   its `state.json` writes, since run-now keeps no state.
   An implement stage that ends without opening a PR is dispatched again in a
   fresh worktree, at most 2 more times (orchestrator.md Step 3's fallback
   rule, its check for a leftover PR or branch included, with the count kept in
   this session); once a PR exists, the implement stage is never dispatched
   again.
6. Get the result JSON: `results[0]` from the workflow (Workflow branch), or the
   final result Step 2b arrives at (Agent branch). In either branch, before
   reporting: apply `references/orchestrator.md` Step 3's
   transient-review-halt exception (re-dispatch the review agent, at most
   twice), and confirm a `success` yourself —
   `gh pr view <number> --json state,baseRefName` must report `MERGED`,
   whatever the base. Run-now pulls nothing and has no dependents, so the
   scheduled rule's `main` requirement does not apply here; name the base in
   the report. Take the PR number and worktree path from the result row
   (Workflow branch) or the hand-off (Agent branch), since run-now keeps no
   `state.json`.
7. Print a completion report inline (see "Completion Report" below).

The full lifecycle still runs, split across the two agents defined in
`pr-subagent-template.md`: Plan Mode → `/plan-review internal` → implement + test →
commit + push + `gh pr create` in the implement agent, then `/greenlight` → CI
poll → `/merge-pr` → result JSON in the review agent.

**Failure / interruption (run-now mode)**: there is no `state.json` to resume
from. If the session crashes mid-execution, manual cleanup is required: run
`git worktree list` and `gh pr list` to see what was left behind, then either
finish or close it before re-running `/autopilot` for a fresh attempt. If the
user wants crash recovery, they should pick "schedule" instead.

#### Codex V1

Codex owns the worktree in the parent thread; the child owns only the files and
PR lifecycle inside it. Run these steps only after the user confirmed the
single-PR plan and chose run-now.

1. Set `BRANCH`, `TITLE`, `PR_ID=pr1`, `PLAN_DIR`, and `SPEC_FILE` from the
   approved descriptor. Before writing the spec or spawning a child, execute
   this preflight as one Bash block. Any failure stops with no PR; the block
   removes only a worktree it created itself.

```bash
REPO_ROOT="$(git rev-parse --show-toplevel)" || exit 1
BASE_BRANCH="$(git branch --show-current)"
BASE_SHA="$(git rev-parse HEAD)" || exit 1

if [[ -z "$BASE_BRANCH" || -n "$(git status --porcelain)" ]]; then
  echo "Autopilot requires a clean, attached base branch; stopping before side effects."
  exit 1
fi
if [[ "$BASE_BRANCH" != main ]]; then
  echo "Codex Autopilot V1 requires main because Greenlight evaluates main...HEAD; stacked PRs are not supported."
  exit 1
fi
if [[ "$PLAN_DIR" != docs/loops/* || "$PLAN_DIR" == *..* \
   || "$SPEC_FILE" != pr1-*.md || "$SPEC_FILE" == */* ]]; then
  echo "Autopilot generated an unsafe spec path; stopping."
  exit 1
fi
git check-ref-format --branch "$BRANCH" >/dev/null || exit 1
REMOTE_BASE_LINE="$(git ls-remote --exit-code --heads origin "refs/heads/$BASE_BRANCH")" || exit 1
if [[ "$REMOTE_BASE_LINE" != "$BASE_SHA"$'\t'"refs/heads/$BASE_BRANCH" ]]; then
  echo "Local $BASE_BRANCH is not exactly origin/$BASE_BRANCH; sync it before Autopilot."
  exit 1
fi
if git show-ref --verify --quiet "refs/heads/$BRANCH"; then
  echo "Local branch already exists: $BRANCH"
  exit 1
fi
PUSH_REMOTE_URL="$(git remote get-url --push --all origin)" || exit 1
if [[ -z "$PUSH_REMOTE_URL" || "$PUSH_REMOTE_URL" == *$'\n'* ]]; then
  echo "Codex Autopilot V1 requires exactly one origin push URL."
  exit 1
fi
if git ls-remote --exit-code --heads "$PUSH_REMOTE_URL" "refs/heads/$BRANCH" >/dev/null 2>&1; then
  echo "Remote branch already exists: $BRANCH"
  exit 1
else
  REMOTE_PROBE=$?
  if [[ "$REMOTE_PROBE" -ne 2 ]]; then
    echo "Could not verify that remote branch $BRANCH is absent."
    exit 1
  fi
fi

WORKTREE_PATH="$(dirname "$REPO_ROOT")/$(basename "$REPO_ROOT")-autopilot-$PR_ID"
if [[ -e "$WORKTREE_PATH" ]]; then
  echo "Worktree path already exists: $WORKTREE_PATH"
  exit 1
fi
WORKTREE_RESERVED=0
BRANCH_RESERVED=0
cleanup_new_worktree() {
  local path_clean=1
  if [[ "$WORKTREE_RESERVED" -eq 1 ]]; then
    if git -C "$WORKTREE_PATH" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
      git worktree remove --force "$WORKTREE_PATH" || path_clean=0
    else
      rmdir "$WORKTREE_PATH" 2>/dev/null || path_clean=0
    fi
    [[ "$path_clean" -eq 1 ]] || echo "Cleanup debt: inspect reserved path $WORKTREE_PATH"
  fi
  if [[ "$BRANCH_RESERVED" -eq 1 ]]; then
    if [[ "$path_clean" -eq 1 ]]; then
      git update-ref -d "refs/heads/$BRANCH" "$BASE_SHA" \
        || echo "Cleanup debt: inspect reserved branch $BRANCH"
    else
      echo "Cleanup debt: reserved branch retained: $BRANCH"
    fi
  fi
  return 0
}
if ! mkdir "$WORKTREE_PATH"; then
  echo "Could not reserve worktree path: $WORKTREE_PATH"
  exit 1
fi
WORKTREE_RESERVED=1
if ! git update-ref "refs/heads/$BRANCH" "$BASE_SHA" ""; then
  cleanup_new_worktree
  echo "Could not atomically reserve local branch: $BRANCH"
  exit 1
fi
BRANCH_RESERVED=1
if ! git worktree add "$WORKTREE_PATH" "$BRANCH"; then
  cleanup_new_worktree
  echo "Worktree creation failed; cleanup was limited to this invocation's reservations."
  exit 1
fi
ACTUAL_ROOT="$(git -C "$WORKTREE_PATH" rev-parse --show-toplevel)"
WORKTREE_REAL="$(cd "$WORKTREE_PATH" && pwd -P)"
if [[ "$(cd "$ACTUAL_ROOT" && pwd -P)" != "$WORKTREE_REAL" \
   || "$(git -C "$WORKTREE_PATH" branch --show-current)" != "$BRANCH" \
   || -n "$(git -C "$WORKTREE_PATH" status --porcelain)" ]]; then
  cleanup_new_worktree
  echo "Explicit worktree validation failed; stopping."
  exit 1
fi

# Reject tracked symlinks before mkdir/write can follow them outside the
# assigned worktree. The lexical PLAN_DIR gate above makes these components
# relative and traversal-free.
SPEC_PARENT="$WORKTREE_PATH/$PLAN_DIR"
PATH_CURSOR="$WORKTREE_PATH"
IFS='/' read -r -a PLAN_PARTS <<< "$PLAN_DIR"
for PLAN_PART in "${PLAN_PARTS[@]}"; do
  PATH_CURSOR="$PATH_CURSOR/$PLAN_PART"
  if [[ -L "$PATH_CURSOR" ]]; then
    cleanup_new_worktree
    echo "Spec path contains a symlink; stopping before writing outside the worktree."
    exit 1
  fi
done
if ! mkdir -p "$SPEC_PARENT"; then
  cleanup_new_worktree
  echo "Could not create the spec directory; stopping."
  exit 1
fi
SPEC_PARENT_REAL="$(cd "$SPEC_PARENT" && pwd -P)"
SPEC_PATH="$SPEC_PARENT/$SPEC_FILE"
if [[ "$SPEC_PARENT_REAL" != "$WORKTREE_REAL"/* || -e "$SPEC_PATH" || -L "$SPEC_PATH" ]]; then
  cleanup_new_worktree
  echo "Spec destination is outside the worktree or already exists; stopping."
  exit 1
fi
```

2. The preflight has resolved a new, non-symlinked destination as `SPEC_PATH`.
   Write the approved spec to exactly that path, then require
   `git -C "$WORKTREE_PATH" status --porcelain --untracked-files=all` to equal
   exactly `?? $PLAN_DIR/$SPEC_FILE`. If the write or check fails, remove this
   newly created worktree and branch as in the preflight and stop. Do not create
   `plan.yaml` or `state.json`.
3. Read `references/pr-subagent-template.md` and assemble ONE prompt from its
   Standard Prefix, the full spec content, the Implement Suffix and the Review
   Suffix — Codex V1 runs both stages in the single child, so leave out the
   Stage 1 Hand-off and Review Prefix blocks. Apply the same
   `{SIZE}`, `{SELECT}`, and `{GATE}` rules as the Claude path, and substitute
   `{REPO_ROOT}`, `{WORKTREE_PATH}`, `{BASE_BRANCH}`, `{BASE_SHA}`, `{BRANCH}`,
   `{TITLE}`, `{PR_ID}`, `{PLAN_DIR}`, and `{SPEC_FILE}` with their concrete
   values. Leave only `{PR_NUMBER}` for the child to resolve after PR creation.
4. Inspect the callable `spawn_agent` agent types. Use the descriptor's custom
   specialist only when that exact type is available; otherwise use the
   built-in `worker`. Spawn exactly one child with `fork_turns="none"`, a unique
   task name, and the assembled self-contained prompt. Do not request automatic
   isolation: the absolute worktree already exists and the prompt assigns that
   directory as the child's only file ownership.
5. Wait for the child, giving the user a brief update at least once per minute.
   Its final answer must be one JSON object matching the template's result
   schema. Reject missing fields, extra fields, invalid types, or surrounding
   prose. A `failed` or `blocked` result, invalid output, interruption, or tool
   failure retains the worktree, local branch, and any PR for recovery and
   reports their exact paths/identifiers; never dispatch a replacement child.
6. A child-reported `success` is provisional. Capture `WORKTREE_HEAD` from
   `git -C "$WORKTREE_PATH" rev-parse HEAD`, then poll `gh pr view` for at most
   five 10-second attempts. Require all of: the reported PR is `MERGED`, its
   `headRefName` is `BRANCH`, its `headRefOid` is exactly `WORKTREE_HEAD`, its
   base is `BASE_BRANCH`, and `mergeCommit.oid` is non-null. Fetch the base and
   require the merge commit to be an ancestor of `origin/$BASE_BRANCH`. If any
   check fails, retain recovery state and report failure instead of cleaning up.
7. After verified merge, probe
   `git ls-remote --heads "$PUSH_REMOTE_URL" "refs/heads/$BRANCH"` and inspect
   both its exit status and output. Only a successful empty result confirms the
   child deleted the remote branch; a probe failure is cleanup debt. If the ref
   still equals `WORKTREE_HEAD`, try this conditional deletion once and re-probe:
   `git push --force-with-lease="refs/heads/$BRANCH:$WORKTREE_HEAD"
   "$PUSH_REMOTE_URL" ":refs/heads/$BRANCH"`. A lease failure or surviving ref
   is cleanup debt without changing the verified merge to failure. If the
   remote ref moved to another OID, never delete it automatically; report the
   mismatch for manual inspection. Then
   remove the child worktree without `--force`, delete only the verified local
   child branch, and fast-forward the still-clean caller checkout to
   `origin/$BASE_BRANCH`. Any cleanup or fast-forward failure is likewise a
   warning attached to the verified success. Print the completion report below
   using the validated child result.

The Codex lifecycle is: inline implementation plan → `/plan-review internal` →
implement + test → commit + push + PR → `/greenlight unattended` → exact-head
CI → `/merge-pr` → parent-verified merge and cleanup → structured report.
There are no Codex retries, waves, schedules, Workflow calls, or implicit
worktrees in V1.

### Single-PR + schedule and Multi-PR (CronCreate path)

1. Ask the user for the desired execution time
2. Read `references/orchestrator.md` for the CronCreate prompt template
3. Fill the plan path into the template
4. Create a one-time schedule with CronCreate

```python
CronCreate(
  cron="<user-specified time>",
  recurring=False,
  prompt="<orchestrator.md template, with plan_dir path filled in>"
)
```

5. Remind the user:
   - The schedule is session-only — Claude Code must remain open
   - If the session is interrupted, the orchestrator prompt can be pasted manually to resume (state.json tracks progress)
   - No manual intervention needed during execution (unless blocked)

### Completion Report (single-PR + run now)

On success:

```text
Autopilot Single-PR done
═════════════════════════
✅ #91 feat(scope): <summary> — 2 rounds, fixed 1, pushed back 0
   merged into main
   spec: docs/loops/<YYYY-MM-DD>_<short-name>/pr1-<short>.md
```

**Post-merge acceptance reminder.** Before printing the success report, check
whether the repo's own instructions (`CLAUDE.md` / `AGENTS.md`) define a
post-merge acceptance step — for example a manual end-to-end pass that is run
once the last PR of a multi-PR feature has landed, rather than per PR. If they
do, append one line to the report:

```text
   post-merge acceptance: <the step the repo defines> — last PR of the feature? consider running it now
```

Autopilot only reminds. It never runs that step itself, and it does not fold it
into greenlight or CI — those stay fast and per-PR by design.

On block:

```text
❌ blocked: feat(scope): <summary>
   reason: <error from the result>
   pr: #<github_number>                        (only when the result carries a number)
   worktree: <worktree_path>                   (only when one was reported)
   spec: docs/loops/<YYYY-MM-DD>_<short-name>/pr1-<short>.md
   recovery: an open PR is finished in that worktree (/greenlight, then /merge-pr);
             re-run /autopilot only when no PR was opened
```

## Important Notes

- This skill is interactive — each step requires user confirmation before proceeding
- Todos have typically already been through eng-review; no need to re-evaluate architecture direction, only confirm the PR split is reasonable
- Spec file quality directly determines execution success rate — better to spend extra time writing clearly
