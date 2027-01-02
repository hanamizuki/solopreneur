# Autopilot Staged Dispatch

**Affected skills:** `autopilot` — `references/pr-subagent-template.md`,
`references/wave-workflow.md`, `references/orchestrator.md`, two rows of
`references/schemas.md`, and Step 5 of `SKILL.md`. Codex V1 keeps its single
child; it follows the same `Review Suffix`, so that block's halt report and CI
wait apply there too.

## Problem

Autopilot used to hand one agent a PR's whole lifecycle: plan, implement, open
the PR, run `/greenlight`, wait for CI, merge. The review loop therefore started
inside whatever context the implementation had built up.

A loop's cost is close to `calls × context size × 0.1`: every model call re-reads
the whole context, and a cache read is priced at a tenth of fresh input (cache
write ×1.25, output ×5).
Measured over thirteen autopilot PR agents and six main-session runs from
production transcripts (2026-11-10 to 2026-11-30):

| Quantity | Value |
|---|---|
| Context already present when `/greenlight` starts | median 396k tokens (100k–634k) |
| Model calls inside the review loop | median 86 |
| Review loop's share of the agent's weighted cost | median 49% |
| Same calls replayed without the inherited context (35k floor) | 60% cheaper in total (103.5M → 41.8M weighted) |
| Merge step after one long CI wait | one call re-wrote 635k tokens of cache |

The review loop needs none of that history. `/greenlight` works on any open PR,
its fix work already runs in fresh subagents, and the only implementation
artifact it consults is the spec file.

## Design

A PR runs as **two agents in sequence**:

| Stage | Does | Context |
|---|---|---|
| Implement | Plan Mode, `/plan-review internal`, implement and test, commit, push, open the PR | A fresh worktree; ends with a hand-off |
| Review | `/greenlight unattended`, the CI gate, the merge of the reviewed commit, the result | A fresh agent, working in the implement stage's worktree |

**Hand-off.** The implement stage ends by reporting the PR number and the
absolute path of its worktree. Those two values are filled into the review
prompt. `success` at this point means "PR open, head pushed, worktree clean" —
only the review stage can report a merge.

**Worktree.** The review agent gets no worktree of its own, because a second
worktree cannot check out the PR's branch. It works in the implement stage's
worktree by absolute path, prefixing every shell command with a `cd` into it
that stops the whole command when it fails.
This relies on Claude Code keeping a subagent worktree that contains new commits
(it removes only a clean, commit-less one), and on the session's permissions
letting an agent run a command that begins with a `cd` into that worktree: the
runtime offers no way to set a dispatched agent's working directory, and the
worktree sits under the orchestrator's own checkout. Starting the review agent
in a worktree of its own and moving it across is not an option either: an
isolated agent may write only inside its own worktree, and the runtime refuses
to switch it into another one (checked on the current version). A session that
asks for approval on such commands cannot run the review stage unattended. On entry the review agent checks
that the worktree is the right one, clean, and at the PR's current head.
Untracked halt payloads — files in a `halts/` directory under `docs/loops/` —
do not count: a halted review leaves its payload there, and the retry has to
get past it. The payload stays untracked — never committed — and
the review agent does not count it when `/greenlight` runs its own clean-tree
check either. Agents and scripts the review dispatches start in the
orchestrator's checkout as well, so every prompt it writes opens with the
worktree path, and a diff command it hands over names the worktree itself.

**Spec.** The review prompt carries the absolute path of the spec file in the
orchestrator's checkout rather than its content. The review agent reads it once
before it starts: findings are judged against it, and it bounds what a fix may
touch.

**CI wait.** The review agent waits for CI inside the shell instead of spending
one model turn per check, because every turn re-reads the whole context. One
shell call reads the PR's checks every 30 seconds and returns once the outcome
is decided, or after about 150 seconds; at most 4 such calls are made per
pushed commit.

**Who sequences the stages.**

- *Workflow dispatch:* the wave script chains the two agents per PR. No model
  context is held while a stage runs, and the orchestrator still awaits a single
  wave-completion event.
- *Agent fallback:* the orchestrator dispatches the implement agent, reads its
  hand-off, then dispatches the review agent. The orchestrator is a main session,
  so each completion re-invokes it — it never polls.

**Why not nest the review agent under the implement agent.** Claude Code lets a
subagent spawn subagents up to three layers below the main conversation. Review
already uses two of them (internal reviewers, and the per-stack specialists
`/specialist-review` dispatches), so a nested review agent would push the
specialists past the limit, and the implement agent would also sit idle on a
large context for the whole review. Sequencing at the orchestration level keeps
the depth unchanged.

**Why two stages and not three.** Splitting merge from review would save one more
cold cache re-write, a few percent of a PR's cost, at the price of a second
hand-off. Review's own context is small once it no longer inherits the
implementation.

## Failure semantics

| Situation | Result |
|---|---|
| The call that starts an implement agent throws | Failed, with no further attempt: the throw may have come after the attempt left a branch or a PR. What an earlier attempt reported (a kept worktree) stays in the result |
| Implement agent dies, or fails before opening a PR | Retried in a fresh worktree, up to `max_retries` extra attempts. A later failure that kept no worktree does not erase the path an earlier attempt reported, since that worktree is still on disk; a success always has to name its own. The Agent fallback first checks that the attempt left no open PR of this repository's own — a fork's PR from a branch of the same name is not one — and no branch, local or remote, behind; if it did, the failure is final |
| Implement agent fails after opening a PR | Terminal — a new attempt would collide with the open PR |
| Implement reports success without a PR number or worktree path | Blocked; the review stage is not started |
| Review agent dies, or the call that starts it throws | Failed, carrying the PR number and worktree path; the PR is normally still open — the error says to check — and `/greenlight` can be re-run on it |
| Review reports blocked or failed | Passed through as the PR's result |
| Review reports success | Recorded as merged only after the orchestrator has confirmed with GitHub that the PR is merged — in a scheduled run, into the branch the run pulls before starting dependents; otherwise blocked. A dependent PR never starts on a base that lacks the change |
| Review stops on a `transient-dependency` halt (reviewers down) | The orchestrator waits and re-dispatches the review agent, at most twice, before treating it as a failure — in scheduled and run-now runs alike. Only a review-stage result counts: every workflow row names the stage that produced it, so an implement failure that merely quotes the same words is never retried as a review. The wave is not finished until every such PR has its final result |
| The Agent fallback gets a review result with no PR number | The hand-off's number is kept — the review result never overrides it |
| Review reports success for a different PR number | Blocked — the hand-off's PR is not recorded as merged |
| A wave fails or is stopped after launch | Scheduled runs re-queue a PR only after the same leftover check; a PR whose branch or open PR already exists is blocked. Run-now dispatches nothing again on its own, and a run someone stopped stays stopped |
| A PR's implement or review prompt is missing, blank, or not a string | The wave refuses to launch, before any agent runs. The orchestrator fixes the prompt assembly and launches again instead of falling back to per-PR agents |

A review agent that dies or reports a failure is not retried; only the transient
halt above is, and by the orchestrator rather than the wave script. The Agent
fallback follows the same rules as the wave script: an incomplete hand-off is
blocked, and once a PR exists its failure is final for the run — never re-queued
to `pending`.

The implement stage's PR number is authoritative. A number reported by the
review agent never replaces it, and a success that names a different one is
blocked.

## Codex V1

The orchestration is unchanged. The parent still creates the worktree and
spawns exactly one child, whose prompt is the implement steps followed by the
review steps. The hand-off block and the review prefix belong to the two-agent
dispatch and are left out. The review steps are the `Review Suffix` shared with
Claude Code, so two parts of this design reach the Codex child too: a
greenlight halt's `reason_class` and payload path go into `error`, and the CI
wait is polled inside the shell.

## Verification

- `skills/solopreneur/autopilot/tests/wave-workflow.test.mjs` runs the wave
  script against a mocked Workflow runtime: stage order, placeholder filling,
  the retry and terminal rules above, and that the result schema the script
  enforces is the one the template shows the agent.
- The harness facts the design relies on were checked on Claude Code directly:
  the three-layer nesting limit (documentation), worktree retention after a
  subagent commits, and a non-isolated agent's ability to work in another
  worktree by path.

## Not covered here

- Crash recovery stays at wave granularity. A PR interrupted during review is
  reset to `pending` like any other interrupted PR; resuming at the review stage
  is a possible follow-up now that the hand-off values are recorded in
  `state.json`.
- Shipping the wave script as a file and launching it by path, so the
  orchestrator neither reads nor re-emits it.
- Making the transient-halt retry cheaper or wider. It is a plain re-run:
  `/greenlight` starts from the top, internal review included. A reviewer bot
  the halted run marked unresponsive stays out — an unattended run never
  re-triggers a marked reviewer — so the retry recovers only a failure that
  left no mark, such as a quota window that reopens or a local CLI gate that
  failed.
