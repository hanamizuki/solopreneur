# Plan Files in `merge-pr` & Config Cascade

**Status:** Design draft
**Date:** 2026-05-01
**Affected plugins:** `solopreneur`
**Affected skills:** `merge-pr` (new), `todos-cleanup`, `greenlight`

## Problem

1. **Plans drift from the work they describe.** A plan kept in `todos/backlog/`
   (or anywhere else) says what a branch is for, but nothing updates or moves it
   when the PR merges. The plan rots, and the original "why" of the work is hard
   to find afterwards.
2. **The config path is fixed.** `~/.claude/solopreneur.json` is hardcoded in
   several skills. Users with multiple Claude Code configs
   (`CLAUDE_CONFIG_DIR=...`) have no way to override per-config — which is the
   entire point of multi-config setup.

## Goals

- The plan of a branch is a single file that is **committed to the branch**, so it
  travels with the PR, survives merge as historical record, and doesn't fight
  `greenlight`'s clean-tree check.
- Make the planning-doc location **configurable per Claude Code config**, with a
  sensible default (`docs/solopreneur/plans/`) for users who don't customize.
- Bring `merge-pr` into the plugin so the lifecycle (`plan → merge`) is governed
  by one consistent set of paths.

## Non-Goals

- Changing how `greenlight` works internally. Its clean-tree precondition stays.
- Rewriting `todos-cleanup` semantics. Only the config-read path changes.
- Auto-detecting plan files by content similarity.
- Building any sort of plan template.

## Solution Overview

Two coordinated changes shipped in a single PR:

1. **Cascade config helper** — read from `$CLAUDE_CONFIG_DIR/solopreneur.json` with
   fallback to `~/.claude/solopreneur.json`. Writes go to the primary (per-config)
   location, creating overrides on first save.
2. **`merge-pr` migrated into the plugin** — extends Step 3 with a plan-file
   consolidation pass before moving to `done/`.

## Detailed Design

### 1. Config schema

`solopreneur.json` gains a new top-level `plans` key. Existing keys unchanged:

```json
{
  "todos": {
    "backlog": "todos/backlog",
    "doing":   "todos/doing",
    "done":    "todos/done",
    "later":   "todos/later"
  },
  "plans": {
    "dir": "docs/solopreneur/plans"
  },
  "greenlight": { /* unchanged */ },
  "discord":    { /* unchanged */ }
}
```

**Two operating modes**, derived from which keys are present:

| Mode | Trigger | Plan files live in | Lifecycle |
|------|---------|---------------------|-----------|
| **State-machine** | `.todos` configured | `<doing>/<file>.md` while active, moves to `<done>/` on merge | `backlog → doing → done` |
| **Flat** | `.todos` absent (or no match), `.plans.dir` available | `<plans.dir>/<file>.md`, stays put after merge | single dir, no movement |

When both `.todos` and `.plans.dir` are configured, state-machine wins for
discovery. Flat mode is the fallback.

### 2. Cascade config helper

A new shared reference document at
`plugins/solopreneur/skills/_shared/config.md` defines the cascade convention.
All skills source the convention by including the same shell snippet (skills
are markdown documents — there's no shared lib mechanism, so the snippet is
the convention).

**Read** (primary first, fallback if primary missing or key absent):

```bash
# Reads a top-level key from solopreneur.json with cascade.
# Usage: read_solopreneur_config <key>   # e.g. read_solopreneur_config todos
read_solopreneur_config() {
  local key="$1"
  local primary="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/solopreneur.json"
  local fallback="$HOME/.claude/solopreneur.json"

  # Primary exists AND has the key set → use primary
  if [ -f "$primary" ] && jq -e "has(\"$key\")" "$primary" >/dev/null 2>&1; then
    jq -r ".${key} // empty" "$primary"
    return
  fi
  # Otherwise fall back to ~/.claude
  if [ "$primary" != "$fallback" ] && [ -f "$fallback" ]; then
    jq -r ".${key} // empty" "$fallback"
  fi
}
```

Key semantics:

- **Per-key cascade** — `has("todos")` not file existence. A primary file with
  only `.greenlight` set still falls back to `~/.claude` for `.todos`. This
  matches user mental model: "set what you want to override; inherit the rest."
- **No merge of primary + fallback objects.** Whichever wins for that key
  returns its full subtree as-is. Deep merging is out of scope (would invite
  surprises around array-vs-object overrides).

**Write** (always to primary, atomic, with re-read before merge):

```bash
# Writes a top-level key to the primary solopreneur.json.
# Usage: write_solopreneur_config <key> <jq_expression_producing_value>
# Example: write_solopreneur_config todos '{backlog:"todos/backlog",doing:"todos/doing"}'
write_solopreneur_config() {
  local key="$1"
  local value_expr="$2"
  local primary="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/solopreneur.json"
  local tmp

  mkdir -p "$(dirname "$primary")"
  tmp=$(mktemp "${primary}.XXXXXX")

  # Re-read primary at write time (defends against races between concurrent
  # sessions writing different keys). Then build the new JSON via jq -n which
  # accepts arbitrary value expressions, including object literals.
  local existing
  existing=$(cat "$primary" 2>/dev/null || echo '{}')
  echo "$existing" \
    | jq --argjson v "$(jq -n "$value_expr")" ".${key} = \$v" \
    > "$tmp"

  # Atomic publish: rename is atomic on POSIX filesystems, so concurrent readers
  # never see a half-written file.
  mv "$tmp" "$primary"
}
```

Key points:

- **`jq -n "$value_expr"`** evaluates an arbitrary jq expression with no input
  — works for object literals (`{a:1,b:2}`), strings, arrays, etc. The
  earlier draft used `echo "" | jq "$value_expr"` which produced an empty
  string for object literals and made `--argjson` fail.
- **Re-read before merge** so two sessions writing different keys don't
  clobber each other (last write still wins for the same key — that's
  unavoidable without locking, but cross-key writes are now safe).
- **Atomic publish via `mv`** — concurrent readers never see a half-written
  file.

When primary doesn't exist yet, this creates it. Existing
`~/.claude/solopreneur.json` is **never** modified by writes — it remains the
shared baseline.

#### `CLAUDE_CONFIG_DIR` propagation

The helpers run inside skill bash blocks. Skills are LLM-interpreted markdown
executed via the main session's `Bash` tool, which inherits the parent
environment — including `CLAUDE_CONFIG_DIR`. Verified working in
`rebuild-skill-index/SKILL.md:30` (`BASE="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"`).

Subagents dispatched via the `Agent` tool also run their bash via the same
mechanism, so they inherit the same env. The fallback `:-$HOME/.claude` keeps
the helpers safe even if a future runtime strips the var.

### 3. Plan file markers

`merge-pr` recognizes the plan of a branch by two markers in the file. Whoever
writes the plan adds them:

```markdown
<!--
Plan-Branch: fix/sleep-calc
Plan-Branch: feature/another-branch-that-reused-this-plan
-->

## Handoff Context (2026-05-01, branch: fix/sleep-calc)
```

The HTML-comment block at the top is **machine-readable**: each
`Plan-Branch: <branch>` line records a branch that uses (or used) this plan. The
block is invisible in rendered markdown but trivially greppable. One plan can
list multiple branches (when the same plan spans several PRs).

The `## Handoff Context (<date>, branch: <branch>)` heading is a secondary marker
for matching specific sections within a multi-branch plan — date (`YYYY-MM-DD`)
for ordering, branch name for scoping.

### 4. `merge-pr` migration into plugin

Move `~/Agents/skills/hana/merge-pr/SKILL.md` to
`skills/solopreneur/merge-pr/SKILL.md`.

#### What's kept from the personal-skill version

- **Step 0 (worktree-safety scan + cleanup of merged-but-not-removed
  worktrees, while never deleting the current session's own worktree)** —
  this is general-purpose plugin logic and stays as-is.
- **Step 4 (`gh pr merge --squash --delete-branch`)** — unchanged.
- **Step 5 (status report)** — unchanged.

#### What's dropped from the personal-skill version

- **Step 6 (optional backlog batch cleanup via subagent)** — overlaps the
  `todos-cleanup` skill, which already exists in the plugin and does this
  job more thoroughly. Users who want batch cleanup run `/todos-cleanup`.
- **"Repo 路徑（多 repo 專案用）" section** — hardcodes a personal project
  layout (`backend/`, `apple/`, `android/`, `web/`, `browser-ext/`) that
  doesn't generalize. The plugin should not ship with personal directory
  conventions baked in. (Per user decision: not migrated to personal
  CLAUDE.md either — just dropped.)

#### Changes from the current personal-skill version

**Step 2 (Worktree pre-merge cleanup).** The current version does:

```bash
git rm docs/CONTEXT.md 2>/dev/null
git rm -r docs/superpowers/ 2>/dev/null
```

The new flow commits its plan file intentionally — it should land on
`main`, not get rm'd. **But for one release** both legacy `git rm` lines
stay (with `|| true`) to clean up worktrees that pre-date the redesign.
After that release, both lines are dropped (tracked in Open Questions
below).

After the legacy cleanup, add the clean-tree refusal:

```bash
# Legacy cleanup (kept for one release; remove next minor bump)
git rm docs/CONTEXT.md 2>/dev/null || true
git rm -r docs/superpowers/ 2>/dev/null || true
git diff --cached --quiet || {
  git commit -m "chore: remove legacy worktree-specific files before merge"
  git push
}

# Refusal (new): the new flow commits everything intentionally, so anything
# uncommitted at this point is unintentional and must be surfaced.
if [ "$IS_WORKTREE" = "yes" ] && ! git diff --quiet HEAD; then
  echo "Worktree has uncommitted changes after legacy cleanup — refusing to merge."
  echo "Commit or stash first, then re-run /merge-pr."
  exit 1
fi
```

**Step 3 (Move todo) extended with consolidation pass.**

##### 3a. Resolve plan file path

Define **plan roots** = union of `.todos.backlog`, `.todos.doing`, and
`.plans.dir` (whichever are configured + their defaults). The plan file for
this branch lives in one of these roots.

Resolution order (first hit wins):

1. **Plan-Branch marker (primary).** `grep -lE '^Plan-Branch: <branch>$'`
   across all `*.md` in plan roots. Match exact branch name, anchored. This
   is robust against squash-merge, amend, rebase, and rename — the marker
   lives in the file, not in commit history.

2. **Commit-history grep (fallback).** If no marker match (e.g. user manually
   edited the file and lost the marker), search `git log
   --pretty=format:'%H %s' main..HEAD --name-only` for the most recent commit
   matching `docs(handoff): context for <branch>` and pick the `.md` file it
   touched, restricted to plan roots.

3. **No match → skip consolidation entirely.** Not every branch has a plan
   file. Step 3 then proceeds to the regular todo move (existing behavior
   for branches without plans — unchanged).

##### 3b. Rule-based consolidation

For the resolved plan file:

- Find all `## Handoff Context (<date>, branch: <this-branch>)` sections —
  match by branch name in the heading, not just date, so reused plans stay
  scoped.
- Rename the latest matching one to
  `## Final Progress (merged <YYYY-MM-DD>, branch: <this-branch>)` and keep
  its content verbatim as the final state record. **Do not modify checkboxes
  inside the section** — aspirational or skipped items must not be silently
  marked done. Reviewer reads the section and sees what shipped vs. what
  didn't, exactly as the last handoff described.
- Delete **older same-branch** `## Handoff Context` sections (the latest
  supersedes them).
- Sections from **other branches** (different `branch:` value in heading) are
  left untouched — multi-branch plans stay scoped.
- Top-of-file status line (if present, e.g. `Status: doing`) updated to
  `Status: merged <YYYY-MM-DD>`.

##### 3c. Commit consolidation

`docs: consolidate plan progress before merging PR #<N>`.

##### 3d. Move file (state-machine mode only)

`git mv <doing>/<file> <done>/<file>`. Filename: same date prefix preserved
— don't re-date to merge date, the file's git history captures both
creation and merge dates.

Flat mode: file stays in `.plans.dir`. No movement.

##### 3e. Commit move (state-machine only)

`chore: move <file> to done/`.

#### Rationale for rule-based over subagent (S3)

Rule-based consolidation is:

- **Predictable** — same input always produces the same output. A subagent
  could rephrase or reorganize text in ways that lose information.
- **Reviewable** — the user can read a deterministic spec to know what got
  changed; no need to inspect a subagent's reasoning trail.
- **Cheap** — pure shell + maybe a small awk/sed script. No agent dispatch.

The trade-off is the consolidation doesn't synthesize a "what was actually
shipped" summary. That's left to the PR description and commit messages,
which are already reviewed by humans at merge time.

### 5. Sweep existing skills for cascade config path

Hardcoded references to `~/.claude/solopreneur.json`:

| Skill | Sites | Action |
|-------|-------|--------|
| `todos-cleanup` | 3 | Replace read at line 22, write at lines 43–49 |
| `greenlight` | 5 | Replace read at line 130, write at lines 718–725; update doc references at 700, 718 |

Each operational replacement is mechanical: swap the inline `jq -r '.<key>
// empty' ~/.claude/solopreneur.json` with `read_solopreneur_config <key>`
(and the helper-function preamble at the top of each skill that uses it).
Same for writes.

The shared helper definition lives in `_shared/config.md` as the single
canonical source. SKILL.md files are LLM-interpreted markdown, not executed
shell scripts — so each skill that touches config inlines the helper
functions near the top of its bash blocks (verbatim copy from
`_shared/config.md`).

This duplication is acceptable because:

- Skills are read by LLMs, not sourced as shell scripts. There's no runtime
  `import` mechanism to deduplicate against.
- The helpers are ~15 lines each, low maintenance burden.
- Centralizing in `_shared/` lets reviewers verify all copies match — and
  gives `release` / future tooling a single place to grep when the helper
  needs to change.

When the helper changes, all skills get re-synced from `_shared/config.md`
manually (or via a future sync script — out of scope here).

### 6. Backwards compatibility & migration

- **Existing `~/.claude/solopreneur.json` keeps working unchanged.** The
  cascade falls through to it when primary is missing or doesn't have the
  key. Users who never set `CLAUDE_CONFIG_DIR` see no behavior change.
- **Existing worktrees with un-committed `docs/CONTEXT.md` or
  `docs/superpowers/`** continue to merge cleanly — `merge-pr` Step 2 keeps
  both legacy `git rm` lines (with `|| true`) for one release. Both lines
  are dropped in the next minor bump (tracked in Open Questions).
- **Users without `.todos` configured** automatically land in flat mode.
  No state-machine surprises.
- **Plan files predating this redesign** (no `Plan-Branch:` marker)
  fall through to the commit-history grep fallback in `merge-pr` Step 3a.
  If both fail, consolidation is skipped — the merge still succeeds, the
  user just doesn't get the rename/dedupe pass that round.

### 7. Testing strategy

Manual test scenarios (no automated test infra exists in this repo):

1. **Cascade override.** User has `~/.claude/solopreneur.json` with
   `.todos`, sets `CLAUDE_CONFIG_DIR` and creates a primary
   `solopreneur.json` with only `.greenlight` overridden. Verify: `.todos`
   reads from `~/.claude` (fallback), `.greenlight` reads from primary.

2. **`merge-pr` consolidation, single branch.** Plan file with two
   `## Handoff Context` sections (separate dates, same branch) and unchecked
   items. Run `merge-pr`. Verify: only the latest matching section remains,
   renamed to `## Final Progress (merged ...)`, **checkboxes preserved
   verbatim** (not flipped), older same-branch section deleted, file moved
   to `todos/done/`.

3. **`merge-pr` consolidation, multi-branch plan.** Plan with `Plan-Branch:`
   listing two branches and one `## Handoff Context` section per branch.
   Merge from the first branch. Verify: only the first branch's section is
   renamed to `## Final Progress`; the second branch's `## Handoff Context`
   section is untouched.

4. **`merge-pr` flat mode.** Plan in `docs/solopreneur/plans/`, no
   `.todos` config. Run merge. Verify: consolidation runs, file stays in
   `docs/solopreneur/plans/`, no movement.

5. **`merge-pr` legacy worktree compatibility.** Worktree predating the
   redesign with uncommitted `docs/CONTEXT.md`. Run merge. Verify: legacy
   `git rm` removes the file, clean-tree refusal does not fire, merge
   proceeds.

6. **`merge-pr` plan-file resolution fallback.** Plan file present in
    `.plans.dir` but no `Plan-Branch:` marker (manually edited by user).
    Run merge. Verify: commit-history grep finds the file via
    `docs(handoff): context for <branch>` commit, consolidation runs.

## Decisions Log

| ID | Question | Decision | Rationale |
|----|----------|----------|-----------|
| S3 | Merge-time consolidation: rule-based or subagent? | Rule-based + rename `## Handoff Context` → `## Final Progress (merged <date>)` | Predictable, reviewable, cheap; no info loss risk |
| S7 | Auto-flip `[ ]` → `[x]` at consolidation? | **No** | Aspirational/skipped items would be falsely marked done. Reviewer reads the section and infers shipped vs. not-shipped from commit history |
| S8 | Concurrent-write safety for cascade write helper | Re-read primary at write time + atomic `mv` via tempfile | Different keys can be written from concurrent sessions without clobbering |
| S10 | Migrating personal `merge-pr` quirks | Keep Step 0 / Step 4-5; drop Step 6 + Repo paths section | Step 6 overlaps `todos-cleanup`; Repo paths hardcode personal layout |
| Config | One JSON or per-config | Cascade: `$CLAUDE_CONFIG_DIR/` then `~/.claude/` | Zero-migration for existing users; opt-in per-config override |
| Branch→plan mapping | How does `merge-pr` reliably find a branch's plan? | `Plan-Branch:` HTML-comment marker in the plan file (primary) + commit-history grep (fallback) | Marker is robust against squash-merge / amend / rebase / rename; commit grep handles legacy plans without markers |
| Scope | Single PR or split | Single PR | Config helper sweep is mechanical; bundling avoids two-step migration |

## Open Questions / Follow-ups

- **`docs/spec/` vs `docs/superpowers/specs/`** — this spec is at
  `docs/spec/` per the user's CLAUDE.md note about "this repo's docs/spec".
  If `superpowers:writing-plans` later writes a different path, we'll
  reconcile then.
- **Should `merge-pr` also offer to clean up the worktree directory after
  merge?** Currently it relies on the next session's Step 0 to clean stale
  worktrees. Out of scope for this PR.
- **Legacy cleanup removal** — after this PR ships, schedule a follow-up
  one minor bump later to drop both the `git rm docs/CONTEXT.md` and
  `git rm -r docs/superpowers/` lines from `merge-pr` Step 2. Tracked here
  so it doesn't get forgotten.
- **`_shared/config.md` sync mechanism** — currently the helper functions
  are inlined verbatim into each consuming skill. If the helper grows or
  the inline copies drift, build a small sync script (out of scope for
  this PR).

## Implementation order

Suggested commit sequence inside the PR:

1. Add `plugins/solopreneur/skills/_shared/config.md` (cascade helper spec).
2. Sweep the existing hardcoded `~/.claude/solopreneur.json` references to
   inline the cascade helper.
3. Move `merge-pr` from `~/Agents/skills/hana/` into
   `skills/solopreneur/merge-pr/` and extend Step 3 with the
   consolidation pass.
4. Update `.claude-plugin/marketplace.json` if `merge-pr` needs an entry
   (verify how other skills are listed first — they may be auto-discovered
   from `skills/`).
5. Update top-level `CLAUDE.md` if any user-facing convention changed
   (probably not — config schema is internal).
6. Bump `src/solopreneur/plugin.json` patch version on
   release via `/release` skill (don't touch the version manually).
