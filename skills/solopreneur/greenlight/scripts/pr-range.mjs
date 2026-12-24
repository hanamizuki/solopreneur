#!/usr/bin/env node
/**
 * What a PR is compared against: the one commit that sizing and every reviewer
 * diff from.
 *
 * Requires Node.js >= 20, git, and an authenticated `gh`. Only `node:` built-ins.
 *
 * Usage:  pr-range.mjs <pr-number>       (from the PR's worktree, everything pushed)
 *   stdout: {"baseRef","baseSha","headSha"}
 *           `baseSha` is where HEAD left the branch the PR targets. It is an
 *           ancestor of HEAD, so `git diff <baseSha> HEAD`, `<baseSha>..HEAD`,
 *           `<baseSha>...HEAD` and `codex review --base <baseSha>` are all the
 *           same patch: there is no wrong way to write the range.
 *   Any failure: exit 1, stdout empty, `HALT: <why> (reason_class: <class>)` on
 *           stderr.
 *
 * GitHub is asked, never a local branch. Local `main` is usually behind and is not
 * where every PR goes; `origin/<branch>` does not exist on a repo whose remote has
 * another name, and is stale until somebody fetches. Each of those gives a wrong or
 * an empty range without an error. GitHub knows which branch the PR targets, where
 * that branch is now and where HEAD left it — and that last commit is part of
 * HEAD's own history, so there is nothing to fetch.
 *
 * This is what merging would bring in now. The PR page can list more: it keeps the
 * merge base of the last push, and with it commits the target has taken in since.
 * Measured on 494 open PRs: one page did, by 625 files that merging left alone.
 *
 * Nothing is cached: call it again every round. The target branch moves, and a PR
 * can be retargeted while the loop is running.
 */

import { spawnSync } from 'node:child_process';

/** The run cannot go on without a range. The class decides whether it is retried. */
function halt(why, reasonClass = 'invariant-violation') {
  process.stderr.write(`HALT: ${why} (reason_class: ${reasonClass})\n`);
  process.exit(1);
}

function run(command, ...args) {
  // A stalled connection has to end as a failure, not as a hang.
  const r = spawnSync(command, args, { encoding: 'utf8', timeout: 60_000 });
  return { status: r.status, out: (r.stdout ?? '').trim(), err: (r.stderr || r.error?.message || '').trim() };
}

function github(refusal, ...args) {
  // "There is no such thing" (REST, then GraphQL) is an answer, and asking again
  // does not change it. Anything else may pass, and one bad gateway must not end a
  // run that is rounds deep.
  const missing = ({ err }) => /HTTP 404|Could not resolve to a/.test(err);
  let answer = run('gh', 'api', ...args);
  if (answer.status !== 0 && !missing(answer)) answer = run('gh', 'api', ...args);
  if (answer.status !== 0) {
    halt(`${refusal}: ${answer.err}`, missing(answer) ? 'invariant-violation' : 'transient-dependency');
  }
  return JSON.parse(answer.out);
}

const [pr, ...extra] = process.argv.slice(2);
if (!/^[1-9]\d*$/.test(pr ?? '') || extra.length > 0) halt('usage: pr-range.mjs <pr-number>');

// `baseRef.target`, not the `baseRefOid` that `gh pr view` offers: that one stays
// at the commit the branch was on when the PR was last pushed. Measured on two
// open PRs into one branch: different `baseRefOid`s, both behind the branch.
const ask = () => github(
  `GitHub did not say what PR #${pr} targets`,
  'graphql', '-F', 'owner={owner}', '-F', 'repo={repo}', '-F', `pr=${pr}`, '-f',
  `query=query($owner:String!,$repo:String!,$pr:Int!){ repository(owner:$owner,name:$repo){
    pullRequest(number:$pr){ headRefOid baseRefName baseRef{ target{ oid } } } } }`,
).data.repository.pullRequest;

// Any other commit than the PR's has a readable range too, but about changes the
// reviewers on GitHub do not see. A push reaches the PR with a delay (measured: under
// a second), so HEAD gets a few seconds before it counts as the wrong one.
const headSha = run('git', 'rev-parse', 'HEAD').out;
let view = ask();
for (let tries = 5; view.headRefOid !== headSha && tries > 0; tries -= 1) {
  run('sleep', '2');
  view = ask();
}
const { headRefOid, baseRefName: baseRef, baseRef: target } = view;
if (headRefOid !== headSha) {
  halt(`HEAD is ${headSha.slice(0, 10)}, but PR #${pr} is at ${headRefOid.slice(0, 10)}; `
    + 'push or pull first, or run this in the PR\'s worktree');
}
if (!target) halt(`PR #${pr} targets ${baseRef}, which GitHub no longer has`);

// Page 2 has no file list (only page 1 does), so GitHub need not build the diff.
const { merge_base_commit: { sha: baseSha } } = github(
  `GitHub cannot compare HEAD with ${baseRef}`,
  `repos/{owner}/{repo}/compare/${target.target.oid}...${headSha}?per_page=1&page=2`,
);

// 1: there is a diff. 0: there is none. Anything else: git cannot read the range,
// as in a shallow clone that does not reach back to it. A moved submodule counts,
// whatever `ignore` says in .gitmodules: GitHub shows it to its reviewers. Local
// diffs go on hiding it, which is what that repository asked git for.
const { status, err } = run('git', 'diff-tree', '--quiet', '--ignore-submodules=none', baseSha, headSha);
if (status === 0) halt(`PR #${pr} changes nothing compared with ${baseRef}`);
if (status !== 1) halt(`cannot diff ${baseSha} against HEAD: ${err}`);

process.stdout.write(`${JSON.stringify({ baseRef, baseSha, headSha })}\n`);
