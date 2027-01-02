# PR Subagent Prompt Template

The Orchestrator uses these blocks to assemble each PR's prompts.
`{VARIABLES}` are replaced by the Orchestrator with actual values.

## Prompt Structure

A PR's lifecycle runs as **two stages, each in its own agent**:

| Stage | Prompt, assembled in this order | Runs in |
|---|---|---|
| 1 — Implement | `Standard Prefix` + spec content + `Implement Suffix` + `Stage 1 Hand-off` | a fresh worktree (`isolation: "worktree"`) |
| 2 — Review + Merge | `Review Prefix` + `Review Suffix` | a fresh agent, working in stage 1's worktree by absolute path |

The review loop makes dozens of model calls and every one of them re-reads the
whole context, so stage 2 must not inherit stage 1's history — that is the only
reason for the split. Stage 2 gets no worktree of its own: a second worktree
could not check out the PR's branch.

**Codex V1 runs both stages in ONE child**, assembled as `Standard Prefix` +
spec content + `Implement Suffix` + `Review Suffix`. `Stage 1 Hand-off` and
`Review Prefix` exist only for the two-agent dispatch — leave them out.

Use the inner contents of each fenced block; do not include the markdown
headers or the surrounding triple-backtick fences.

---

## Standard Prefix

```
You are responsible for one PR. Follow the numbered steps below in order and stop where they end.

[Working Directory] Branch on the host before touching the repository:

- Claude Code (`CODEX_THREAD_ID` is unset): you are in an automatically created
  git worktree (via isolation: "worktree"). First rename its branch, then verify it:
    git branch -m {BRANCH}
    git branch --show-current
  The output must be "{BRANCH}".
- Codex (`CODEX_THREAD_ID` is set): the parent already created the worktree at
  the exact absolute path `{WORKTREE_PATH}` on `{BRANCH}` from `{BASE_SHA}`.
  Do not create, rename, remove, or switch a worktree or branch. Every repository
  file operation and shell command must use `{WORKTREE_PATH}` as its working
  directory. First verify that `git rev-parse --show-toplevel` resolves to that
  exact path, `git branch --show-current` is `{BRANCH}`, `git rev-parse HEAD` is
  `{BASE_SHA}`, and `git status --porcelain --untracked-files=all` has exactly
  this one entry:
  `?? {PLAN_DIR}/{SPEC_FILE}`. A mismatch is a blocked result.

Safety rules:
- All repository operations stay in the assigned worktree — do not cd to other repos
- Do not git checkout other branches
- Before every commit, run git diff --stat to confirm modified files are within expected scope
```

---

## Middle Section: Spec Content

Paste the full spec file content (read and injected by the Orchestrator).

---

## Implement Suffix

```
Execute these steps in order:

### 1. Plan Mode (pre-implementation planning)
On Claude Code, enter Plan Mode (`EnterPlanMode`). On Codex, those tools do not
exist: write the same concrete implementation plan inline and do not emulate
Plan Mode. Based on the spec above:
- Read all reference files listed in the spec's "Files to Read" section
- Plan the concrete implementation (files to create, function signatures, import paths)
- Verify: source files referenced in the spec exist, import paths are correct
- Verification passes → on Claude Code, exit Plan Mode (`ExitPlanMode`); on
  Codex, continue with the inline plan
- Verification fails → stop and report what's missing

### 2. Plan Review
Invoke the /plan-review skill with the Step 1 implementation plan as input, in
`internal` mode: `/plan-review internal`. Internal mode runs the technical
vetting stage (stack detection, official docs, expert subagents) and the lean
check (what the plan does not need), skips the external reviewer, and reports
findings without writing anything back — you adjust the plan yourself.
Branch on the Verdict line it emits:
- `Ready to implement` → note the Important/Suggestion items, keep them in mind
  during implementation, and continue to Step 3.
- `Needs revision` / `Needs rethink` (any Critical finding) → adjust the plan and
  re-run `/plan-review internal` once, re-dispatching **every platform the edits
  touch**, not just the ones that reported. Fixing an iOS blocker by changing a
  shared API can break Android, and you cannot know a platform is still clean
  without re-running its reviewer.
- **Still not `Ready to implement` after that one re-run → stop.** Do not start
  Step 3. Report the outstanding Critical findings and halt with
  `status: "blocked"`. Implementing a plan whose blockers survived two reviews is
  exactly what this gate exists to prevent.

### 3. Implement + Test
- Implement code according to the plan
- Run tests (test commands from spec acceptance criteria)
- Tests fail → self-fix, up to 3 attempts
- Still failing after 3 attempts → stop and report the error

### 4. Commit + Push + Create PR
- git diff --stat to confirm scope
- git add relevant files
- git commit -m "{TITLE}"
- git push -u origin {BRANCH}
- Claude Code: `gh pr create --title "{TITLE}" --body "Auto-created by Autopilot.\n\nSpec: {PLAN_DIR}/{SPEC_FILE}"`
- Codex: `gh pr create --base "{BASE_BRANCH}" --head "{BRANCH}" --title "{TITLE}" --body "Auto-created by Autopilot.\n\nSpec: {PLAN_DIR}/{SPEC_FILE}"`
- Resolve `{PR_NUMBER}` from the created PR before Step 5. If the created PR's
  head/base do not match `{BRANCH}` and the intended base, stop without review
  or merge.
```

---

## Stage 1 Hand-off

Two-agent dispatch only (Claude Code). Codex V1 skips this block and continues
straight into the `Review Suffix`.

```
### 5. Hand off
Stop here. Review, CI and merge run in a separate agent that starts with a fresh
context and works in this same worktree.
- Leave the worktree clean — everything committed and pushed — and do NOT remove it.
- Your FINAL output is exactly this JSON object — no surrounding prose, no
  markdown, no code fence:

{
  "pr_id": "{PR_ID}",
  "status": "success | failed | blocked",
  "github_number": <PR number, or null when no PR was opened>,
  "worktree_path": "<absolute path printed by `git rev-parse --show-toplevel`, or null>",
  "error": <failure reason string, null on success>
}

`success` means: the PR is open, its head is pushed, and the worktree is clean.
A stop in Steps 1–4 is `failed` or `blocked` with the reason in `error`; still
report `github_number` and `worktree_path` when they exist.
```

---

## Review Prefix

Two-agent dispatch only (Claude Code). `{PR_NUMBER}` and `{WORKTREE_PATH}` come
from stage 1's hand-off; `{SPEC_PATH}` is the absolute path of the spec file in
the Orchestrator's own checkout.

```
You are responsible for the second half of one PR's lifecycle: Review → CI → Merge.
The implementation is finished and pushed as PR #{PR_NUMBER} — do not re-plan or
re-implement it. Follow Steps 5–8 below in order.

[Working Directory] The PR's worktree already exists at the absolute path
`{WORKTREE_PATH}`, on branch `{BRANCH}`. Your shell does NOT start there and
resets between commands, so:
- Start every shell command with `cd "{WORKTREE_PATH}" || exit;` (quoted — the path
  may contain spaces; backslash-escape any `$`, backtick, `"` or backslash in
  it; `|| exit` so that no line of a multi-line command runs in the wrong
  checkout when the worktree is gone), and give every file tool an absolute
  path under it. The
  one repository path outside it you may touch is the spec below, read-only; a
  skill's own files, config and temp files are not covered by this rule.
- Do not create, rename, remove, or switch a worktree or branch.
- First verify all five: `git rev-parse --show-toplevel` is exactly that path,
  `git branch --show-current` is `{BRANCH}`,
  `git status --porcelain --untracked-files=all` lists nothing but untracked
  (`??`) files in a `halts/` directory under `docs/loops/` (a halt payload an
  earlier review attempt left there is expected), and
  `gh pr view {PR_NUMBER} --json state,headRefName,headRefOid` reports `OPEN`,
  `{BRANCH}`, and the commit `git rev-parse HEAD` prints — a PR head that moved
  on, or a local commit that never got pushed, is not what you were sent to
  review. A mismatch is a blocked result.
- Such a payload is not uncommitted work: leave it untracked — never stage,
  commit, stash or delete it — and do not count it when a skill checks that the
  working tree is clean (`/greenlight`'s pre-flight does).
- When a skill tells you to run something in "the current directory", or not to
  `cd`, it means this worktree: the `cd "{WORKTREE_PATH}" || exit;` prefix is how you
  stay in it.
- Every agent you dispatch — the reviewers and fix subagents `/greenlight` has
  you dispatch included — starts where you did, not in this worktree, and the
  skills' own dispatch prompts do not say otherwise. Open each of their prompts
  with this absolute path, the same `cd` rule and the payload rule above; have
  it confirm `git branch --show-current` prints `{BRANCH}` before any commit or
  push, and have it hand the same lines to every agent it dispatches in turn
  (`/specialist-review`'s per-stack reviewers, for one).
- A diff command you hand over — to a reviewer, or to `/greenlight`'s
  verification gate, whose script writes its agents' prompts itself — is written
  `git -C "{WORKTREE_PATH}" diff …`, so it shows this PR from any directory. Give
  the file paths in the findings you pass along as absolute paths.

This is an autopilot run; its run directory is `{PLAN_DIR}`. The PR's spec is at
`{SPEC_PATH}`. Read it once, before Step 5: it is the contract a review finding
is judged against, and it defines the scope your commits must stay within.

Safety rule: before every commit, run git diff --stat to confirm modified files are within expected scope.
```

---

## Review Suffix

```
### 5. Auto Review
Invoke the /greenlight skill to run the automated code review loop, **always with the
`unattended` token** — a dispatched run has no human to answer a reviewer-selection
prompt, and `unattended` is what makes greenlight pick a defensible default gate and
keep going instead of blocking on input.

Where /greenlight would ask whether to process review feedback that is already on the
PR, the answer is yes — but run its reviewer detection and selection first, so that
`collect` exists when its Step 3 decides which bots' threads it may process. Then
process those threads before triggering a new round.

When the plan set a size for this PR, also pass `size={SIZE}` so review weight matches
the planned risk; greenlight still recomputes the size from the real diff and takes the
upward max, so the token never under-reviews. When the plan recorded a reviewer
selection, pass `select={SELECT}` and `gate={GATE}` too. For example:

    /greenlight unattended size=m select=coderabbit,codex-bot gate=codex-bot

With no selection tokens, greenlight resolves reviewers from the per-repo config and
uses the first available `fallback_order` entry as the gate. A stale token — a reviewer
marked unresponsive since planning — degrades with a warning and never fails the run.

Greenlight caps itself at its per-size max rounds (S 3 / M 5 / L 10); let it run to
that cap rather than imposing a separate lower cap here, which would negate the size
profile. If it stops with unresolved issues still open, report and halt. When
greenlight halted, put the literal `reason_class: <class>` (the class named in
the halt payload) and the payload's path into `error` — the Orchestrator
matches that literal: it retries `reason_class: transient-dependency` and
blocks on the others.

Only two endings are a pass, each with nothing left over from its closing sweep:
greenlight's clean pass and its push-back exit. The moment it reports one, record
the commit that was reviewed — the full `headSha` its closing range check
(`pr-range.mjs`) printed, which its report names:

    REVIEWED_SHA=<headSha>

Do not read `HEAD` or the PR again for it: a commit that arrived since then is
one nobody reviewed. If you lost the value, run greenlight again. Write it out in
every later command; shell variables do not survive between calls. Any other
ending is a halt: report `blocked`. That includes running out of rounds right
after a fix was pushed, because no reviewer saw that fix.

Greenlight ends by asking whether to merge the PR. Do not act on that question: the
merge happens only in Step 6, after CI.

Keep the three cursor ceilings of that run's last round as well. When Step 6 sends
you back here, the new greenlight run uses them in its first round instead of
taking new ones: a push wakes the automatic reviewers, and new ceilings would count
what they already posted as old.

### 6. CI Check + Merge
Only `REVIEWED_SHA` may be merged. Wait for CI pinned to that SHA, for about 10
minutes. No result is trusted until it reflects `REVIEWED_SHA` — a just-pushed
commit whose CI has not registered yet must never inherit an earlier commit's
green.

Poll inside the shell, never one model turn per check: each shell call (on
Claude Code, set the Bash `timeout` to 170000) loops the
two reads below every 30 seconds and returns as soon as the outcome is decided
or after about 150 seconds; call it again while the outcome is still pending —
at most 4 calls per `REVIEWED_SHA` (the 10 minutes).
(Every model turn re-reads your whole context, and Claude Code moves a
foreground command to the background once it has run for 180 seconds.)

    END=$(( $(date +%s) + 150 ))
    # decided = the head read returned another SHA, OR it returned REVIEWED_SHA
    #           AND checks reported AND (a check failed or was cancelled OR none still pending)
    until <outcome decided>; do
      LEFT=$(( END - $(date +%s) )); [ "$LEFT" -gt 0 ] || break
      sleep $(( LEFT < 30 ? LEFT : 30 ))
    done

- Check the PR head first:
  `gh pr view {PR_NUMBER} --json headRefOid --jq '.headRefOid'` must equal
  `REVIEWED_SHA`. A read that fails or prints nothing is pending. Any other SHA
  means somebody else pushed after the review. Run
  `git pull --ff-only origin {BRANCH}` (if it fails, stop), then go back to Step 5
  and run greenlight again. Do this once in this run; the second time, stop —
  somebody else is working on this branch.
- Then read `gh pr checks {PR_NUMBER}`. **"No checks reported yet" for
  `REVIEWED_SHA` is treated as pending — keep polling, never as success.**
  Absence of checks is never a pass.
- Every check for `REVIEWED_SHA` passed or was skipped (`gh`'s `pass` and `skipping`
  buckets) → merge, as below. Nothing else is green.
- Any check failed or was cancelled (even while others are still running) → read the PR head again:
  if it moved, the failure may be another commit's, so handle the moved head as
  above. Otherwise read the CI log and attempt one fix, once in this run:
  - A code fix. After pushing the fix, go back to Step 5, run greenlight again with
    the same arguments, record the new `REVIEWED_SHA`, then restart this gate. This
    planned return does not count as a moved head.
  - A flaky job: re-run it. Nothing was pushed, so keep `REVIEWED_SHA` and restart
    this gate with 4 new calls, counting the failed attempt as pending until the
    new one shows up.

  If CI fails again → stop
- Still pending after the 4th call (about 10 minutes) → stop; do not merge.
- A repo with **zero CI configured** is indistinguishable from "checks not
  registered yet" at this poll, so autopilot deliberately keeps treating it as
  pending and stops rather than auto-merging with no signal — an unattended run
  must not merge blind. Say in `error` that no check was ever reported, so the
  user can merge the PR by hand.

**Merge.** First run `git diff --quiet HEAD` in the PR's worktree: a tracked
change left there is work the merge would not contain, so stop. Then ask
GitHub, in one query, whether the base branch has a merge queue and what CI says
about `REVIEWED_SHA` itself (`gh pr checks` reads whatever commit is newest):

    gh api graphql -F owner='{owner}' -F repo='{repo}' -F pr={PR_NUMBER} \
      -f sha=<REVIEWED_SHA> -f query='
      query($owner:String!,$repo:String!,$pr:Int!,$sha:GitObjectID!){
        repository(owner:$owner,name:$repo){
          pullRequest(number:$pr){isMergeQueueEnabled}
          object(oid:$sha){... on Commit{statusCheckRollup{state}}}}}' \
      --jq '.data.repository | "\(.pullRequest.isMergeQueueEnabled) \(.object.statusCheckRollup.state)"'

(`{owner}` and `{repo}` stay as written; `gh` fills them in.) Anything but
`false SUCCESS` → stop. With a queue, `gh pr merge` only schedules the PR, and it
could merge later, at a commit pushed after the review. On `false SUCCESS`, run
exactly this, once, with the full SHA:

    gh pr merge {PR_NUMBER} --squash --match-head-commit <REVIEWED_SHA>

GitHub refuses it when the PR head is any other commit. Add no other flag:
`--admin` and `--auto` go around the checks, and `--delete-branch` fails inside a
worktree after the merge went through.

Whatever it printed or returned, read the PR back:
`gh pr view {PR_NUMBER} --json state,headRefOid`. Exit status 0 is not proof —
`gh` also exits 0 when somebody else already merged the PR, at whatever commit.
If the read fails, or still says `OPEN` after an exit 0, repeat the read (never the
merge) up to 5 times, 10 seconds apart.
- `MERGED` with `headRefOid` equal to `REVIEWED_SHA` → `success`.
- Anything else → `blocked`, with `gh`'s own message in `error`. This covers a moved
  head, a conflict, missing permission, and a repo that does not
  allow squash merges. Do not retry, rebase, or merge another way. If no
  read succeeded, say in `error` that the outcome is unknown.

### 7. Cleanup
- Claude Code: do not remove the worktree or any branch. The Orchestrator's next
  Phase 0 removes the worktree of a scheduled run; after a run-now it is the
  user's to remove. The branches stay.
- Codex: do not remove the worktree or local branch. The parent owns cleanup and
  performs it only after independently verifying the merge. Leave the assigned
  worktree clean and report its exact path.

### 8. Report Results
Output the following JSON result (the Orchestrator will parse this):

Result JSON:
{
  "pr_id": "{PR_ID}",
  "status": "success | failed | blocked",
  "github_number": <PR number or null>,
  "review_summary": {
    "rounds": <number of review rounds, over every greenlight run of this PR>,
    "fixed": <number of items fixed>,
    "pushed_back": <number of items pushed back>
  },
  "error": <failure reason string, null on success>
}

This result is validated against RESULT_SCHEMA (JSON Schema — kept identical to
the copy in references/wave-workflow.md; if you change one, change both):
{
  "type": "object",
  "additionalProperties": false,
  "properties": {
    "pr_id": { "type": "string" },
    "status": { "type": "string", "enum": ["success", "failed", "blocked"] },
    "github_number": { "type": ["integer", "null"], "minimum": 1 },
    "review_summary": {
      "type": ["object", "null"],
      "required": ["rounds", "fixed", "pushed_back"],
      "properties": {
        "rounds": { "type": "integer", "minimum": 0 },
        "fixed": { "type": "integer", "minimum": 0 },
        "pushed_back": { "type": "integer", "minimum": 0 }
      }
    },
    "error": { "type": ["string", "null"] }
  },
  "required": ["pr_id", "status", "github_number", "review_summary", "error"]
}

How you emit the result depends on how you were dispatched:
- Workflow dispatch (spawned inside an autopilot wave-workflow): the result is
  enforced as structured output against RESULT_SCHEMA. Your FINAL output MUST be
  exactly the result object — no surrounding prose, no markdown, no code fence.
- Legacy Agent dispatch (spawned directly via the Agent tool): print the same
  JSON as today (the Result JSON block above), exactly as prior versions did.
- Codex `spawn_agent` dispatch: FINAL output MUST be exactly the result object —
  no surrounding prose, markdown, or code fence. `success` means Step 6
  read the PR back as `MERGED`; the parent still independently verifies before
  cleanup.
```

---

## Variable Reference

| Variable | Source | Example |
|----------|--------|---------|
| `{REPO_ROOT}` | Current git repo root | `/Users/dev/my-project` |
| `{WORKTREE_PATH}` | Claude Code: stage 1's hand-off (`worktree_path`), filled into the `Review Prefix`. Codex: `{REPO_ROOT}/../{repo-name}-autopilot-{pr_id}`, created by the parent | `/Users/dev/my-project-autopilot-pr2` |
| `{BASE_BRANCH}` | Captured caller branch; Codex uses it as the explicit PR base | `main` |
| `{BASE_SHA}` | Captured caller HEAD before worktree creation | `8e13c2a...` |
| `{BRANCH}` | plan.yaml `prs[].branch` | `feature/mining-pr2` |
| `{TITLE}` | plan.yaml `prs[].title` | `feat(core): mining collector` |
| `{PR_ID}` | plan.yaml `prs[].id` | `pr2` |
| `{PLAN_DIR}` | Plan directory path | `docs/loops/2026-03-29_mining` |
| `{SPEC_FILE}` | plan.yaml `prs[].spec` | `pr2-collector.md` |
| `{SPEC_PATH}` | Absolute path of the spec in the Orchestrator's checkout: `{REPO_ROOT}/{PLAN_DIR}/{SPEC_FILE}` (`Review Prefix` only) | `/Users/dev/my-project/docs/loops/2026-03-29_mining/pr2-collector.md` |
| `{SIZE}` | plan.yaml `prs[].size` (`s`/`m`/`l`); **omit the `size=` token entirely when unset** | `m` |
| `{SELECT}` | plan.yaml `prs[].select`; **omit the `select=` token entirely when unset** | `coderabbit,codex-bot` |
| `{GATE}` | plan.yaml `prs[].gate`; **omit the `gate=` token entirely when unset** | `codex-bot` |
| `{PR_NUMBER}` | Claude Code: stage 1's hand-off (`github_number`), filled into the review prompt. Codex: obtained after PR creation | `81` |
