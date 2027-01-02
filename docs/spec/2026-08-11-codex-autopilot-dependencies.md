# Codex Autopilot dependency closure

**Status:** Accepted for Codex exec, TUI, and App

**Surfaces:** Codex exec, TUI, and App

**Support level:** Degraded

**Skills:** `plan-review`

## Outcome

Autopilot Codex V1 needs one internal dependency beyond Greenlight. This
slice provides the contract Autopilot's run-now, single-PR engine calls:

- `plan-review internal` performs pre-implementation technical and lean review
  without external-model review, adjudication, or write-back.

Attended Plan Review also supports the complete flow on Codex, using Claude CLI
for the outside opinion. Autopilot continues to request only `internal`.

The canonical skill bodies remain shared with Claude Code. Host routing is
selected through `CODEX_THREAD_ID`; Claude's existing full flows remain the
default when it is unset.

## Plan Review Codex profile

The whole-token `internal` mode runs document resolution, technical vetting,
the lean check, and findings merge through R2. It never invokes Stage 3,
user adjudication, or write-back. Full mode adds a Claude CLI outside opinion,
then lets the user adjudicate each finding before the host writes adopted
changes back to the original document. Without an interactive user it skips
Stage 3 and stops at R2; a conversational plan has no file to write back to.

The Claude reviewer uses the matching configured profile and subscription
authentication, never a metered API fallback. Before dispatch, the host verifies
the effective provider, endpoint, and subscription authentication from inherited
environment and active settings using documented CLI precedence; login status
alone is insufficient. An unconfirmed or unapproved endpoint skips Stage 3.
The host supplies the full plan and relevant repository file contents with
original line numbers, validating paths and disclosing omissions. It also
inventories and inspects automatically loaded context for the selected profile
and working directory: `CLAUDE.md`, recursive imports, rules, and auto-memory.
Sensitive or incompletely established context skips Stage 3 without sending.
Provider, endpoint, all content sources, and approximate total input size,
including added context, must be approved before dispatch; reused approval must
cover the same material, added context, provider, and endpoint. The child has no
parent conversation history, built-in tools, MCP tools, or skills; disabling
these does not disable automatically loaded context. This is not an OS sandbox.
Only the host can collect more evidence or write approved revisions.

Unavailable Claude or Python, or declined approval skips Stage 3. The wrapper
enforces a 300-second deadline, terminates and reaps a timed-out reviewer, and
removes its prompt even on failure. A timeout, nonzero exit,
empty response, or missing verdict marks it failed, never a clean review. Both
paths preserve the Stage 1–2 findings and allow attended adjudication. Temporary
prompt and plan copies are removed on every exit path.

For each detected platform, reviewer selection is:

1. an available matching custom agent;
2. the built-in Codex `explorer`;
3. evidence-backed inline vetting when spawning is unavailable or rejected at
   the current thread depth.

Named reviewers use a clean-context fork (`fork_turns="none"`), which Codex
requires when selecting an agent type. The selected path is reported. A
narrated dispatch that did not create a child is not accepted. Context7 remains
optional; Codex may use web search against primary official documentation for
the same bounded API checks.

A completed `internal` review includes a severity-derived `Verdict`, Stage 1
and Stage 2 findings, and `findings only — nothing written`. A no-plan exit
emits its fail-closed Verdict and stops before those stages.

## Limitations

- Full Codex Plan Review requires an interactive user for adjudication and
  write-back, and a subscription-authenticated Claude CLI for Stage 3.
- Claude can cross-check only supplied evidence; omissions must be disclosed.
- Codex Plan Review may use a generic explorer or inline vetting instead of a
  platform-specific reviewer.
- Live acceptance exercised the built-in explorer path. Custom-agent and
  depth-limited inline fallbacks remain for Autopilot V1 acceptance.
- This slice does not publish Autopilot, multi-PR waves, or scheduling.

Current Codex releases expose subagent activity in the desktop App, CLI, and
IDE and provide built-in `explorer` and `worker` agents; the profile follows
that documented surface rather than Claude-specific Agent or Workflow tools.

## Acceptance

### A1 Registry and publication

Accepted. Regeneration produced no drift outside the intended files.
`./scripts/validate-codex.sh` passed the registry validator, local install
smoke, 45 Python tests, and 68 bootstrap tests; the official plugin validator
and both skill validators also passed. The publication fixture exposes its
canary plus exactly the skills the registry includes, and so does the generated
production plugin; Autopilot remains absent.

### A2 Codex exec Plan Review internal

Accepted on Codex CLI 0.147.0. Root thread
`019ff175-295b-7680-9f0a-10cd3987d6b9` loaded the candidate skill and created
exactly one real `explorer` child,
`019ff175-b0c6-7622-b1ad-16e271ca2aec`, with `fork_turns="none"`. The run
returned a Verdict, Stage 1, Stage 2, skipped Stage 3, and ended with
`findings only — nothing written`. The before/after byte manifest was
identical.

### A3 Codex TUI Plan Review internal

Accepted in real interactive TUI thread
`019ff17a-bce3-7391-b885-e771d26a7194`. It returned the required Verdict and
Stage 1/Stage 2 report, skipped Stage 3, and left the before/after byte manifest
unchanged.

### A4 Codex App Plan Review internal

Accepted through the App protocol. Thread
`019ff17b-ff86-7ef1-aa07-ffb3ff82d35d`, turn
`019ff17c-28c0-7b91-8f86-0baebcb547d5`, received the candidate skill as an App
`skill` input item, returned the required sections, and left the before/after
byte manifest unchanged.

## Autopilot handoff

All dependency gates are accepted, so Autopilot Codex V1 may begin. Its PR
worker will reuse the existing lifecycle and substitute Codex-native dispatch
plus explicit worktree ownership; the dependency contracts in this document
require no Workflow or Cron emulation.
