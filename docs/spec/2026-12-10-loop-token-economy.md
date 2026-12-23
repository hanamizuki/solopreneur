# Loop Token Economy

**Affected skills:** `greenlight` (waiting, reviewer prompts, what the skill body
holds). The autopilot side — running review in a fresh agent — is a separate
change with its own spec.

## Cost model

A review loop is many small model calls, and every call re-reads the whole
context. Weighted in input-token equivalents (input ×1, cache write ×1.25, cache
read ×0.1, output ×5), the cost of a loop is close to

    calls × context size × 0.1   +   output × 5

so the two levers are **how many calls** a loop makes and **how large the
context is** when it makes them. What a call does barely matters: a call that
only sleeps costs the same cache read as one that reviews a file.

The prompt cache does not live equally long everywhere. Measured from usage
records on Claude Code 2.1.325–2.1.328:

| Where | Cache lifetime | Consequence |
|---|---|---|
| Main session | 1 hour | A wait of any practical length stays cached |
| Subagent | 5 minutes | One silence longer than that re-writes the whole context at ×1.25 |

## Measurements

Nineteen `/greenlight` runs from production transcripts (2026-11-10 to
2026-11-30), cut at the Skill call that starts the loop:

| Quantity | Value |
|---|---|
| `SKILL.md` load | ~69k tokens, identical in every run |
| Context already present when the loop starts | median 396k tokens (100k–634k) |
| Model calls inside the loop | median 86 |
| Share of the whole run's weighted cost | median 49% |
| Calls that do nothing but wait (six runs inspected) | 1%–71% of the loop's cost |
| One 17.8-minute silent wait in a subagent | 635k tokens re-written in a single call |
| Diff pasted into two reviewer prompts (34 KB each) | ~35k output tokens |

The waiting share is a subagent problem. Main-session runs sat at 1–2%, because
the harness re-invokes a main session when a background task exits. Dispatched
subagents improvised instead — the worst run issued `sleep 20` eighty-eight
times against a 590k-token context.

## Rules

### Waiting

One wake-up per wait, with the polling done inside the shell.

- **Main session:** one background command that exits on the condition or once
  the check made at the window's deadline returns, then end the turn. The
  harness re-invokes the session. The turn is ended only on the harness's own
  word that the completion will be delivered. Where background tasks are
  switched off, the main session waits the way a subagent does; where a task
  started but its completion may not be delivered, the session stays in its
  turn and waits for that same task — never a second poll beside it. The
  background command carries a watchdog that ends it two minutes after its
  deadline: nothing else could stop it if a read never returned, and the
  session would never be woken. A command cut short this way has printed no
  result, which is read as a failed check, not as a silent gate. The watchdog
  signals the command's whole process group, which takes the stuck read with
  it: `gh` has no request timeout of its own, and a read left behind on every
  retry would pile up. It watches the command it belongs to and ends itself
  within seconds of that command finishing, so a finished wait leaves no timer
  behind. Claude Code starts each command at the head of its own process
  group, and while the watchdog — a member of that group — is alive, the
  group's id cannot pass to another process. Where a shell does not lead its
  own group, the watchdog falls back to ending the shell alone, and the stuck
  read is left to end on its own.
- **Dispatched subagent, and any Codex session:** one foreground call per cycle
  that exits on the condition or once the check made at its 150-second deadline
  returns, re-issued while the window is open. A one-shot `codex exec` run that
  ends its turn is over, so Codex never waits by ending a turn. Waiting
  for a nested subagent uses the same call as a keep-alive, because a
  subagent's report is a notification and gives a shell nothing to test. Codex
  waits for a child it started with `spawn_agent` through that host's
  `wait_agent` instead, where the session offers it.
- **Local CLI review:** one foreground call.
- **A call the harness moved to the background** — it outlived its timeout, or
  ran 180 seconds in a subagent whatever the timeout, as a long local CLI
  review does — is
  never issued again. Its completion arrives as a notification, and whoever
  is waiting — the main session included — stays in its turn with the
  keep-alive call: a call moved this way carries no watchdog, so a session that
  ended its turn on it would never be woken if it hung. The wait is bounded:
  a call still running two cycles past its deadline is stopped and its checks
  are run again, so a read that never returns cannot hold the loop for good.

The last check of every wait starts at its deadline or later: the final sleep
is cut to the time that is left, and a check that began before the deadline and
ended after it is followed by one more. A response in the closing seconds of a
window is therefore read instead of timed out — a false timeout in the feedback
poll would mark a working gate unresponsive — and a call ends two checks after
its deadline at the latest. The 60-second wait for a bot's acknowledgement
follows the same rule.

A gate's poll budget is the moment the registry row's last check used to fall
on — the first wait plus one interval for each further try — counted from the
start of the wait step. A round that ran the reaction handshake for any
reviewer, gate or not, gets 30 seconds on top: the old acknowledgement wait always spent at least that long before the
wait step began, and the quicker one may spend none. So polling more often
gives no reviewer less time than before. It is the least a gate is given before it counts as
silent, not a cutoff: the last cycle may run past it, and a verdict read there still counts.
A window that another reviewer's findings closed early has not given the gate
its budget, so a gate that was silent in it is not recorded as unresponsive.

Whatever a wait learns has to be printed before the call returns: a shell
variable does not outlive the call, so a loop that only assigns its result
leaves the next step unable to tell a response from a timeout. The feedback
poll prints a check that returned nothing as failed, never as zero: a default
would let an unread channel pass for an empty one. Its two verdict reads have
no such marker, because an empty value is also what an unanswered gate returns:
when the poll's output shows a `gh` or `jq` error, the checks are run again
before the gate is classified as silent. The 60-second wait for a bot's 👀
after a trigger carries no failure marker, on purpose: a failed read taken for
a missing 👀 costs a re-post of the trigger (that wait allows two), and no
verdict depends on its count. A reply from the bot ends that wait as well as a
👀 does: a bot that is out of review quota answers with a comment and no
reaction, and re-posting the trigger to it only draws the same notice again.

The same holds for helpers. The sweep of every collected reviewer's comment and
review bodies runs once, after the window has closed, in a call of its own —
inside the poll it would print every body again on every pass. That call has to
carry the helper and the cursor values it uses: a helper defined in an earlier
call is gone, and the comment channel would read as empty rather than fail.
The sweep reads each channel once, so a read that fails there is not made up by
a later pass: an error in its output means the channel was not read, and the
sweep is run again before the round is classified.

A keyword match on the gate's comment is provisional. The poll stops on it so
that the comment's first lines can be read; a match that turns out to be
boilerplate did not close the window, and the poll goes on for what is left of
the budget, matching only a newer comment. Classifying at that point would take
the boilerplate for the gate's response.

Why these shapes, each verified on the current harness:

- A long bare `sleep` as its own command is rejected (`sleep 30; …` is blocked,
  in the main session and in subagents alike). A `sleep` inside a loop is not.
- A subagent that ends its turn while its own background work is running is
  resumed when that work finishes — but its dispatcher first receives the
  parked message as an interim result. A dispatcher that expects a final answer
  can mistake it for one, so subagents block in the foreground instead.
- A foreground command that has run for 180 seconds is moved to the background
  by the harness, which leaves the caller holding a second wait. In a subagent
  this held whatever the timeout (seen with 300- and 590-second timeouts). In
  the main session it held with no timeout set, while a 300-second timeout ran
  out in full before the same move. A 150-second
  cycle leaves its last check room to return before that: the loop never starts
  a sleep that would end past its deadline, so a call lasts 150 seconds plus
  two condition checks at the most. A check is not bounded: one that hangs carries the
  call past the limit, and the harness then moves it to the background, keeps
  its output and notifies the caller when it completes.
- The same cycle keeps a subagent inside its five-minute cache lifetime. With a
  context of size C, a wake-up costs 0.1 C and a cold re-write 1.25 C, so
  staying warm is cheaper for any wait shorter than about 30 minutes.

### Reviewer prompts carry the diff command

Internal reviewers are given the command that produces the diff and the
worktree to run it in, never the diff text. Both ends of the range are resolved
to SHAs once, before dispatch, so every reviewer reads the same patch whenever
it runs.

In PR mode the range starts where the PR's branch left the branch it targets.
GitHub is asked for that commit, so it does not depend on what a local branch is
up to date with or what a remote is called. Sizing, internal reviewers and local
CLI reviewers all use it. It is resolved again every round, and once more before
findings are fixed or a verdict is accepted, because a PR can be retargeted while
the loop runs, its target can be reset, and its branch can take in newer commits
of the target. Each of those moves the start, and any other start is a different
diff — a later one can bring changes in as well as take them out. So the run
starts over, internal review included, and never acts on what was said about the
old diff. The size can only go up and the rounds already run still count, so
starting over cannot stretch a run past its cap.

A range that cannot be established stops the run. It is never replaced by a branch
name, which can be stale, missing or simply the wrong branch without any error. A
checkout that is not at the PR's current head — not pushed, behind, or another
branch — stops it too: its range would be readable, and about other changes than
the ones the reviewers on GitHub see.

The prompt tells the reviewer to review that command's output instead
of detecting the scope itself: `specialist-review`'s own detection would pick
the PR's diff on GitHub in PR mode, and on a clean `main` with no PR — the
post-commit case — it ends by asking what to review. A reviewer reads the diff
with its own tools either way; pasted content is additionally re-emitted by the
dispatcher, as output tokens, once per reviewer.

### The skill body carries only what every run needs

`SKILL.md` is loaded whole on every run and then re-read on every call, so its
size is paid once per model call. Parts that only one mode or one opt-in
reviewer uses live in `references/` and are read when a run takes that path:

| File | Read when | Size |
|---|---|---|
| `references/uncommitted-mode.md` | `MODE=uncommitted` | 4.7 KB |
| `references/post-commit-mode.md` | `MODE=post-commit`; in PR mode only for the `agy` recipe | 27.2 KB |
| `references/grok-cli.md` | `grok-cli` is in `trigger[]` or the caller named it | 6.7 KB |

The move is a pure relocation. The skill body keeps a short stub under each
moved heading, so every in-file anchor still resolves, and links from a
reference back to a shared section point at `../SKILL.md`. A PR-mode run loads
148 KB instead of 185 KB — about 14k tokens fewer on every call. The one
exception is a run that adds the opt-in `agy` reviewer: it reads the
post-commit reference as well, 175 KB in all.

`tests/skill-sync.test.mjs` keeps the split honest: every reference the body
points at exists, no reference is orphaned, links between the files resolve,
and the shell-shape guard covers the references as well as the body.

### The loop comes first, because a compaction keeps only the start

After a compaction Claude Code puts back the start of each invoked skill and drops
the rest. Its documentation says 5,000 tokens. Measured on 2.1.357, the amount
follows the auto-compact window: 20,000 characters with a window of 100k or 200k
tokens, 60,000 with 700k. The loop's steps begin past character 100,000, out of
reach of either amount. The run's arguments go as well, because they are appended
after the last line.

A run rarely goes back for them unprompted. The copy arrives introduced as
context whose skill must not be re-executed, and the summary usually names the
next step, so the run carries on from the summary. Of 45 production compactions
after which a run went on handling external reviews, five were followed by a read
of the skill file, one of them before anything else was done.

The body therefore opens with the round-by-round skeleton and one rule: read the
steps back before the run's next action.

- The rule is keyed to the marker the harness leaves at the cut. A run can see
  that marker; it would have to infer a compaction.
- It says that reading is not re-running, because the introduction forbids the
  latter.
- It says that one shell result cannot carry the section, because runs that
  printed it from the shell got a shortened copy.
- The steps themselves stay in one place, under Main Loop.

A shorter body would not replace the rule: what a run reads from a reference file
leaves the context in the same compaction. `tests/skill-sync.test.mjs` keeps the
rule and the skeleton inside the first 10,000 characters, half of the smaller
amount measured, and allows one copy of the skeleton.

## Verification

Wording check for the waiting rule: dispatched subagents (`sonnet`, plus two
runs on the session model) each waited for a simulated gate response and were
scored from their transcripts.

| Text under test | Wait | Runs | Behaviour |
|---|---|---|---|
| Previous text | ~3 min | 3 | Three different shapes: one ended its turn mid-wait, so its dispatcher received an interim result; two blocked with a 600-second timeout |
| Rule with a 270-second cycle | ~3 min | 5 | All five: one foreground call, no early end of turn |
| Rule with a 270-second cycle | 6–8 min | 4 | The harness moved every first call to the background at 180 seconds, and each run then spent a second call waiting on it — the reason the cycle sits below 180 |
| Rule with a cycle below 180 seconds | ~5 min | 3 | All three: one foreground call per cycle, re-issued in the same shape; none moved to the background, none ended its turn early |

The last row ran with a 170-second cycle. The shipped value is 150, which leaves
the final condition check room to finish before the harness would move the call
to the background.

On Codex the rule was run in two one-shot `codex exec` sessions (CLI 0.174.0,
two reasoning efforts, ~3.5 min and two cycles each). That host's shell tool
hands a command that is still running back to the agent after at most 30
seconds, so the two cycles cost five or six tool calls rather than two. Both
runs kept waiting on the same command until it printed its result and only then
issued the next cycle; neither started a second loop, and neither ended its
turn early. The skill states that behaviour as the rule for Codex, without
naming a tool, because the tool differs by session type.

The watchdog was run on the current harness as the first line of a background
command. With a stand-in read that never returns, the command was ended at the
watchdog's time and the session was notified of its exit; a command that
finished normally was notified at once, and its watchdog was gone seconds
later. Both cases behave the same under bash and zsh. The stand-in read sat in
a pipeline inside a command substitution, as the real checks do: it was gone
with the command wherever the shell led its own process group — which both a
foreground and a background command do on the current harness — and outlived
it where the shell did not.

One external round was then run for real from a main session, following this
text against an open PR, with the Codex bot as the gate and the local Codex CLI
and CodeRabbit collected. The acknowledgement wait ran as one call. The gate
poll ran as one background command with the watchdog: the session was woken
when it printed its result — a quota notice, matched on the first pass — and
the watchdog was gone. The local CLI review, a foreground call with a
five-minute timeout, was moved to the background at that timeout; its
completion notice and the poll's both arrived inside the turn, after the next
tool call. The body sweep ran once, in its own call, and returned the gate's
notice. In that run the bot answered with its quota notice thirteen seconds
after the trigger and never reacted, which is why a reply counts as receipt.

Wording check for the re-read rule: for each of three models (`claude-opus-5-5`,
`claude-opus-5-6`, `claude-fable-5-2`), one run on the previous text was stopped in
round 2, right after it had read the gate's finding, and compacted. That state was
then replayed with either text put back in place of the skill, everything else
equal. A run counts as reading first when it opened the skill's steps before it
dispatched the fix, changed a file or posted anything.

| Text under test | Kept after the compaction | Read the steps first |
|---|---|---|
| Previous text | 20,000 characters | 1 of 15 |
| Previous text, summary naming the skill's directory | 20,000 characters | 0 of 6 |
| Previous text | 60,000 characters | 2 of 6 |
| Rule without the reading hint, same three conditions | both | 27 of 27; in 8 the shell cut the output |
| Shipped rule | both | 14 of 14; the shell cut none |

One more replay of the shipped rule was stopped early by the test harness and is
not counted.

Three complete runs of the shipped text, one per model, were compacted
automatically in the middle of the loop, one of them twice. After every compaction
the run read the section back before it changed or posted anything, and all three
ended clean in round 3, as the simulated gate was scripted to. Not exercised: a
compaction inside Phase 1 or 2, one in a post-commit or uncommitted run, and any
on Codex.

## Not covered here

- Moving the shell blocks that remain in `SKILL.md` into `scripts/`. Code fences
  are about a third of the body, and close to half of that is comment lines.
- How many internal reviewers each size runs. Reviewer and fixer subagents were
  33–48% of a whole autopilot session's cost in the two sessions measured, but
  trimming them is a review-quality decision, not a mechanical saving.
