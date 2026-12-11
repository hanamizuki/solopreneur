# docs(todos): close the wave-workflow args-parse todo

## Requirements
- `todos/backlog/2026-07-16_wave-workflow-args-defensive-parse.md` asks for a
  defensive `args` parse in the wave-workflow script. That fix shipped long ago
  (PR #129, released as solopreneur 0.5.33 on 2026-07-21), but the todo still
  sits in `backlog/`.
- Move the file to `todos/done/` with `git mv`, keeping its name.
- Add a completion header directly under the title, in the style other
  `todos/done/` files use:
  - `**Created:** 2026-07-16`
  - `**Completed:** 2026-07-20`
  - `**Status:** Complete` — followed on the same line by where it was fixed
    (#129) and released (solopreneur 0.5.33, 2026-07-21), and one sentence
    naming where the guard and its test live today.
- Leave the rest of the file as it is: it is the record of why the fix was
  needed.
- Constraints: touch nothing outside `todos/`. No code, no skill text, no
  generated packages, no version bump, no CHANGELOG entry.

## Files to Read
- todos/backlog/2026-07-16_wave-workflow-args-defensive-parse.md (the todo being closed)
- todos/done/2026-08-10_codex-publication-safety.md (header style of a finished todo)
- skills/solopreneur/autopilot/references/wave-workflow.md (the guard: `typeof args === "string"`)
- skills/solopreneur/autopilot/tests/wave-workflow.test.mjs (the test: "args delivered as a JSON string behave the same")
- CHANGELOG.md (the 2026-07-21 entry, solopreneur 0.5.32 → 0.5.33)

## Files to Create/Modify
- todos/backlog/2026-07-16_wave-workflow-args-defensive-parse.md — moved away (`git mv`)
- todos/done/2026-07-16_wave-workflow-args-defensive-parse.md — the moved file, with the completion header

## Acceptance Criteria
- [ ] `test ! -e todos/backlog/2026-07-16_wave-workflow-args-defensive-parse.md && test -f todos/done/2026-07-16_wave-workflow-args-defensive-parse.md`
- [ ] `grep -n "Status:\*\* Complete" todos/done/2026-07-16_wave-workflow-args-defensive-parse.md` prints one line, and that line names #129 and 0.5.33
- [ ] `git diff --name-only --no-renames origin/main...HEAD` lists exactly those two paths
- [ ] `grep -c 'typeof args === "string"' skills/solopreneur/autopilot/references/wave-workflow.md` prints at least 1 — what the header claims is true on this branch
- [ ] `cd skills/solopreneur/autopilot && node --test tests/*.test.mjs` passes — the test the header cites exists and is green

## Notes
- A commit hook in this repository enforces the author identity. When it
  rejects a commit, follow the instruction it prints and retry; do not bypass
  it. Add no attribution or co-author trailer to the commit message.
- Stage with explicit paths (`git add -- <path>`), never `git add -A`.
- The file is English prose in a public repository; write the header in English.
