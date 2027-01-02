---
name: merge-pr
description: |
  Merge an open PR for the current branch. Refuses to merge when the worktree
  has uncommitted changes, consolidates the branch's plan file (renaming
  the latest Handoff Context section to Final Progress and moving the file
  to done/ in state-machine mode), merges via GitHub CLI, and reports status.
  Also cleans up stale merged-but-not-removed worktrees from prior sessions
  on every Claude Code run. Codex V1 uses a merge-only profile that performs
  no pre-merge plan or worktree mutation.
  Use when the user says "merge", "merge PR", "merge this", or wants to
  land the current branch.
---

# Merge PR

## Host profiles

Before any other action, check whether `CODEX_THREAD_ID` is set.

- **Unset — Claude Code:** run the preflight and Steps 0–6.
- **Set — Codex V1:** use the merge-only profile. Skip Steps 0 and 3 entirely;
  run the preflight and Steps 1, 2, 4, 5, and 6. Do not clean another worktree,
  consolidate or move a plan, create a commit, or push before the CI gate. This
  deliberately omits Claude's plan-state housekeeping so an Autopilot call after
  Greenlight cannot mutate the reviewed head before merge.

Both hosts merge the same way, in Step 5.

## Input: `expect-head <full SHA>` (optional)

`/merge-pr expect-head <40-character SHA>` merges only that commit — the one the
caller had reviewed. Any other PR head stops the run before it changes anything.
The one commit allowed on top is the plan commit Step 3 makes in the same run.
`expect-head` with no SHA after it, or a short one, is an error: stop, do not run
as if it had not been given. So is a base branch that requires a merge queue:
nothing pins the commit that a queue, or auto-merge, lands. Without `expect-head`,
the PR's current head is what gets gated and merged.

## Core Design: Why the Current Session's Own Worktree Cannot Be Deleted

When a Claude Code session starts, it locks a primary working directory. After
each Bash tool call completes, the harness resets CWD back to that path. If the
current session's worktree is deleted mid-session (e.g. via `git worktree
remove`), the next Bash call fails its `cd` before any command runs — the
entire session becomes non-functional.

Solution: **leave your own worktree for the next session to clean up.** Every
`/merge-pr` run scans all worktrees and removes those whose work is provably in a
merged PR, *except* the current session's own worktree. A cleanly merged worktree
is therefore left over only until the next `/merge-pr` run from another session.

---

## Flow

Shell variables do not survive from one tool call to the next. A block that opens
with `: "${NAME:?}"` lists what it needs: assign those at the top of the call,
from what the earlier steps printed. A missing one stops the block. Do not fill
it by guessing or by asking GitHub again.

### Preflight: pin the expected head

Runs on both hosts, before Step 0, because Step 0 already deletes things. Put the
SHA that followed `expect-head` between the first pair of quotes.

```bash
EXPECT_HEAD=""

if [ -n "$EXPECT_HEAD" ]; then
  PR_NOW=$(gh pr view --json state,headRefOid,number --jq '"\(.state) \(.headRefOid) \(.number)"')
  if [ "${PR_NOW% *}" != "OPEN $EXPECT_HEAD" ]; then
    echo "expect-head wants an open PR at exactly $EXPECT_HEAD (a full SHA), found '${PR_NOW:-no readable PR}' — stopping, nothing was changed."
    exit 1
  fi
  MERGE_QUEUE=$(gh api graphql -F owner='{owner}' -F repo='{repo}' -F pr="${PR_NOW##* }" \
    -f query='query($owner:String!,$repo:String!,$pr:Int!){repository(owner:$owner,name:$repo){pullRequest(number:$pr){isMergeQueueEnabled}}}' \
    --jq '.data.repository.pullRequest.isMergeQueueEnabled')
  if [ "$MERGE_QUEUE" != false ]; then
    echo "expect-head needs a base branch without a merge queue, and this one has one or could not be checked (${MERGE_QUEUE:-no answer}) — stopping, nothing was changed."
    exit 1
  fi
fi
echo "EXPECT_HEAD=$EXPECT_HEAD"
echo "PLAN_COMMIT="   # only Step 3 fills this
```

### Step 0: Scan and clean up stale worktrees from prior sessions (Claude only)

On Codex, skip this step. On Claude Code, regardless of whether there is a new
PR to merge, start by cleaning up any worktrees left over from previous
sessions whose branches have already been merged. Skip only the current
session's own worktree.

A worktree goes only when everything in it is provably in a merged PR: no
modified or untracked files, and the branch tip is the head that PR was merged
at. A branch *name* with a merged PR proves nothing, because people keep working
in a worktree after its merge. Anything that cannot be read, or fails, keeps the
worktree. **`Kept` is the final answer for this run:** report it, and do not
follow up with a forced or manual removal, whatever git's own error suggests.
Ignored files, and files git was told not to check (`skip-worktree`,
`assume-unchanged`), do not count as work; git deletes them along with the
worktree.

```bash
CURRENT_WORKTREE=$(git rev-parse --show-toplevel)
MAIN_REPO=$(dirname "$(git rev-parse --git-common-dir)")
PUSH_URL=$(git remote get-url --push origin)   # push here too: `origin` may have more push URLs

# List all worktrees with their branch names, excluding current and main repo.
# Parsed in bash rather than awk: a skill body is not a safe place for `$N` of
# any kind (the harnesses disagree about substituting it — see
# ../../shared/config.sh). Prefix-stripping also keeps paths containing spaces
# intact, and a detached-HEAD worktree emits no `branch` line so it is skipped.
git worktree list --porcelain | while IFS= read -r line; do
  case "$line" in
    "worktree "*) wt_path="${line#worktree }" ;;
    "branch refs/heads/"*) printf '%s\t%s\n' "$wt_path" "${line#branch refs/heads/}" ;;
  esac
done | while IFS=$'\t' read -r wt br; do
  [ "$wt" = "$CURRENT_WORKTREE" ] && continue   # Never delete own worktree (would break session CWD)
  [ "$wt" = "$MAIN_REPO" ] && continue          # Never delete main repo
  [[ "$br" = "main" || "$br" = "master" ]] && continue

  # One query for every state, so a failed call can never read as "no open PR".
  PRS=$(gh pr list --state all --head "$br" --limit 1000 \
    --json state,headRefOid,headRepositoryOwner,headRepository,number \
    --jq '.[] | "\(.state) \(.headRefOid) \("\(.headRepositoryOwner.login)/\(.headRepository.name)" | ascii_downcase) #\(.number)"') \
    || { echo "Kept $wt ($br): could not list its PRs."; continue; }
  # Still open (possibly a reused branch name), or never merged: not stale.
  grep -q '^MERGED ' <<<"$PRS" && ! grep -q '^OPEN ' <<<"$PRS" || continue

  TIP=$(git rev-parse --verify "refs/heads/$br") \
    || { echo "Kept $wt ($br): could not read its branch tip."; continue; }
  MERGED_PR=$(grep -m 1 "^MERGED $TIP " <<<"$PRS") \
    || { echo "Kept $wt ($br): its tip $TIP is not what was merged."; continue; }
  read -r _ _ HEAD_REPO PR_REF <<<"$MERGED_PR"
  CHANGES=$(git -C "$wt" status --porcelain --untracked-files=all) \
    || { echo "Kept $wt ($br): could not read its status."; continue; }
  [ -z "$CHANGES" ] \
    || { echo "Kept $wt ($br): it has modified or untracked files."; continue; }

  # A worktree inside this one usually sits in an ignored directory, so git would
  # delete it too, unsaved files included.
  WORKTREES=$(git worktree list --porcelain) \
    || { echo "Kept $wt ($br): could not list the worktrees."; continue; }
  [[ "$WORKTREES" != *"worktree $wt/"* ]] \
    || { echo "Kept $wt ($br): another worktree lives inside it."; continue; }

  echo "Cleaning up stale worktree: $wt (branch: $br, PR $PR_REF merged)"
  git worktree remove "$wt" \
    || { echo "Kept $wt ($br), at least in part: git stopped with the error above. Its branches stay."; continue; }
  # A push to this same repository, because only git's receiving side checks both
  # things at once: the branch is still at TIP, and no worktree has it checked out.
  # `git branch` and `update-ref` each miss one. `--no-verify`: nothing leaves here.
  git push --quiet --no-verify --force-with-lease="refs/heads/${br}:${TIP}" . ":refs/heads/${br}" \
    || { echo "Kept branch $br: it moved past $TIP, or another worktree has it checked out."; continue; }
  git config --remove-section "branch.$br" 2>/dev/null

  # A branch of that name on origin is not the PR's, even at the same commit.
  # GitHub's names have no case; the URL itself may, so only the comparison drops it.
  [[ "$(tr '[:upper:]' '[:lower:]' <<<"${PUSH_URL%.git}")" == *[/:]"$HEAD_REPO" ]] \
    || { echo "Left origin alone for $br: the PR's branch is in another repository."; continue; }
  # The lease makes the remote do the same comparison.
  REMOTE_REF=$(git ls-remote --heads "$PUSH_URL" "refs/heads/$br") \
    || { echo "Kept remote branch $br: could not read it."; continue; }
  case "$REMOTE_REF" in
    "") ;;                  # already gone
    "$TIP"*)
      git push --force-with-lease="refs/heads/${br}:${TIP}" "$PUSH_URL" ":refs/heads/${br}" \
        || echo "Kept remote branch $br: the delete was refused." ;;
    *) echo "Kept remote branch $br: it is no longer at $TIP." ;;
  esac
done

# Prune stale entries in the worktree registry (directories deleted manually)
git worktree prune -v

echo "=== Step 0 complete ==="
git worktree list
```

### Step 1: Confirm the current PR to merge

Determine the branch name from the current working context. If there is no open
PR for this branch (e.g. the user only wanted stale-worktree cleanup), stop
after Step 0.

```bash
BRANCH=$(git branch --show-current)
# `gh pr view` also answers with a merged or closed PR of this branch.
PR=$(gh pr view --json number,state,headRefOid --jq '"\(.number) \(.state) \(.headRefOid)"' 2>/dev/null)
PR_NUMBER=""
[[ "$PR" == *" OPEN "* ]] && PR_NUMBER="${PR%% *}"

if [ -z "$PR_NUMBER" ]; then
  if [ -n "${CODEX_THREAD_ID:-}" ]; then
    echo "No open PR for the current branch (found: ${PR:-none}) — stopping without changes."
  else
    echo "No open PR for the current branch (found: ${PR:-none}) — cleanup only, not merging."
  fi
  exit 0
fi

echo "Ready to merge: branch=$BRANCH, PR=#$PR_NUMBER"
```

### Step 2: Pre-merge uncommitted-changes check (only runs in a worktree)

Refuse to proceed if the worktree has any uncommitted changes. The new flow
commits everything intentionally, so anything uncommitted here is a mistake
that must be surfaced before merging.

```bash
IS_WORKTREE=$([ "$(git rev-parse --git-common-dir)" != "$(git rev-parse --git-dir)" ] && echo yes || echo no)

if [ "$IS_WORKTREE" = "yes" ]; then
  # Refusal: the new flow commits everything intentionally, so anything
  # uncommitted at this point is unintentional and must be surfaced.
  if ! git diff --quiet HEAD; then
    echo "Worktree has uncommitted changes — refusing to merge."
    echo "Commit or stash first, then re-run /merge-pr."
    exit 1
  fi
fi
```

### Step 3: Consolidate the plan file for this branch (Claude only)

On Codex, skip this step. On Claude Code, resolve the plan file associated with
the current branch, rename the latest Handoff Context section to Final
Progress, delete older same-branch Handoff Context sections, update the status
line, optionally move the file to done/, and commit all of it once.

#### Step 3a: Resolve plan file path

Look through the plan roots for a file whose `Plan-Branch:` line names this
branch; failing that, take the file of the newest handoff commit. Finding none is
normal, since not every branch has a plan. Step 3b then does nothing.

```bash
: "${PR_NUMBER:?}"
# --- solopreneur config helpers (sourced from shared/config.sh) ---
# One real shell file, so no harness rewrites the helpers on the way to the
# shell. Claude Code replaces the ${CLAUDE_SKILL_DIR} token below when it loads
# this body; Codex does not. It is SINGLE-quoted on purpose — it is a load-time
# token, not an environment variable, and letting the shell expand the name
# would source whatever an inherited value happened to point at. Unreplaced, it
# is not a directory, so substitute the absolute path of the directory holding
# THIS SKILL.md — every harness states that path to the model.
SOLO_SKILL_DIR='${CLAUDE_SKILL_DIR}'
[ -d "$SOLO_SKILL_DIR" ] || SOLO_SKILL_DIR="<absolute path of the directory holding this SKILL.md>"
SOLO_CONFIG_SH="$SOLO_SKILL_DIR/../../shared/config.sh"
# Three candidates, one contract. Inside the plugin the helpers sit at ../../shared/;
# authoring against this repo reaches them under src/solopreneur/shared/; and a
# skill republished on its own — any flattened skills directory — carries them
# at scripts/config.sh instead, because shared/ is a sibling of skills/ and does
# not travel with a per-skill copy. Try each in order, then STOP. Sourcing a
# file that is not there does not halt the shell: every helper stays undefined,
# every config read returns empty, and the 2026-08-11 A2 run showed where that
# leads — the model "rescued" it with a repo-relative path, which resolves only
# when the repo under review happens to be this plugin's own source repo.
# Canonical authoring keeps non-skill source under src/.
[ -f "$SOLO_CONFIG_SH" ] || SOLO_CONFIG_SH="$SOLO_SKILL_DIR/../../../src/solopreneur/shared/config.sh"
[ -f "$SOLO_CONFIG_SH" ] || SOLO_CONFIG_SH="$SOLO_SKILL_DIR/scripts/config.sh"
[ -f "$SOLO_CONFIG_SH" ] || { echo "HALT: solopreneur config helpers not found under $SOLO_SKILL_DIR — stop here, do not improvise a path"; exit 1; }
source "$SOLO_CONFIG_SH"
# --- end solopreneur config helpers ---

TODOS_CONFIG=$(read_solopreneur_config todos)
PLANS_CONFIG=$(read_solopreneur_config plans)

BACKLOG=$(jq -r '.backlog // empty' <<<"$TODOS_CONFIG")
DOING=$(jq -r '.doing // empty' <<<"$TODOS_CONFIG")
DONE_DIR=$(jq -r '.done // empty' <<<"$TODOS_CONFIG")
PLANS_DIR=$(jq -r '.dir // empty' <<<"$PLANS_CONFIG")
PLANS_DIR="${PLANS_DIR:-docs/solopreneur/plans}"

BASE=$(gh pr view "$PR_NUMBER" --json baseRefName --jq '.baseRefName') && [ -n "$BASE" ] \
  || { echo "Could not read the base branch of PR #$PR_NUMBER — stopping."; exit 1; }
# Behind the real base, the tracking ref makes a plan that came with the base look like
# this PR's. That only matters to a finished plan, so a failure stops further down.
BASE_FETCHED=$(git fetch --quiet origin "+refs/heads/${BASE}:refs/remotes/origin/${BASE}" && echo yes)
BRANCH=$(git branch --show-current)
PLAN_FILE=""
MARKER="Plan-Branch: $BRANCH"
for root in "$BACKLOG" "$DOING" "$DONE_DIR" "$PLANS_DIR"; do
  [ -d "$root" ] || continue
  while IFS= read -r match; do
    [ -n "$match" ] || continue
    # A finished plan that neither names this PR nor is touched by its commits is the
    # record of an earlier PR under this branch name. Untracked, only its Status tells.
    STATUS=$(grep -m 1 -E '^Status: (lands with PR|merged)' "$match")
    if [ "${STATUS%$'\r'}" = "Status: lands with PR #$PR_NUMBER" ]; then :
    elif [ -z "$(git ls-files -- "$match" 2>/dev/null)" ]; then
      [ -z "$STATUS" ] || continue
    elif [ -n "$STATUS" ] || [ "$root" = "$DONE_DIR" ]; then
      TOUCHED=$([ -n "$BASE_FETCHED" ] && git log --format=%H "origin/$BASE..HEAD" -- "$match") \
        || { echo "Cannot tell whether $match is this PR's plan: $BASE could not be fetched from origin. Stopping."; exit 1; }
      [ -n "$TOUCHED" ] || continue
    fi
    PLAN_FILE="$match"
    break 2
  done <<<"$(grep -lxF -e "$MARKER" -e "$MARKER"$'\r' "$root"/*.md 2>/dev/null)"
done

if [ -z "$PLAN_FILE" ]; then
  HANDOFF_SHA=$(git log --pretty=format:'%H %s' "origin/$BASE..HEAD" \
    | grep -F "docs(handoff): context for ${BRANCH}" | head -1 | cut -d' ' -f1)
  [ -n "$HANDOFF_SHA" ] \
    && PLAN_FILE=$(git show --name-only --format='' "$HANDOFF_SHA" | grep -E '\.md$' | head -1)
fi
printf '%s\n' "BRANCH=$BRANCH" "DOING=$DOING" "DONE_DIR=$DONE_DIR" "PLAN_FILE=$PLAN_FILE"
```

#### Step 3b: Consolidate, move and commit

A squash merge puts the branch's tree on main. What main should say about the
plan therefore has to be on the branch *before* the merge, when nobody knows yet
whether it will land. So the text names the PR that carries the plan and never
says it merged: that is true while the PR is open, it is true on main, and there
is nothing to undo when a later step stops. Do not put a merge claim or a merge
date back in.

All of it is one commit, so the merge can be checked as "the reviewed head plus
this commit". A plan file this repository does not track is updated in place and
left out of the commit.

```bash
: "${PR_NUMBER:?}" "${BRANCH:?}" "${PLAN_FILE?}" "${DOING?}" "${DONE_DIR?}" "${EXPECT_HEAD?}"
PLAN_COMMIT=""

if [ -n "$PLAN_FILE" ] && [ -f "$PLAN_FILE" ]; then
  TRACKED=$(git ls-files -- "$PLAN_FILE" 2>/dev/null)
  PLAN_TARGET="$PLAN_FILE"
  if [ -n "$TRACKED" ] && [ -n "$DOING" ] && [ -n "$DONE_DIR" ] && [[ "$PLAN_FILE" == "$DOING"/* ]]; then
    PLAN_TARGET="$DONE_DIR/${PLAN_FILE##*/}"
  fi

  # Whatever can refuse, refuses before the file is written.
  if [ -n "$TRACKED" ] && [ -n "$EXPECT_HEAD" ] && [ "$(git rev-parse HEAD)" != "$EXPECT_HEAD" ]; then
    echo "The local branch is not at the expected $EXPECT_HEAD, so the plan commit would carry unreviewed commits — stopping, nothing was written."
    exit 1
  fi
  if [ -n "$TRACKED" ] && ! git diff --quiet HEAD -- "$PLAN_FILE"; then
    echo "$PLAN_FILE has uncommitted changes — commit them first. Stopping, nothing was written."
    exit 1
  fi
  if [ "$PLAN_TARGET" != "$PLAN_FILE" ]; then
    mkdir -p "$DONE_DIR" && git mv -n -- "$PLAN_FILE" "$PLAN_TARGET" >/dev/null \
      || { echo "$PLAN_FILE cannot move to $DONE_DIR — stopping, nothing was written."; exit 1; }
  fi

  python3 - "$PLAN_FILE" "$BRANCH" "$PR_NUMBER" << 'PYEOF' || { echo "Could not consolidate $PLAN_FILE — stopping, nothing was committed."; exit 1; }
import re, sys

def consolidate(path, branch, pr):
    with open(path) as f:
        content = f.read()

    lines = content.split('\n')

    # 1. Update status line in first 20 lines
    for i in range(min(20, len(lines))):
        if re.match(r'^Status:', lines[i]):
            lines[i] = f'Status: lands with PR #{pr}'
            break

    content = '\n'.join(lines)

    # 2. Find this branch's sections, including one an earlier run for this PR
    # renamed. Another PR's Final Progress is a record and stays.
    name = re.escape(branch)
    pattern = rf'^## (?:Handoff Context \([^)]*branch: {name}\)|Final Progress \(PR #{pr}, branch: {name}\))'
    matches = [(m.start(), m.group()) for m in re.finditer(pattern, content, re.MULTILINE)]

    if not matches:
        print(f'No Handoff Context sections found for branch {branch}')
        return content

    # 3. Rename the latest (last in file) to Final Progress
    # Safe: matches are sorted ascending by position; latest_start is always the highest
    # offset, so the rename does not affect byte offsets of earlier (old) headings.
    latest_start, latest_heading = matches[-1]
    new_heading = f'## Final Progress (PR #{pr}, branch: {branch})'
    content = content[:latest_start] + new_heading + content[latest_start + len(latest_heading):]

    # 4. Delete the older sections of this branch (all except latest)
    # Iterate in reverse so higher-offset deletions don't shift lower-offset positions.
    for old_start, old_heading in reversed(matches[:-1]):
        section_start = old_start
        after = content[section_start + len(old_heading):]
        next_h2 = re.search(r'\n## ', after)
        if next_h2:
            section_end = section_start + len(old_heading) + next_h2.start()
        else:
            section_end = len(content)
        rest = content[section_end:].lstrip('\n')
        content = content[:section_start] + rest

    return content

if __name__ == '__main__':
    path, branch, pr = sys.argv[1:]
    result = consolidate(path, branch, pr)
    with open(path, 'w') as f:
        f.write(result)
    print('Consolidation complete')
PYEOF

  if [ -z "$TRACKED" ]; then
    echo "$PLAN_FILE is not tracked in this repository: updated in place, not committed, not moved."
  else
    if [ "$PLAN_TARGET" != "$PLAN_FILE" ]; then
      git mv -- "$PLAN_FILE" "$PLAN_TARGET" \
        || { echo "Could not move $PLAN_FILE — stopping, nothing was committed."; exit 1; }
    fi
    if ! git diff --quiet HEAD -- "$PLAN_FILE" "$PLAN_TARGET"; then
      # The pathspec keeps anything else that is staged out of the commit.
      git commit -m "docs: close out the plan of PR #${PR_NUMBER}" -- "$PLAN_FILE" "$PLAN_TARGET" \
        || { echo "Could not commit the plan — stopping. The edit is still in the working tree."; exit 1; }
      PLAN_COMMIT=$(git rev-parse HEAD)
      if [ -n "$EXPECT_HEAD" ]; then
        PUSH_URL=$(git remote get-url --push origin)
        PR_HEAD=$(gh pr view "$PR_NUMBER" --json headRefName,headRepositoryOwner,headRepository \
          --jq '"\("\(.headRepositoryOwner.login)/\(.headRepository.name)" | ascii_downcase) \(.headRefName)"')
        PR_BRANCH="${PR_HEAD#* }"
        if [[ "$(tr '[:upper:]' '[:lower:]' <<<"${PUSH_URL%.git}")" != *[/:]"${PR_HEAD%% *}" ]]; then
          echo "The PR's branch is not on origin, or could not be read (${PR_HEAD:-no answer})."
          false
        elif [ "$(git rev-parse "$PLAN_COMMIT^@")" != "$EXPECT_HEAD" ]; then
          echo "$PLAN_COMMIT is not directly on $EXPECT_HEAD: another session committed here meanwhile."
          false
        else
          # Exactly our commit onto exactly that head: no other session's commit goes
          # out with it, and a PR branch rewound since the preflight stays rewound.
          # The lease rewrites nothing, because our parent is the commit it names.
          # Keep the braces: zsh takes the `:r` in an unbraced `NAME:refs` as a modifier.
          git push --force-with-lease="refs/heads/${PR_BRANCH}:${EXPECT_HEAD}" "$PUSH_URL" "${PLAN_COMMIT}:refs/heads/${PR_BRANCH}"
        fi
      else
        git push
      fi || {
        echo "Could not push the plan commit $PLAN_COMMIT, which stays on the local branch — stopping. Look into the reason above, push the commit, then run /merge-pr again (with expect-head $PLAN_COMMIT if the head is pinned)."
        exit 1
      }
    else
      # A run whose push failed leaves its commit here. The PR would merge without it,
      # and a push from here could take other unpushed commits along. Only the PR's own
      # head tells; it may not be here yet, and an empty one would compare HEAD with HEAD.
      PR_HEAD=$(gh pr view "$PR_NUMBER" --json headRefOid --jq '.headRefOid') && [ -n "$PR_HEAD" ] \
        && { git cat-file -e "$PR_HEAD^{commit}" 2>/dev/null || git fetch --quiet origin "$PR_HEAD"; } \
        && UNPUSHED=$(git log --format=%H "$PR_HEAD..HEAD" -- "$PLAN_FILE") \
        || { echo "Could not tell whether the plan is pushed — stopping."; exit 1; }
      [ -z "$UNPUSHED" ] \
        || { echo "The local branch has unpushed commits with changes to $PLAN_FILE — push or drop them first. Stopping."; exit 1; }
    fi
  fi
fi
echo "PLAN_COMMIT=$PLAN_COMMIT"
```

Once this has pushed a commit, `PLAN_COMMIT` is the PR's head. If a later step
stops, say so in the report: a plain `/merge-pr` carries on from there, while a
caller that pins the head has to pass `expect-head <PLAN_COMMIT>`. If the push
itself failed, report that the commit exists only locally.

### Step 4: CI gate — merge only when checks for the head SHA are green

Before merging, confirm CI has passed **for the exact commit that will be
merged**. Every read is pinned to the PR's current head SHA so a just-pushed
commit whose CI has not registered yet can never inherit an earlier commit's
green — a gate that passes on a stale green is worse than no gate, because
everything downstream then trusts a false signal.

**Four outcomes (all handled by the loop below):**

1. **All checks for the head SHA green → merge.**
2. **Any check pending, or no checks reported yet → not green.** Poll every
   60s, up to 10 attempts (mirrors autopilot Step 6). Still not green → abort
   with `CI still pending — not merging`. Absence of checks is never success.
3. **Any check failed → abort**, listing the failing check names.
4. **Repo has zero CI checks configured at all → merge**, but print a
   prominent `merged with no CI signal` flag line. This is concluded *only*
   after the full poll budget elapses with no check ever reported — a check
   that shows up pending keeps us in outcome 2, never here.

```bash
# Pin every read to the exact commit we are about to merge. Passing the SHA
# in the API path (not `gh pr checks`, which reads the PR's current head and
# can lag behind a just-pushed commit) is what makes the stale-SHA race
# impossible: checks for an older commit can never be mistaken for this one's.
# A commit we already know comes before GitHub's answer, which can lag behind
# our own push or already name somebody else's.
: "${PR_NUMBER:?}" "${EXPECT_HEAD?}" "${PLAN_COMMIT?}"
HEAD_SHA="${PLAN_COMMIT:-$EXPECT_HEAD}"
[ -n "$HEAD_SHA" ] || HEAD_SHA=$(gh pr view "$PR_NUMBER" --json headRefOid --jq '.headRefOid')
if [ -z "$HEAD_SHA" ]; then
  echo "Could not resolve head SHA for PR $PR_NUMBER — refusing to merge blind."
  exit 1
fi
echo "Gating merge on CI for head SHA: $HEAD_SHA"

# Verdict for a SHA: green | pending | failed | none. Reads BOTH the Checks
# API (GitHub Actions) and legacy commit statuses (external CI) so a
# status-only repo is neither mistaken for "no CI" nor merged over a red
# external check. `--paginate --slurp` pulls EVERY page of check-runs: a commit
# with >100 checks (large monorepos do) would otherwise hide failures on later
# pages and let the gate pass a red commit as green.
#
# The SHA arrives in a variable set on the call, not as a positional parameter:
# Claude Code replaces a dollar sign followed by a digit everywhere in a skill
# body when the skill is invoked with arguments.
ci_verdict_for_sha() {
  local sha="$SHA" cr st
  # A failed API call must NEVER be mistaken for "zero checks". A rate-limit /
  # network / auth blip that returned no data would read as `none` and, after
  # the poll budget, merge a repo that actually HAS CI. Treat any fetch failure
  # as `pending` so the loop retries and ultimately aborts, never merges. (No
  # `2>/dev/null`: let gh's error surface for the operator.)
  cr=$(gh api --paginate --slurp "repos/{owner}/{repo}/commits/$sha/check-runs?per_page=100") || { echo pending; return; }
  st=$(gh api "repos/{owner}/{repo}/commits/$sha/status")                                     || { echo pending; return; }

  local cr_total cr_bad cr_incomplete st_total st_state
  # `--slurp` wraps the pages in an array: total_count is identical on every
  # page (read [0]); check-runs are flattened across all pages (.[].check_runs[]).
  cr_total=$(jq -r '.[0].total_count // 0' <<<"$cr")
  # "bad" = a completed run whose conclusion is not a pass (success/neutral/
  # skipped). Matches GitHub branch-protection semantics — cancelled,
  # timed_out, action_required and failure all count as not-passing.
  cr_bad=$(jq '[.[].check_runs[]? | select(.status=="completed") | select(.conclusion!="success" and .conclusion!="neutral" and .conclusion!="skipped")] | length' <<<"$cr")
  cr_incomplete=$(jq '[.[].check_runs[]? | select(.status!="completed")] | length' <<<"$cr")
  st_total=$(jq -r '.total_count // 0' <<<"$st")
  st_state=$(jq -r '.state // "pending"' <<<"$st")

  # Neither system reports anything for this SHA.
  if [ "$cr_total" -eq 0 ] && [ "$st_total" -eq 0 ]; then echo none; return; fi
  # Any hard failure wins. Legacy commit-status rolls up to success/pending/
  # failure/error — `error` (external CI infra failure) is a hard fail too, not
  # a pass, so catch it here or it falls through to green.
  if [ "$cr_bad" -gt 0 ] || [ "$st_state" = failure ] || [ "$st_state" = error ]; then echo failed; return; fi
  # Anything still running, or statuses rolled up pending — but only when
  # statuses actually exist: an empty status set reports state=pending, which
  # must NOT be read as an outstanding check (verified against the API).
  if [ "$cr_incomplete" -gt 0 ] || { [ "$st_total" -gt 0 ] && [ "$st_state" = pending ]; }; then echo pending; return; fi
  echo green
}

MAX_ATTEMPTS=10
ATTEMPT=0
EVER_SAW_CHECK=0
NO_CI_SIGNAL=0

while :; do
  VERDICT=$(SHA="$HEAD_SHA" ci_verdict_for_sha)

  if [ "$VERDICT" = green ]; then
    echo "CI green for $HEAD_SHA — proceeding to merge."
    break
  fi

  if [ "$VERDICT" = failed ]; then
    echo "CI FAILED for $HEAD_SHA — refusing to merge. Failing checks:"
    gh api --paginate "repos/{owner}/{repo}/commits/$HEAD_SHA/check-runs?per_page=100" \
      --jq '.check_runs[] | select(.status=="completed") | select(.conclusion!="success" and .conclusion!="neutral" and .conclusion!="skipped") | "  - \(.name): \(.conclusion)"'
    gh api "repos/{owner}/{repo}/commits/$HEAD_SHA/status" \
      --jq '.statuses[]? | select(.state=="failure" or .state=="error") | "  - \(.context): \(.state)"'
    exit 1
  fi

  # VERDICT is "pending" or "none" → not green yet.
  [ "$VERDICT" = pending ] && EVER_SAW_CHECK=1
  ATTEMPT=$((ATTEMPT + 1))

  if [ "$ATTEMPT" -ge "$MAX_ATTEMPTS" ]; then
    if [ "$EVER_SAW_CHECK" -eq 1 ]; then
      echo "CI still pending — not merging (waited ${MAX_ATTEMPTS}×60s for $HEAD_SHA)."
      exit 1
    fi
    # No check EVER reported across the whole window → treat as a repo with
    # zero CI configured. Proceed, but flag loudly — never silent.
    echo "FLAG: merged with no CI signal — no checks ever reported for $HEAD_SHA."
    NO_CI_SIGNAL=1
    break
  fi

  if [ "$EVER_SAW_CHECK" -eq 1 ]; then
    echo "CI pending for $HEAD_SHA (attempt $ATTEMPT/$MAX_ATTEMPTS) — waiting 60s..."
  else
    echo "No checks reported yet for $HEAD_SHA (attempt $ATTEMPT/$MAX_ATTEMPTS) — treating as pending, waiting 60s..."
  fi
  sleep 60
done
```

### Step 5: Merge the PR

One path for both hosts. gh's exit code is not the verdict: run inside a worktree
it can fail after GitHub has merged, and with a merge queue it can succeed
without merging. What counts is the PR read back as `MERGED` at `HEAD_SHA`.

```bash
: "${PR_NUMBER:?}" "${HEAD_SHA:?}" "${EXPECT_HEAD?}" "${PLAN_COMMIT?}"

# With expect-head, two commits may land: that one, or the plan commit this run
# made directly on top of it. `^@` lists every parent, so a commit in between or
# a merge commit does not pass. Checked here, in the call that merges, because
# HEAD_SHA has been carried over by hand since Step 4.
if [ -n "$EXPECT_HEAD" ] && [ "$HEAD_SHA" != "$EXPECT_HEAD" ]; then
  if [ "$HEAD_SHA" != "$PLAN_COMMIT" ] || [ "$(git rev-parse "${HEAD_SHA}^@")" != "$EXPECT_HEAD" ]; then
    echo "$HEAD_SHA is neither the expected $EXPECT_HEAD nor this run's plan commit on top of it — refusing to merge."
    exit 1
  fi
fi

# A clearer message than the one --match-head-commit gives; the flag is what
# closes the gap between this read and the merge.
LATEST_HEAD=$(gh pr view "$PR_NUMBER" --json headRefOid --jq '.headRefOid')
if [ "$LATEST_HEAD" != "$HEAD_SHA" ]; then
  echo "PR head moved ($HEAD_SHA → $LATEST_HEAD) since the CI gate — refusing to merge a commit CI hasn't cleared. Re-run /merge-pr to re-gate the new head."
  exit 1
fi

gh pr merge "$PR_NUMBER" --squash --match-head-commit "$HEAD_SHA" \
  || echo "gh pr merge exited non-zero (its error is above) — reading the PR back before deciding."

for DELAY in 0 5 5; do
  sleep "$DELAY"
  STATE=$(gh pr view "$PR_NUMBER" --json state,headRefOid --jq '"\(.state) \(.headRefOid)"')
  case "$STATE" in "MERGED "*) break ;; esac
done
echo "PR state: ${STATE:-unreadable}"
[ -n "$STATE" ] \
  || { echo "Outcome unknown: the PR could not be read back, and it may have merged. Look at it before running anything again."; exit 1; }
[ "$STATE" = "MERGED $HEAD_SHA" ] \
  || { echo "Not merged at $HEAD_SHA — stopping. Where the base needs a merge queue, the PR may be waiting in it, or auto-merge may now be on."; exit 1; }

# From here on the merge stands; whatever fails below is cleanup debt.
# The PR's own name for the branch; the local one can differ.
REMOTE_BRANCH_STATUS="kept (could not read it — manual cleanup required)"
PUSH_URL=$(git remote get-url --push origin)
PR_HEAD=$(gh pr view "$PR_NUMBER" --json headRefName,headRepositoryOwner,headRepository \
  --jq '"\("\(.headRepositoryOwner.login)/\(.headRepository.name)" | ascii_downcase) \(.headRefName)"')
PR_BRANCH="${PR_HEAD#* }"
if [ -n "$PR_HEAD" ] && [[ "$(tr '[:upper:]' '[:lower:]' <<<"${PUSH_URL%.git}")" != *[/:]"${PR_HEAD%% *}" ]]; then
  REMOTE_BRANCH_STATUS="not ours to delete (the PR's branch is in another repository)"
elif [ -n "$PR_HEAD" ] && REMOTE_REF=$(git ls-remote --heads "$PUSH_URL" "refs/heads/$PR_BRANCH"); then
  case "$REMOTE_REF" in
    "") REMOTE_BRANCH_STATUS="already deleted" ;;
    "$HEAD_SHA"*)
      if git push --force-with-lease="refs/heads/${PR_BRANCH}:${HEAD_SHA}" "$PUSH_URL" ":refs/heads/${PR_BRANCH}"; then
        REMOTE_BRANCH_STATUS="deleted"
      else
        REMOTE_BRANCH_STATUS="kept (the delete was refused — manual cleanup required)"
      fi ;;
    *) REMOTE_BRANCH_STATUS="kept (it has commits past the merge — inspect before deleting)" ;;
  esac
fi
echo "Remote branch: $REMOTE_BRANCH_STATUS"
```

The local worktree and branch always stay. On Claude Code, Step 0 of a later
`/merge-pr` run removes them.

### Step 6: Report status

```text
PR #<N> merged to main (commit <sha>)

Current worktree retained (will be cleaned automatically when /merge-pr runs
from another session):
  worktree: <path>
  branch:   <branch>
  remote branch: <REMOTE_BRANCH_STATUS>

To clean up immediately, run /merge-pr from the main repo or another worktree session.
```

The automatic-cleanup wording above is Claude-only, and only for a linked
worktree: in a plain checkout, say instead that it is still on `<branch>` and
that the local branch is the user's to delete. The Codex report says the
current worktree is intentionally retained and must be cleaned after its
session ends. It also includes
`plan consolidation: skipped (Codex merge-only profile)`.

If the CI gate (Step 4) merged with the no-CI-signal flag set
(`NO_CI_SIGNAL=1`), prepend this prominent line to the report so it cannot be
missed. Omit it entirely on the normal CI-green path:

```text
[FLAG] merged with no CI signal — repo has no CI checks configured
```

---

## Notes

- Only process the PR for the current conversation's branch; never merge
  unrelated PRs.
- If the branch has only a local checkout with no remote PR, ask the user
  how to proceed.
- Stop and report on merge failure; do not continue.
