# greenlight / autopilot token work: checks owed before release, and follow-ups

> **Status (2026-12-11):** not started. #209 (greenlight waiting rule), #211
> (greenlight body split) and #210 (autopilot staged dispatch) merged after
> review, with two end-to-end runs still owed. Do both before the next
> `/release` that ships the `solopreneur` plugin. Verify each premise below
> against the current text before acting; some may no longer apply.

## Owed before the next release

1. **Run autopilot's staged dispatch end to end once** — a run-now on a small
   task, in a session that skips permission prompts: the implement agent opens
   the PR, a fresh review agent runs `/greenlight` in that worktree and merges,
   and the orchestrator confirms the merge with GitHub. So far only the wave
   script has run, against a mocked runtime.
2. **Run one full-length greenlight gate wait against a bot that reviews.**
   The one real round (2026-12-11, on #210) met a Codex bot that was out of
   review quota, so the poll ended on its first pass. Still unexercised: a wait
   of up to twenty minutes as one background command, Step 2c's `record`
   write-back, and persisting an explicitly named gate.

## Follow-ups

3. `codex review … 2>&1` hands the model the CLI's whole session log (about
   0.5 MB in that run) for a review that is about 2 KB on stdout. Send stderr
   to a file and read stdout only.
4. In the main session, tool calls sent in one message ran one after another,
   so a foreground local-CLI review held the gate poll back by its full
   duration. Start the CLI review as a background command, or the poll first.
5. PR mode assumes the base is `main` throughout (Phase 1's diff range, the
   CLI reviewers' `--base main`, sizing). A stacked PR is reviewed against the
   wrong base.
6. `/specialist-review` still pastes the diff into each reviewer's prompt;
   greenlight's Phase 1 now hands over the diff command instead.
7. Autopilot's review agent prefixes every command with `cd <worktree>`; a
   session that asks for approval on such compound commands stalls after the
   PR is open. Accepted as a stated requirement in #210. If allowlist-only
   unattended runs matter: a launch-time check that stops before any PR is
   opened, or a fall-back to the single-agent flow.
8. The transient-review-halt retry matches `reason_class: transient-dependency`
   inside the row's `error` text. Reviewers asked three times for a separate
   field filled only from a real halt payload.
9. Two harness paths the waiting rule describes were never run: a main session
   with background tasks switched off, and a background task whose completion
   notice may not be delivered.
10. Phase 1's reviewer count and model per size were left alone. Measure what
    each reviewer's findings were worth before changing either.
