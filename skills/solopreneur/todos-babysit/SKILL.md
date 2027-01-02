---
name: todos-babysit
description: |
  Periodic scanner for backlog and in-progress todos. Cross-references with GitHub
  PR status, reviews unhandled items, maintains worktrees, and notifies via Discord
  (if configured) or terminal output. Presents a confirmation checkpoint before
  executing actions. When the user approves an item, auto-implements in a worktree
  and runs the full review loop. Designed for /loop periodic execution.
  Use when the user says "babysit todos", "sweep backlog", "scan todos",
  "watch backlog", "what todos can I work on", or sets up a periodic loop
  (e.g., `/loop 24h /todos-babysit`).
---

# Babysit Todos

## Codex host guard

Before any other action, check whether `CODEX_THREAD_ID` is set. If it is, stop
before reading or changing todo state, creating worktrees or PRs, dispatching
implementation, or sending notifications. This release supports Todos Babysit
only on Claude Code; tell the user its Codex engine is not shipped yet and to
run the workflow there instead.

Periodic scanner for backlog and in-progress todos. Cross-references with GitHub
PR status, reviews unhandled items, notifies the user, and auto-implements on approval.

## Config Discovery

Resolve todo directory paths and optional Discord config. Source the config helpers first:

```bash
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
```

1. **Check plugin config:**
   ```bash
   TODOS_CONFIG=$(read_solopreneur_config todos)
   # Older configs hold absolute paths; git lists files relative to the repo root.
   ROOT="$(git rev-parse --show-toplevel)/"
   BACKLOG=$(jq -r --arg root "$ROOT" '.backlog // empty | ltrimstr($root)' <<<"$TODOS_CONFIG")
   DOING=$(jq -r --arg root "$ROOT" '.doing // empty | ltrimstr($root)' <<<"$TODOS_CONFIG")
   DONE=$(jq -r --arg root "$ROOT" '.done // empty | ltrimstr($root)' <<<"$TODOS_CONFIG")
   LATER=$(jq -r --arg root "$ROOT" '.later // empty | ltrimstr($root)' <<<"$TODOS_CONFIG")
   printf '%s\n' "BACKLOG=$BACKLOG" "DOING=$DOING" "DONE=$DONE" "LATER=$LATER"
   read_solopreneur_config discord
   ```
   Run every block from the repo root. Shell variables do not survive between Bash
   calls, so set the ones a block uses again at its top.

2. **If no `todos` config** — run the same directory discovery as `/todos-cleanup`:
   scan project for todo directories, confirm with user, save to config.

3. **Discord availability** — auto-detect, no user prompt needed:
   ```bash
   # Check for Discord bot token
   if [ -f ~/.claude/channels/discord/.env ]; then
     source ~/.claude/channels/discord/.env
   fi

   # Also check plugin config for custom token path
   DISCORD_CFG=$(read_solopreneur_config discord)
   TOKEN_PATH=$(jq -r '.token_path // empty' <<<"$DISCORD_CFG")
   if [ -n "$TOKEN_PATH" ] && [ -f "$TOKEN_PATH" ]; then
     source "$TOKEN_PATH"
   fi

   DISCORD_AVAILABLE=${DISCORD_BOT_TOKEN:+true}
   ```
   - **Token found** + `discord.channel_id` and `discord.guild_id` in config → use Discord
   - **Token found** but no channel/guild config → Discord available but not configured,
     ask user for channel ID on first run, save to config
   - **No token** → fallback to terminal output (all notifications print inline)

   Discord config format in `${CLAUDE_CONFIG_DIR:-~/.claude}/solopreneur.json`:
   ```json
   {
     "discord": {
       "channel_id": "123456789",
       "guild_id": "987654321",
       "token_path": "~/.claude/channels/discord/.env"
     }
   }
   ```

## Notification Layer

All notifications go through a consistent interface. The skill decides the backend
based on config discovery:

| Action | Discord mode | Terminal mode |
|--------|-------------|---------------|
| Create thread | Create Discord thread | Print `--- [todo title] ---` header |
| Post to thread | Send message to thread | Print under the header |
| Post digest | Send to main channel | Print summary block |
| Check user reply | Fetch thread messages | Use AskUserQuestion tool |

In terminal mode, after presenting all reviews, prompt the user for each item:
```
[todo-title]: go / later / done / skip?
```

## Operating Modes

Babysit runs in one of two modes, detected automatically:

| Mode | Trigger | Behavior |
|------|---------|----------|
| **Interactive** | User invokes directly (`/todos-babysit`) | Show confirmation checkpoint, wait for user decisions |
| **Auto** | Running inside `/loop` | Execute safe operations automatically, only notify for risky actions |

**Auto mode safety principle:** only take actions that are safe to do without human
judgment. Anything that requires a judgment call → notify and stop. Whether a PR
belongs to a todo is such a call unless a marker links them (Phase 2).

| Action | Interactive | Auto |
|--------|------------|------|
| Housekeeping (worktree rebase, merged cleanup) | Confirm first | Auto-execute |
| Move merged (linked) → done | Confirm first | Auto-execute |
| Move stale items | Ask user | Notify only |
| Review new backlog items | Execute | Execute |
| Implement (readiness=Auto) | Ask user "go?" | Auto-implement |
| Implement (readiness=Needs Discussion) | Ask user | Notify only |
| /greenlight fails to resolve | Ask user | Stop, leave PR, notify |

## Main Flow

### Phase 1: Pull & Scan

1. Stop the run and report it if `git branch --show-current` is not `main`: todos are
   moved and committed there. Then `git pull --rebase --no-autostash` to get latest. If it refuses because of uncommitted changes, they
   belong to other sessions: `git fetch origin main && git merge --ff-only --no-autostash origin/main`
   leaves them alone. If that fails too, or the pull stops for another reason, run
   `git rebase --abort` if it left a rebase half done, stop the run and report it. Never
   stash, reset, discard or commit what others changed.
2. List all `.md` files in **both `$BACKLOG` and `$DOING`**
3. Tag each item with its source directory (`backlog` or `doing`)

### Phase 2: Status Comparison

**A PR belongs to a todo only when a `Plan-Branch: <branch>` marker says so.** It is
the marker `/worktree-handoff` writes at the top of a plan file and `/merge-pr` looks
up. This check lists, per todo, each linked branch, where its marker was found, and the
state of its PR:

```bash
[ -n "$BACKLOG" ] && [ -n "$DOING" ] && git ls-files -- "$BACKLOG" "$DOING" ${DONE:+"$DONE"} >/dev/null \
  && { [ -d "$BACKLOG" ] || [ -d "$DOING" ]; } \
  || { echo "HALT: the todo directories are not set, not in this repo, or both missing"; exit 1; }
# All branches by name, because a single-branch clone fetches only its own by default.
git fetch --quiet --prune origin '+refs/heads/*:refs/remotes/origin/*' \
  || { echo "HALT: could not fetch, so work that is already under way cannot be seen"; exit 1; }

# The marker counts only inside the comment that opens the file; a todo may mention it.
MARKERS='NR == 1 && !/^<!--/ { exit } /-->/ { exit }
  sub(/^Plan-Branch:[ \t]*/, "") { sub(/[ \t\r]+$/, ""); print }'

# worktree-handoff commits the marker on the feature branch, often before there is a
# PR. Until the merge, only that branch's copy of the todo has it. git grep exits with 1
# when it finds nothing. The sed only narrows down what to open; the loop compares the
# whole name. Copies match by file name, because a handoff moves the file to $DOING.
FOUND=$(git -c core.quotePath=false grep --no-color --no-line-number --no-column -F 'Plan-Branch: ' \
    $(git for-each-ref --format='%(refname)' refs/heads refs/remotes/origin) -- "$BACKLOG" "$DOING" ${DONE:+"$DONE"}) \
  || [ $? -eq 1 ] || { echo "HALT: the branches could not be searched for markers"; exit 1; }
BRANCH_COPIES=$(sed -n 's|^\(refs/[^:]*/\([^:]*\):.*\):Plan-Branch: \2[[:space:]]*$|\1|p' <<<"$FOUND" |
  while IFS= read -r copy; do
    br="${copy%%:*}"; br="${br#refs/heads/}"; br="${br#refs/remotes/origin/}"
    git show "$copy" | awk "$MARKERS" | grep -qxF -- "$br" && printf '%s\t%s\n' "$br" "$(basename "$copy")"
  done | sort -u)

# git keeps no empty directory, so one that is missing is an empty queue; find names it.
find "$BACKLOG" "$DOING" -maxdepth 1 -name '*.md' | sort | while IFS= read -r todo; do
  HERE=$(awk -v ORS='\there\n' "$MARKERS" "$todo")
  LINKS=$(
    [ -z "$HERE" ] || printf '%s\n' "$HERE"
    printf '%s\n' "$BRANCH_COPIES" | while IFS=$'\t' read -r br name; do
      [ "$name" = "$(basename "$todo")" ] && ! grep -qxF -- "$br"$'\there' <<<"$HERE" && printf '%s\tbranch\n' "$br"
    done
  )
  [ -n "$LINKS" ] || { printf '%s\t-\t-\tUNLINKED\n' "$todo"; continue; }
  printf '%s\n' "$LINKS" | while IFS=$'\t' read -r br where; do
    # An open PR wins, otherwise the newest decides. A merged one proves nothing if another
    # was closed: the name may have been used again. A fork's branch is a different branch.
    PR=$(gh pr list --state all --head "$br" --limit 100 \
      --json number,state,url,headRefOid,mergeCommit,isCrossRepository --jq '
        map(select(.isCrossRepository | not))
        | any(.state == "CLOSED") as $closed
        | (map(select(.state == "OPEN")) + [max_by(.number)])[0]
        | if .state == "MERGED" and $closed then .state = "AMBIGUOUS" else . end
        | if . then "\(.state) \(.url) \(.headRefOid) \(.mergeCommit.oid)" else "NONE" end' </dev/null) || PR="UNKNOWN"
    IFS=' ' read -r STATE URL HEAD MERGE <<<"$PR"
    if [ "$STATE" = MERGED ]; then
      git merge-base --is-ancestor "$MERGE" origin/main 2>/dev/null || STATE=ELSEWHERE
      for ref in "refs/heads/$br" "refs/remotes/origin/$br"; do
        tip=$(git rev-parse --verify --quiet "$ref") || continue
        [ "$tip" = "$HEAD" ] || STATE=CONTINUED
      done
    fi
    printf '%s\t%s\t%s\t%s\n' "$todo" "$br" "$where" "$STATE${URL:+ $URL $HEAD}"
  done
done
```

`ELSEWHERE` means the PR merged, but the result is not in `main`, as with a PR into
another feature branch. `CONTINUED` means it merged but the branch is at another commit,
here or on origin: work went on, or the copy is an older one. `AMBIGUOUS` means one PR of
the branch merged and another was closed, so the merge may belong to other work.
`UNKNOWN` means GitHub could not be read: leave that todo alone in this run and say so.
If the check halts, stop the run and report it.

**Keywords are only a hint.** For `UNLINKED` todos, take keywords from the filename
(strip the date prefix `2026-03-15-` and the type prefix `feature-request-` / `bug-`)
and look for PRs that may be related:

```bash
if PRS=$(gh pr list --state all --limit 1000 --json number,state,headRefName,title \
    --jq '.[] | "#\(.number) \(.state) \(.headRefName) \(.title)"'); then
  grep -iE "{keywords of all unlinked todos, joined with |}" <<<"$PRS"
else echo "HINTS UNKNOWN: the PRs could not be read"; fi
```

Show a plausible one as `#42?`, a closed one too: someone has tried before. A hint never
changes the status, never moves a todo and never removes or rebases a worktree. It rules
out auto-implementation (Phase 6), and `HINTS UNKNOWN` does so for every item of this run.

**Classification rules differ by source directory:**

#### $BACKLOG items

| Status | Condition | Proposed Action |
|--------|-----------|-----------------|
| `in_progress` | A linked branch is `OPEN` | Maintain worktree; move to `$DOING` only if its marker is `here` |
| `stale` | Linked, but no branch is `OPEN` | Flag — ask user what to do |
| `needs_review` | `UNLINKED` | Run `/todos-review` |
| `unchanged` | Previously reviewed, no status change | Skip |

A marker found only on the `branch` means that branch moves the todo itself. Moving it
on main as well makes the two conflict. A linked backlog item without an open PR was
handed off before its PR exists, or reopened after a merge: do not review, implement
or close it.

**Detecting `unchanged`:**
- Discord mode: todo's thread exists and has no user reply after the last bot message
- Terminal mode: skip detection (always re-present)

#### $DOING items

| Status | Condition | Proposed Action |
|--------|-----------|-----------------|
| `merged` | Every linked branch is `MERGED` and its marker is `here` | Move to `$DONE` + cleanup worktree/branch |
| `in_progress` | A linked branch is `OPEN` | Maintain worktree (rebase + push) |
| `stale` | Anything else, including `UNLINKED` with a hint | Flag — ask user what to do |

Key difference: `$DOING` items never get `needs_review` (they're already approved for
work). Possible causes of `stale`: PR closed without merge, PR not opened yet, item moved
by hand, work that went on after the merge, a merge that is not in `main`, a branch that
also had a PR closed, or a `MERGED` branch whose marker is not `here`.

Two todos with one file name cannot be told apart, so a branch of one also shows up for
the other. That never closes a todo, but it can hold one back: suggest renaming it.

### Phase 3: Confirmation Checkpoint

After classification, present a summary table. Behavior depends on operating mode.

**Summary table (same for both modes):**
```
📊 **Scan Results** ({YYYY-MM-DD HH:MM})

### Backlog ({N} items)
| Todo | Status | PR | Proposed Action |
|------|--------|----|-----------------|
| add-export.md | needs_review | #38? | Review |
| fix-sync.md | in_progress | #42 | Maintain worktree |

### Doing ({N} items)
| Todo | Status | PR | Proposed Action |
|------|--------|----|-----------------|
| auth-flow.md | in_progress | #45 | Maintain worktree (rebase) |
| dark-mode.md | merged | #40 | Move to done + cleanup |
| old-feature.md | stale | — | ⚠️ No PR found |
```

**Interactive mode:**
Post/print the table, then wait for user confirmation:
- `yes` / `go` → proceed with all proposed actions
- Override specific items (e.g., "skip add-export, move old-feature to done")
- `stop` → abort the scan
- The answer may come hours later: run the link check again before acting on it, and show
  an item whose status changed again instead
- Stale items: user picks per item (move to backlog / done / keep)
- Hints (`#38?`): `yes` does not cover them. If the user says which PR a todo belongs
  to, link the todo to its branch (Phase 4), commit that, and run the link check again:
  from then on it is handled like any other linked todo.

**Auto mode:**
Post/print the table as a notification (no wait). Then auto-proceed with safe
actions only:
- `merged` → auto-move to `$DONE` + cleanup
- `in_progress` → auto-maintain worktree
- `needs_review` → auto-review
- `stale` and hints → **notify only**, do not move (requires human judgment)

### Phase 4: Housekeeping

Execute non-review actions confirmed in Phase 3:

1. **Merged items** → clean up each linked branch (next section, `MERGED`), then move
   the todo to `$DONE`. It stays where it is if a branch was `KEPT` because of its PR or
   its tip: then the work goes on, or nobody knows.

2. **In-progress backlog items whose marker is `here`** → move to `$DOING`

3. **In-progress items** (both sources) → maintain the worktree of each `OPEN` branch
   (next section, `OPEN`). If this prints no path after the branch, no worktree has it, so
   create one first with the command in the Implementation Flow, Step 3, where `{dir}` is
   `{branch}` with each `/` as `-`:
   ```bash
   git for-each-ref --format='%(refname) %(worktreepath)' "refs/heads/{branch}" "refs/remotes/origin/{branch}"
   ```

4. **Stale items** → execute per user's instruction from Phase 3

#### Removing or rebasing a linked worktree

Both go through this one block, once per linked branch. `{state}` is `MERGED` to remove
the worktree and the local branch, `OPEN` to rebase and push. It acts only if the branch
tip is the head of a PR in that state and the worktree holds nothing else. Files that git
ignores do not count, and go with the worktree:

```bash
BRANCH="{branch}"; WANT="{state}"
keep() { echo "KEPT $BRANCH${WT:+ ($WT)}: $*"; exit 0; }
# The network comes first, so that nobody commits between the checks and what follows.
git fetch --quiet origin main || keep "could not fetch main"
# Asked again here: the answers from Phase 2 may be hours old by now.
REMOTE=$(git ls-remote origin "refs/heads/$BRANCH") || keep "origin could not be read"
PRS=$(gh pr list --state all --head "$BRANCH" --limit 100 --json state,headRefOid,baseRefName,mergeCommit,isCrossRepository \
  --jq '.[] | select(.isCrossRepository | not) | "\(.state) \(.headRefOid) \(.baseRefName) \(.mergeCommit.oid)"') || keep "its PRs could not be read"
[ "$WANT" = OPEN ] || ! grep -q '^OPEN ' <<<"$PRS" || keep "a PR is open"

TIP=$(git rev-parse --verify --quiet "refs/heads/$BRANCH") || { echo "No local branch $BRANCH"; exit 0; }
# By branch, not by folder name: a folder can hold another branch.
WT=$(git for-each-ref --format='%(worktreepath)' "refs/heads/$BRANCH")
grep -q "^$WANT $TIP " <<<"$PRS" || keep "its tip $TIP is not the head of a PR that is $WANT"
[ -z "$REMOTE" ] || [ "${REMOTE%%[[:space:]]*}" = "$TIP" ] || keep "origin has it at another commit"
if [ -n "$WT" ]; then
  [ "$WT" != "$(git rev-parse --show-toplevel)" ] || keep "this session is in it"
  # git's own check before a removal misses untracked files when the user's config hides
  # them (status.showUntrackedFiles=no), and deletes them.
  DIRTY=$(git -C "$WT" status --porcelain --untracked-files=all) || keep "git could not read its status"
  [ -z "$DIRTY" ] || keep "it has uncommitted or untracked files"
fi

if [ "$WANT" = OPEN ]; then
  [ -n "$WT" ] || keep "it has no worktree"
  grep -q "^OPEN $TIP main " <<<"$PRS" || keep "its PR is not based on main"
  # With updateRefs in the user's config, a rebase also moves other branches on the way.
  if git -C "$WT" -c rebase.updateRefs=false rebase origin/main; then
    # The branch's log tells whether its newest commit is from the rebase, and ORIG_HEAD
    # where that started. Git sets neither if there was nothing to do.
    IFS=' ' read -r NEW HOW <<<"$(git log -g -1 --format='%H %gs' "refs/heads/$BRANCH")"
    [ "$NEW" = "$TIP" ] || [ "${HOW%% *} $(git -C "$WT" rev-parse ORIG_HEAD)" = "rebase $TIP" ] \
      || keep "someone committed to it during this check, nothing was pushed"
    # The lease names the commit that was checked. A bare lease compares with the last
    # fetch, and a fetch that saw someone's new commit lets this push overwrite it.
    git -C "$WT" push --force-with-lease="$BRANCH:$TIP" origin "${NEW}:refs/heads/$BRANCH"
  else
    echo "CONFLICT in $WT, lease $BRANCH:$TIP"
    git -C "$WT" diff --name-only --diff-filter=U
  fi
else
  MERGE=$(sed -n "s/^MERGED $TIP .* //p" <<<"$PRS" | head -n 1)
  git merge-base --is-ancestor "$MERGE" origin/main 2>/dev/null || keep "its PR is merged, but not into main"
  [ -z "$WT" ] || git worktree remove "$WT" || keep "git refused to remove the worktree"
  # Compared once more in case someone committed meanwhile.
  [ "$(git rev-parse "refs/heads/$BRANCH")" = "$TIP" ] || keep "its tip moved during this check"
  # -D because a squash merge never looks merged to -d; git still refuses a branch in use.
  git branch -D "$BRANCH" || keep "git refused to delete the branch"
  echo "Removed $BRANCH"
fi
```

- **`KEPT`** is final: report the reason. Do not add `--force`, and do not remove, rebase
  or push it another way.
- **Push rejected** → the PR moved meanwhile. Report it; never push without the lease.
- **`CONFLICT`:**
  - Simple (< 3 files, clear resolution) → resolve, `git -C "$WT" rebase --continue`,
    then the same push with the printed lease
  - Complex → `git -C "$WT" rebase --abort`, notify user with the conflict file list

#### Moving todo files

Every move in this skill goes through these two blocks. Other sessions keep their own
unfinished todos in the same directories and share the index, so only what this run moved
or edited is committed. Skip the moves in this run and report it if
`git diff --cached --name-only` already prints something. Once per todo, with
`{destination}` one of `$DONE`, `$DOING`, `$LATER`, `$BACKLOG`:

```bash
TODO="{todo}"; DEST="{destination}"
keep() { echo "KEPT $TODO: $*"; exit 0; }
[ "$(git branch --show-current)" = main ] || keep "this checkout is not on main"
[ -n "$DEST" ] || keep "that directory is not configured"
[ ! -e "$DEST/$(basename "$TODO")" ] || keep "$DEST already has a file of that name"
[ -z "$(git status --porcelain -- "$TODO")" ] || keep "it has changes nobody has committed"
mkdir -p "$DEST"
if git check-ignore -q -- "$TODO"; then mv -n "$TODO" "$DEST/" && echo "Moved, git ignores it: nothing to commit"
else git mv "$TODO" "$DEST/"; fi
```

**To link a todo to a branch**, add the line to the comment that opens the file, or put
the comment there if it has none. It takes the place of a branch whose PR was closed
without a merge, or the todo could never count as merged. A todo that goes back to
`$BACKLOG` to start over loses such lines too. It stays linked until the old branch is
gone here and on origin; tell the user, who decides about deleting it. Edit the file
after the move, or while it has no uncommitted changes, then `git add -- {its path}`
unless git ignores it:

```markdown
<!--
Plan-Branch: {branch}
-->
```

After the last move or link, in a call of its own, leaving out todos that git ignores:

```bash
PATHS=$(sort -u <<<'{old and new path of each moved todo and path of each edited one, one per line}')
files() { git -c core.quotePath=false diff --name-only --no-renames "$@" | sort; }
BEFORE=$(git rev-parse HEAD)
if [ "$(git branch --show-current)" != main ]; then echo "KEPT: this checkout is not on main"
# A push would publish commits that are waiting here, and someone may hold them back.
elif [ "$(git rev-parse origin/main)" != "$BEFORE" ]; then echo "KEPT: main and origin/main differ"
elif [ "$(files --cached)" != "$PATHS" ]; then echo "KEPT: something else is staged"
elif ! git commit -m "{message}"; then echo "KEPT: git refused the commit"
elif OURS=$(git rev-parse HEAD); [ "$(files "$BEFORE" "$OURS")" = "$PATHS" ]; then
  git push origin "${OURS}:refs/heads/main"
# Another session staged or committed something meanwhile. Take back only this run's own
# commit, which is the one on top of $BEFORE, and only while it is still the newest.
elif [ "$(git rev-parse "$OURS^")" = "$BEFORE" ] \
  && git update-ref refs/heads/main "$BEFORE" "$OURS"; then
  echo "KEPT: something else was staged meanwhile, the commit is taken back"
else echo "NOT PUSHED: another session committed to main meanwhile"; fi
```

The message is `chore: babysit — move completed/stale todos` here and
`chore: move {filename} to {done|later}/` in Phase 8. After `KEPT`, take back this run's
own moves and edits, so that nobody else's commit picks them up. After that, `NOT PUSHED` or
a rejected push, report it and move, link or claim nothing more in this run. Commits that
were waiting on `main` are for the user to push or hold back.

If the user asked for a move and it was `KEPT` because of uncommitted changes, as with a new
todo nobody has committed, ask whether to commit that file first.

### Phase 5: Review

For each `needs_review` backlog todo, invoke `/todos-review {file-path}`.

Extract from results: Destructiveness, Value, Effort, completion %, recommendation,
and **Readiness** (`Auto` or `Needs Discussion`).

If many `needs_review` items (>10), prioritize:
1. High value + low destructiveness
2. Bug-type items
3. Remaining by date

### Phase 6: Readiness Gate

After review, classify each reviewed todo by readiness:

| Readiness | Criteria (all must be true) | Interactive | Auto |
|-----------|---------------------------|-------------|------|
| `Auto` | Bug fix + Effort=S + Destructiveness=Low + clear spec + no ambiguity + hints read and none found | Ask user "go?" | Auto-implement |
| `Needs Discussion` | Any criterion fails | Ask user how to proceed | Notify only |

**Auto mode implementation flow:**
For `Auto`-ready items, proceed directly to the Implementation Flow (below).
If `/greenlight` fails to resolve all issues → **stop** work on that item: leave the PR
open, wrap up (Step 5) and go on with the next item. Do not retry or force-merge.

**Interactive mode:**
Present the readiness assessment alongside the review results. User decides
whether to `go` for each item regardless of readiness rating.

### Phase 7: Notify

#### Discord mode

**Find existing threads:**
```bash
TOKEN="$DISCORD_BOT_TOKEN"
DISCORD_CFG=$(read_solopreneur_config discord)
CHANNEL_ID=$(jq -r '.channel_id // empty' <<<"$DISCORD_CFG")
GUILD_ID=$(jq -r '.guild_id // empty' <<<"$DISCORD_CFG")

# Active threads
curl -s "https://discord.com/api/v10/guilds/$GUILD_ID/threads/active" \
  -H "Authorization: Bot $TOKEN" | \
  jq -r ".threads[] | select(.parent_id==\"$CHANNEL_ID\") | \"\(.id)\t\(.name)\""

# Archived threads
curl -s "https://discord.com/api/v10/channels/$CHANNEL_ID/threads/archived/public" \
  -H "Authorization: Bot $TOKEN" | \
  jq -r '.threads[] | "\(.id)\t\(.name)"'
```

Match threads by keyword overlap with todo title. Create new threads only for
unmatched todos.

**Thread content (new review):**
```
📋 **{todo title}**

| Dimension | Rating |
|-----------|--------|
| Destructiveness | {Low/Medium/High} |
| Value | {Low/Medium/High} |
| Effort | {S/M/L} |
| Completion | {N}% |
| Readiness | {Auto / Needs Discussion} |

**Recommendation**: {summary from todos-review}

---
Reply: `go` — implement / `later` — defer / `done` — mark complete
```

**Status update (existing thread, state changed):**
```
🔄 Status update: found matching PR #{number} ({open/merged})
{PR URL}
```

Skip notification if thread exists and no status change (avoid noise).

**Digest (main channel, after all phases complete):**
```
📊 **Babysit Report** ({YYYY-MM-DD HH:MM})

Scanned: {N} backlog + {M} doing
✅ Completed (merged PR): {n} — moved to done
🔄 In progress (open PR): {n} — worktrees maintained
🆕 New reviews: {n}
⚠️ Stale (no open PR): {n}
⏸️ Unchanged: {n}
🚧 Left alone: {n} — {what}: {reason}
```

`Left alone` covers whatever was `KEPT`, `UNKNOWN`, rejected or in conflict. A run that
stopped early sends the digest too, with its `HALT` line or error there.

#### Terminal mode

Print the same information inline. After all reviews, prompt for each item:
```
--- {todo title} ---
[review summary table]
Recommendation: {summary}

Action? (go / later / done / skip)
```

### Phase 8: Process User Responses

| User reply | Action |
|-----------|--------|
| `go` / `do it` | Trigger implementation flow (below) |
| `later` / `skip` | Move todo to `$LATER`, confirm |
| `done` | Move todo to `$DONE`, confirm |
| Other text | Treat as discussion, no auto-action |

Move and commit as in "Moving todo files" (Phase 4).

## Implementation Flow

When user approves a todo with `go`:

### Step 1: Plan

Based on review results and todo content, create an implementation plan.

### Step 2: Plan Review

Invoke `/plan-review internal` to verify the plan against platform best practices
and check it for over-engineering. Internal mode skips the external reviewer, so
the gate stays cheap enough to run on every approved todo.
Report the findings and its Verdict line to the user. **In interactive mode**
wait for confirmation before proceeding; in auto mode proceed on
`Ready to implement` and stop for the user on `Needs revision` / `Needs rethink`
(matching the gate at the end of this file).

### Step 3: Create Worktree & Implement

**Check for existing worktree/PR**, by exact branch name. `{branch}` is the one linked
in Phase 2, else `feature/{slug}`; `{slug}` is the filename without `.md` and its date
prefix, and `{dir}` is `{branch}` with each `/` as `-`:

```bash
gh pr list --state all --head "{branch}" --json number,state,url
git for-each-ref --format='%(refname) %(worktreepath)' "refs/heads/{branch}" "refs/remotes/origin/{branch}"
```

| State | Action |
|-------|--------|
| Linked, with an open PR | Update it as in Phase 4, item 3, then enter its worktree and continue. Stop and report if it was `KEPT` or the push failed |
| Linked, without any PR | Continue on it, in its worktree or a new one. If origin has the branch, run `git merge --ff-only origin/{branch}` there first. Stop and report if that fails or the worktree has uncommitted changes: another session is at work on it |
| Not linked, and no PR or branch has that name | Claim the todo, then create branch + worktree |
| Anything else | Auto: notify and stop. Interactive: say what exists and ask. Then claim the todo with that branch, or with a free name, which is `{branch}` from then on |

**Claim the todo** before any work starts. The scan may be hours old, so get main again as
in Phase 1, item 1, and run the link check and the keyword query again. If the todo is no
longer where the scan found it, or has a link or hint it did not have, someone else may
have taken it: skip it and report it. Otherwise move it to `$DOING` unless it is there, link
it to `{branch}` and commit, as in "Moving todo files" (Phase 4). If it was there and linked
already, there is nothing to commit. An interrupted run then shows up as `stale` in the next
scan instead of being implemented a second time. If any of this fails, stop here and report
it.

```bash
if git show-ref --verify --quiet "refs/heads/{branch}"; then git worktree add .worktrees/{dir} {branch}
# From origin's branch if it has one. Left to itself, git may pick another remote.
else git worktree add .worktrees/{dir} -b {branch} \
  $(git show-ref --verify --quiet "refs/remotes/origin/{branch}" && echo "origin/{branch}"); fi
```

Enter the worktree using `EnterWorktree`, implement the feature, then stage the files
you created, changed or deleted by name (`git status --short` lists them; leave out
what is not part of the feature):
```bash
git add -- {files} && git commit -m "feat: {description}" -- {files}
git push -u origin {branch}
gh pr create --title "{short description}" --body "Implements {todo filename}"
```

### Step 4: Review Loop

Invoke `/greenlight` on the PR. This runs the full review pipeline:
- Phase 1: Internal review (`/simplify`, `/specialist-review`, `/review`, code review skills)
- Phase 2: Consolidate and fix
- Phase 3: External reviewer loop — activity-detected active bots (Codex bot, and
  the Gemini bot when active on the repo), Codex CLI, and CodeRabbit as a passive
  reviewer

In **auto mode**, invoke it as `/greenlight unattended` so reviewer exhaustion
fails fast (logs and returns non-zero) instead of blocking on the wizard — the
auto-mode fail-safe below then leaves the PR and notifies.

### Step 5: Wrap Up

After `/greenlight` completes or gives up:
1. `ExitWorktree` with `action: "keep"`. The next item is moved and committed in the main
   checkout, and the PR still needs the worktree
2. Notify user with final status:
   ```
   ✅ Implementation complete!
   PR: {url}
   Review: {passed/pending}
   Next: awaiting merge
   ```

## Important Notes

- **Two operating modes**: Interactive (confirm before acting) vs Auto (safe actions only)
- **Readiness gate**: Only bug fixes with S effort, low destructiveness, and clear spec
  can be auto-implemented — everything else requires human approval
- **Auto mode fail-safe**: If `/greenlight` can't resolve issues, stop and leave the PR
  for the user — never force-merge or retry indefinitely
- **Worktree isolation**: Each todo works in an isolated worktree for parallel development
- **Scans both directories**: `$BACKLOG` for new items, `$DOING` for PR tracking and cleanup
- **Auto-cleanup**: Worktrees and local branches of linked, merged PRs are cleaned up
  when they hold nothing the PR does not
- **Noise avoidance**: Previously reviewed, unchanged todos are not re-notified
- **Conflict escalation**: Simple conflicts auto-resolved, complex ones escalated to user
- **Plan review gate**: Implementation plan must come back from `/plan-review internal`
  with no Critical findings; in interactive mode wait for user confirmation
