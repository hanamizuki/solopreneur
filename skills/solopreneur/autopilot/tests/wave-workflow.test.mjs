/**
 * Runs the wave-workflow script — the one fenced `js` block in
 * references/wave-workflow.md — against a mocked Workflow runtime.
 *
 * The script has no filesystem access at run time and is handed to the
 * Workflow tool as text, so it cannot be imported. The test reads it the same
 * way the orchestrator does: out of the fence.
 */

import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const read = (rel) => fs.readFileSync(path.join(here, '..', rel), 'utf8');
const workflowDoc = read('references/wave-workflow.md');
const template = read('references/pr-subagent-template.md');

const fences = [...workflowDoc.matchAll(/^```js\n([\s\S]*?)^```$/gm)];
assert.equal(fences.length, 1, 'wave-workflow.md must hold exactly one js fence');

// The runtime wraps the body in an async function and strips the meta export;
// `args`, `agent` and `parallel` are the only globals the script may touch.
const AsyncFunction = Object.getPrototypeOf(async () => {}).constructor;
const script = new AsyncFunction('args', 'agent', 'parallel',
  fences[0][1].replace('export const meta', 'const meta'));

// parallel() is a barrier that turns a throwing thunk into null.
const parallel = (thunks) => Promise.all(thunks.map((t) => t().catch(() => null)));

const pr = (over = {}) => ({
  id: 'pr1',
  branch: 'feature/x',
  title: 'feat: x',
  subagent: 'ai-engineer',
  prompt: 'IMPLEMENT',
  review_prompt: 'REVIEW #{PR_NUMBER} in {WORKTREE_PATH} ({WORKTREE_PATH})',
  files: ['a.py'],
  ...over,
});

const implemented = {
  pr_id: 'pr1', status: 'success', github_number: 7, worktree_path: '/wt/pr1', error: null,
};
const merged = {
  pr_id: 'pr1', status: 'success', github_number: 7,
  review_summary: { rounds: 2, fixed: 1, pushed_back: 0 }, error: null,
};

/**
 * Mock runtime: replies are consumed in call order and every call is recorded.
 * An Error reply is thrown, the way agent() throws once the token budget is spent.
 */
function runtime(replies) {
  const calls = [];
  const agent = async (prompt, opts) => {
    calls.push({ prompt, opts });
    const reply = replies.shift();
    if (reply instanceof Error) throw reply;
    return reply;
  };
  return { calls, agent };
}

test('review and merge run in a second agent that reuses the implement worktree', async () => {
  const { calls, agent } = runtime([implemented, merged]);
  const out = await script({ prs: [pr()], max_retries: 2 }, agent, parallel);

  assert.equal(calls.length, 2);
  assert.equal(calls[0].prompt, 'IMPLEMENT');
  assert.equal(calls[0].opts.isolation, 'worktree');
  assert.equal(calls[0].opts.agentType, 'ai-engineer');
  assert.ok(calls[0].opts.schema.required.includes('worktree_path'),
    'the implement stage must be forced to report where its worktree is');

  // Every placeholder occurrence is filled, and the review agent gets NO
  // worktree of its own: a second worktree could not check out the PR branch.
  assert.equal(calls[1].prompt, 'REVIEW #7 in /wt/pr1 (/wt/pr1)');
  assert.equal(calls[1].opts.isolation, undefined);

  assert.deepEqual(out, {
    results: [{
      pr_id: 'pr1', stage: 'review', status: 'success', github_number: 7, worktree_path: '/wt/pr1',
      review_summary: merged.review_summary, error: null, attempts: 1,
    }],
  });
});

test('a clean pre-PR failure is retried, then reviewed once it opens a PR', async () => {
  const noPr = { pr_id: 'pr1', status: 'failed', github_number: null, worktree_path: null, error: 'tests' };
  const { calls, agent } = runtime([null, noPr, implemented, merged]);
  const out = await script({ prs: [pr()], max_retries: 2 }, agent, parallel);

  assert.equal(calls.length, 4);
  assert.equal(out.results[0].status, 'success');
  assert.equal(out.results[0].attempts, 3);
});

test('an implement failure that already opened a PR is terminal and skips review', async () => {
  const stuck = { pr_id: 'pr1', status: 'blocked', github_number: 9, worktree_path: '/wt/pr1', error: 'push rejected' };
  const { calls, agent } = runtime([stuck]);
  const out = await script({ prs: [pr()], max_retries: 2 }, agent, parallel);

  assert.equal(calls.length, 1);
  assert.deepEqual(out.results[0], {
    pr_id: 'pr1', stage: 'implement', status: 'blocked', github_number: 9, worktree_path: '/wt/pr1',
    review_summary: null, error: 'push rejected', attempts: 1,
  });
});

test('an implement stage that never returns is reported failed without a review', async () => {
  const { calls, agent } = runtime([null, null, null]);
  const out = await script({ prs: [pr()], max_retries: 2 }, agent, parallel);

  assert.equal(calls.length, 3);
  assert.equal(out.results[0].status, 'failed');
  assert.equal(out.results[0].github_number, null);
  assert.equal(out.results[0].attempts, 3);
});

test('success without a PR number or a worktree path is blocked before review', async () => {
  for (const broken of [{ github_number: null }, { worktree_path: null }, { worktree_path: '' }]) {
    const { calls, agent } = runtime([{ ...implemented, ...broken }]);
    const out = await script({ prs: [pr()], max_retries: 2 }, agent, parallel);

    assert.equal(calls.length, 1, JSON.stringify(broken));
    assert.equal(out.results[0].status, 'blocked', JSON.stringify(broken));
  }
});

test('a review agent that dies keeps the PR number so the PR can be finished by hand', async () => {
  const { calls, agent } = runtime([implemented, null]);
  const out = await script({ prs: [pr()], max_retries: 2 }, agent, parallel);

  assert.equal(calls.length, 2, 'a PR that is already open is never re-implemented');
  assert.equal(out.results[0].status, 'failed');
  assert.equal(out.results[0].github_number, 7);
  assert.equal(out.results[0].worktree_path, '/wt/pr1');
  assert.match(out.results[0].error, /#7/);
  assert.match(out.results[0].error, /check PR #7 — if it is still open/);
});

test('a review agent() call that throws keeps the PR number as well', async () => {
  const { calls, agent } = runtime([implemented, new Error('token budget spent')]);
  const out = await script({ prs: [pr()], max_retries: 2 }, agent, parallel);

  assert.equal(calls.length, 2);
  assert.equal(out.results[0].status, 'failed');
  assert.equal(out.results[0].github_number, 7);
  assert.equal(out.results[0].worktree_path, '/wt/pr1');
  assert.match(out.results[0].error, /token budget spent/);
});

test('a review that stops is passed through with its error, so a transient halt reaches the orchestrator', async () => {
  const halted = {
    pr_id: 'pr1', status: 'blocked', github_number: 7, review_summary: null,
    error: 'greenlight halt; reason_class: transient-dependency; payload: docs/loops/x/halts/h.md',
  };
  const { agent } = runtime([implemented, halted]);
  const out = await script({ prs: [pr()], max_retries: 2 }, agent, parallel);

  assert.deepEqual(out.results[0], {
    pr_id: 'pr1', stage: 'review', status: 'blocked', github_number: 7, worktree_path: '/wt/pr1',
    review_summary: null, error: halted.error, attempts: 1,
  });
});

test('an implement retry that throws keeps what the earlier attempt reported', async () => {
  // Attempt 1 fails before opening a PR but keeps its worktree; attempt 2's
  // agent() call throws. The row must still say where that worktree is.
  const kept = { pr_id: 'pr1', status: 'failed', github_number: null, worktree_path: '/wt/pr1', error: 'tests failed' };
  const { calls, agent } = runtime([kept, new Error('token budget spent')]);
  const out = await script({ prs: [pr()], max_retries: 1 }, agent, parallel);

  assert.equal(calls.length, 2);
  assert.equal(out.results[0].status, 'failed');
  assert.equal(out.results[0].worktree_path, '/wt/pr1');
  assert.equal(out.results[0].attempts, 2);
  assert.equal(out.results[0].stage, 'implement');
});

test('an implement call that throws ends the attempts instead of being retried', async () => {
  // A throw may come after the attempt pushed its branch or opened its PR, so a
  // fresh attempt could collide with what it left. A null return is retried; a
  // throw is not.
  const { calls, agent } = runtime([new Error('agent errored'), implemented, merged]);
  const out = await script({ prs: [pr()], max_retries: 2 }, agent, parallel);

  assert.equal(calls.length, 1, 'no second implement attempt after a throw');
  assert.equal(out.results[0].status, 'failed');
  assert.equal(out.results[0].attempts, 1);
  assert.match(out.results[0].error, /agent errored/);
});

test('a later failure that kept no worktree does not erase the path an earlier attempt reported', async () => {
  // The earlier attempt's worktree is still on disk; the row is the only place
  // the orchestrator learns where.
  const kept = { pr_id: 'pr1', status: 'failed', github_number: null, worktree_path: '/wt/pr1', error: 'tests fail' };
  const bare = { pr_id: 'pr1', status: 'failed', github_number: null, worktree_path: null, error: 'still failing' };
  const { calls, agent } = runtime([kept, bare]);
  const out = await script({ prs: [pr()], max_retries: 1 }, agent, parallel);

  assert.equal(calls.length, 2);
  assert.equal(out.results[0].status, 'failed');
  assert.equal(out.results[0].error, 'still failing');
  assert.equal(out.results[0].worktree_path, '/wt/pr1');
});

test('an earlier attempt\'s worktree never stands in for a success that reported none', async () => {
  const kept = { pr_id: 'pr1', status: 'failed', github_number: null, worktree_path: '/wt/old', error: 'tests fail' };
  const noPath = { pr_id: 'pr1', status: 'success', github_number: 7, worktree_path: null, error: null };
  const { calls, agent } = runtime([kept, noPath]);
  const out = await script({ prs: [pr()], max_retries: 1 }, agent, parallel);

  assert.equal(calls.length, 2, 'no review is dispatched on a path the PR never reported');
  assert.equal(out.results[0].status, 'blocked');
  assert.equal(out.results[0].worktree_path, null);
});

test('every row says which stage produced it, so only a review halt can be retried as one', async () => {
  // The orchestrator re-dispatches the review agent on a transient review
  // halt. An implement failure whose error merely quotes the same words (a
  // failing test's output, say) must not be mistaken for one.
  const quoted = 'acceptance test failed: expected "reason_class: transient-dependency"';
  const afterPr = { ...implemented, status: 'failed', error: quoted };
  const first = runtime([afterPr]);
  const out1 = await script({ prs: [pr()], max_retries: 0 }, first.agent, parallel);
  assert.equal(first.calls.length, 1);
  assert.equal(out1.results[0].stage, 'implement');

  const halted = { ...merged, status: 'blocked', error: 'reason_class: transient-dependency; payload docs/loops/x/halts/1.md' };
  const second = runtime([implemented, halted]);
  const out2 = await script({ prs: [pr()], max_retries: 0 }, second.agent, parallel);
  assert.equal(out2.results[0].stage, 'review');

  const third = runtime([new Error('budget spent')]);
  const out3 = await script({ prs: [pr()], max_retries: 0 }, third.agent, parallel);
  assert.equal(out3.results[0].stage, 'implement');
});

test('an implement agent() that throws still yields a full failed row', async () => {
  const { agent } = runtime([new Error('token budget spent')]);
  const out = await script({ prs: [pr()], max_retries: 2 }, agent, parallel);

  assert.deepEqual(Object.keys(out.results[0]).sort(),
    ['attempts', 'error', 'github_number', 'pr_id', 'review_summary', 'stage', 'status', 'worktree_path']);
  assert.equal(out.results[0].status, 'failed');
});

test('the PR number comes from the implement stage, not from the review agent', async () => {
  const { agent } = runtime([implemented, { ...merged, github_number: null }]);
  const out = await script({ prs: [pr()], max_retries: 0 }, agent, parallel);

  assert.equal(out.results[0].status, 'success');
  assert.equal(out.results[0].github_number, 7);
});

test('a review success that names a different PR is blocked, not recorded as a merge', async () => {
  // The orchestrator marks a success merged and starts the PR's dependents, so a
  // review that says it merged some other PR must not pass as a merge of this one.
  const { agent } = runtime([implemented, { ...merged, github_number: 999 }]);
  const out = await script({ prs: [pr()], max_retries: 0 }, agent, parallel);

  assert.equal(out.results[0].status, 'blocked');
  assert.equal(out.results[0].github_number, 7);
  assert.match(out.results[0].error, /#999/);
});

test('overlapping files refuse the wave before any agent runs', async () => {
  const { calls, agent } = runtime([]);
  const out = await script(
    { prs: [pr(), pr({ id: 'pr2', files: ['b.py', 'a.py'] })], max_retries: 2 }, agent, parallel);

  assert.equal(calls.length, 0);
  assert.deepEqual(out, { error: 'file-overlap', pairs: [{ a: 'pr1', b: 'pr2', files: ['a.py'] }] });
});

test('a PR without a review prompt fails the wave before any agent runs', async () => {
  const { calls, agent } = runtime([implemented, merged]);
  await assert.rejects(
    script({ prs: [pr({ review_prompt: undefined })], max_retries: 2 }, agent, parallel),
    /review_prompt/);
  assert.equal(calls.length, 0);
});

test('a prompt that is not a non-blank string fails the wave before any agent runs', async () => {
  // An orchestrator that hands over prompt blocks unjoined, or an empty review
  // prompt, must not get as far as opening a PR nobody can review.
  for (const broken of [
    { prompt: ['Standard Prefix', 'spec'] }, { review_prompt: ['Review Prefix'] },
    { review_prompt: '   ' }, { prompt: { text: 'x' } },
  ]) {
    const { calls, agent } = runtime([implemented, merged]);
    await assert.rejects(
      script({ prs: [pr(broken)], max_retries: 0 }, agent, parallel),
      /pr1.*prompt/, JSON.stringify(broken));
    assert.equal(calls.length, 0, JSON.stringify(broken));
  }
});

test('args delivered as a JSON string behave the same', async () => {
  const { calls, agent } = runtime([implemented, merged]);
  const out = await script(JSON.stringify({ prs: [pr()], max_retries: 2 }), agent, parallel);

  assert.equal(calls.length, 2);
  assert.equal(out.results[0].status, 'success');
});

test('the result schema the script enforces is the one the template shows the agent', async () => {
  const { calls, agent } = runtime([implemented, merged]);
  await script({ prs: [pr()], max_retries: 0 }, agent, parallel);

  const block = template.match(/validated against RESULT_SCHEMA[^{]*(\{[\s\S]*?)\n\nHow you emit/);
  assert.ok(block, 'RESULT_SCHEMA block not found in the template');
  assert.deepEqual(calls[1].opts.schema, JSON.parse(block[1]));
});

test('only the commit greenlight passed can reach the merge', () => {
  // The Review Suffix is the one text both hosts run: Claude Code's review agent
  // and the single Codex V1 child.
  const suffix = template.match(/^## Review Suffix\n\n```\n([\s\S]*?)^```$/m)?.[1];
  assert.ok(suffix, 'Review Suffix block not found in the template');
  const [review, gate] = suffix.split(/^### [67]\. .*$/m);

  assert.match(review, /^ +REVIEWED_SHA=<headSha>$/m, 'the review step records what was reviewed');
  // CI and merge are pinned to that value. Reading HEAD again here is how a CI
  // fix nobody reviewed used to be merged.
  assert.doesNotMatch(gate, /SHA=\$\(/);
  assert.match(gate, /must equal\s+`REVIEWED_SHA`/);
  // gh files a cancelled check apart from a failed one; neither may pass the gate.
  assert.match(gate, /Every check for `REVIEWED_SHA` passed or was skipped/);
  assert.match(gate, /Any check failed or was cancelled/);
  // One merge command, pinned, and only after one query has cleared CI for that SHA
  // and ruled out a merge queue: there gh only schedules the PR and exits 0.
  assert.deepEqual(gate.match(/gh pr merge \{[^`\n]*/g), [
    'gh pr merge {PR_NUMBER} --squash --match-head-commit <REVIEWED_SHA>',
  ]);
  const preflight = gate.slice(0, gate.indexOf('gh pr merge {'));
  for (const part of ['{isMergeQueueEnabled}', '-f sha=<REVIEWED_SHA>',
    'object(oid:$sha){... on Commit{statusCheckRollup{state}}}', '`false SUCCESS` → stop']) {
    assert.ok(preflight.includes(part), part);
  }
  assert.match(gate, /`MERGED` with `headRefOid` equal to `REVIEWED_SHA` → `success`/);
  assert.match(gate, /After pushing the fix,\s+go back to Step 5/);
});
