# greenlight / autopilot token work: checks owed before release, and follow-ups

> **Status (2026-12-12):** the two runs owed before the release were made on
> 2026-12-11 (below); one part of the second is still open, and the runs added
> follow-ups 11–15. Verify each premise below against the current text before
> acting; some may no longer apply.

## The runs owed before the release

1. **Autopilot's staged dispatch, end to end — done.** A run-now of a small
   docs task (`docs/loops/2026-12-11_close-args-parse-todo/`): the implement
   agent opened #217 (8 minutes, 26 model calls), a fresh review agent ran
   `/greenlight`, the CI gate and `/merge-pr` in that worktree (27 minutes, 31
   model calls), and the orchestrator confirmed `MERGED` with GitHub. The
   review agent ran the *installed* greenlight and merge-pr, not this
   repository's text: the Skill tool loads the installed plugin.
2. **A greenlight gate wait from a main session — done in part**, following
   this repository's text. The poll ran as one background command with the
   watchdog and woke the session in each case: a reply already there (first
   pass), a reply arriving mid-wait (eighth pass), and no verdict for the whole
   seven-minute budget (14 passes, the last one after the deadline). Still
   unexercised: a gate that answers with a real review — the Codex bot was out
   of review quota and CodeRabbit skips bot-authored PRs — and with it Step
   2c's `record` write-back and persisting an explicitly named gate.

## Follow-ups

3. `codex review … 2>&1` hands the model the CLI's whole session log (about
   0.5 MB in that run) for a review that is about 2 KB on stdout. Send stderr
   to a file and read stdout only.
4. In the main session, tool calls sent in one message ran one after another,
   so a foreground local-CLI review held the gate poll back by its full
   duration. Start the CLI review as a background command, or the poll first.
5. Greenlight compares a PR with the branch it targets, but two places next to
   it still assume `main`: `/specialist-review` run on its own on a branch with no
   PR (`git diff main...HEAD`), and Codex Autopilot V1, whose preflight refuses
   any other base because Greenlight used to size against `main`. That reason is
   gone; lifting the refusal needs its own check of the rest of that flow.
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
11. A gate that answers "Review skipped" (CodeRabbit on a bot-authored PR) has
    answered, so Step 2b reads the round as responded and, with no findings,
    clean — though nothing was reviewed.
12. The Workflow harness relays the request that started the run to every agent
    as the only user voice. Launched from an unrelated request, the review agent
    spent six minutes establishing from the session's transcript that the merge
    was authorised before it went on. Say in the run-now text what a dispatched
    agent may rely on.
13. `/merge-pr` run inside the PR's worktree: `gh pr merge --delete-branch`
    reports a failure after it has merged (it cannot switch the checkout back
    to `main`), and Step 0's `git worktree remove --force` loop was refused by
    Claude Code's own command check. The worktree and both branches were left
    for the orchestrator to remove.
14. `ios-dev:ios-patterns` is published to Codex and carries an escaped
    placeholder (a Swift regex example). Codex does not consume the backslash,
    so the example probably reads wrong there — verify, then rewrite it
    without the token.
15. No test runs the sizing cascade or the feedback readers. The rewrite that
    took positional parameters out of them was checked by a one-off harness.
