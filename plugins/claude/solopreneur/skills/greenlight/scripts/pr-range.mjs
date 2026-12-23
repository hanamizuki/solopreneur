#!/usr/bin/env node
/**
 * What a PR is compared against: the one commit that sizing and every reviewer
 * diff from.
 *
 * Requires Node.js >= 20, git, and an authenticated `gh`. Only `node:` built-ins.
 *
 * Usage:  pr-range.mjs <pr-number> [<last baseSha>]
 *           (from the PR's worktree, everything pushed)
 *   stdout: {"baseRef","baseSha","headSha"}, and "grew" when a last one was given
 *           `baseSha` is where HEAD left the branch the PR targets. It is an
 *           ancestor of HEAD, so `git diff <baseSha> HEAD`, `<baseSha>..HEAD`,
 *           `<baseSha>...HEAD` and `codex review --base <baseSha>` are all the
 *           same patch: there is no wrong way to write the range.
 *           `grew` is true when the PR now shows changes that the range from the
 *           last `baseSha` did not have.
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
  // A 404 is an answer, and asking again does not change it. Anything else may
  // pass, and one bad gateway must not end a run that is rounds deep.
  const missing = ({ err }) => err.includes('HTTP 404');
  let answer = run('gh', 'api', ...args);
  if (answer.status !== 0 && !missing(answer)) answer = run('gh', 'api', ...args);
  if (answer.status !== 0) {
    halt(`${refusal}: ${answer.err}`, missing(answer) ? 'invariant-violation' : 'transient-dependency');
  }
  return JSON.parse(answer.out);
}

const [pr, last, ...extra] = process.argv.slice(2);
if (!/^[1-9]\d*$/.test(pr ?? '') || !/^[0-9a-f]{7,40}$/.test(last ?? '0000000') || extra.length > 0) {
  halt('usage: pr-range.mjs <pr-number> [<last baseSha>]');
}

// The two branches as they are now, not the `baseRefOid` and `headRefOid` that
// `gh pr view` offers. Those are the PR's own record: it takes in a push with a
// delay, and keeps the target at the commit it was on back then. Measured on two
// open PRs into one branch: different `baseRefOid`s, both behind the branch.
const { baseRefName: baseRef, baseRef: target, headRefName, headRef: source } = github(
  `GitHub did not say what PR #${pr} targets`,
  'graphql', '-F', 'owner={owner}', '-F', 'repo={repo}', '-F', `pr=${pr}`, '-f',
  `query=query($owner:String!,$repo:String!,$pr:Int!){ repository(owner:$owner,name:$repo){
    pullRequest(number:$pr){
      baseRefName baseRef{ target{ oid } } headRefName headRef{ target{ oid } }
    } } }`,
).data.repository.pullRequest;
if (!target) halt(`PR #${pr} targets ${baseRef}, which GitHub no longer has`);
if (!source) halt(`PR #${pr} comes from ${headRefName}, which GitHub no longer has`);

// Any other commit has a readable range too, but about changes the reviewers on
// GitHub do not see.
const headSha = run('git', 'rev-parse', 'HEAD').out;
if (headSha !== source.target.oid) {
  halt(`HEAD is ${headSha.slice(0, 10)}, but PR #${pr} is at ${source.target.oid.slice(0, 10)}; `
    + 'push or pull first, or run this in the PR\'s worktree');
}

// Page 2 has no file list (only page 1 does), so GitHub need not build the diff.
const { merge_base_commit: { sha: baseSha } } = github(
  `GitHub cannot compare HEAD with ${baseRef}`,
  `repos/{owner}/{repo}/compare/${target.target.oid}...${headSha}?per_page=1&page=2`,
);

// 1: there is a diff. 0: there is none. Anything else: git cannot read the range,
// as in a shallow clone that does not reach back to it.
const { status, err } = run('git', 'diff-tree', '--quiet', baseSha, headSha);
if (status === 0) halt(`PR #${pr} changes nothing compared with ${baseRef}`);
if (status !== 1) halt(`cannot diff ${baseSha} against HEAD: ${err}`);

// A start that moved forward only takes changes out of the diff: the branch took in
// newer commits of its target. From any other start — the PR was retargeted, or
// its target was reset — the diff has changes in it that nobody has looked at.
const grew = last && run('git', 'merge-base', '--is-ancestor', last, baseSha).status !== 0;

process.stdout.write(`${JSON.stringify({ baseRef, baseSha, headSha, grew })}\n`);
