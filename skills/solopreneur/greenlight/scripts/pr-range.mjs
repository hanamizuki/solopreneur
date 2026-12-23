#!/usr/bin/env node
/**
 * What a PR is compared against: the one commit that sizing and every reviewer
 * diff from.
 *
 * Requires Node.js >= 20, git, and an authenticated `gh`. Only `node:` built-ins.
 *
 * Usage:  pr-range.mjs <pr-number>       (from inside the PR's worktree)
 *   stdout: {"baseRef","baseSha","headSha","files"}
 *           `baseSha` is where HEAD left the PR's target branch. It is an ancestor
 *           of HEAD, so `git diff <baseSha> HEAD`, `<baseSha>..HEAD`,
 *           `<baseSha>...HEAD` and `codex review --base <baseSha>` are all the
 *           same patch: there is no wrong way to write the range.
 *   Any failure: exit 1, stdout empty, `HALT: <why> (reason_class: <class>)` on
 *           stderr.
 *
 * Never a branch name. Local `main` is usually behind and is not where every PR
 * goes; `origin/<branch>` does not exist on a repo whose remote has another name,
 * and is stale until somebody fetches. Each of those gives a wrong or an empty
 * range without an error. So GitHub says which commit the target branch is at,
 * and only that exact commit will do, whichever remote it comes from.
 *
 * Nothing is cached: call it again every round. The target branch moves, and a PR
 * can be retargeted while the loop is running.
 */

import { spawnSync } from 'node:child_process';

// `baseRef.target`, not the `baseRefOid` that `gh pr view` offers: that one stays
// at the commit the branch was on when the PR was last pushed. Measured on two
// open PRs into one branch: different `baseRefOid`s, both behind the branch.
const QUERY = `query($owner:String!,$repo:String!,$pr:Int!){
  repository(owner:$owner,name:$repo){
    pullRequest(number:$pr){ baseRefName baseRef{ target{ oid } } }
  }
}`;

/** The run cannot go on without a range. The class decides whether it is retried. */
class Halt extends Error {
  constructor(message, reasonClass) {
    super(message);
    this.reasonClass = reasonClass;
  }
}

function run(command, ...args) {
  const r = spawnSync(command, args, {
    encoding: 'utf8',
    maxBuffer: Infinity,
    timeout: 300_000,   // a stalled connection has to end as a failure, not as a hang
    env: { ...process.env, GIT_TERMINAL_PROMPT: '0' },
  });
  return {
    ok: r.status === 0,
    out: (r.stdout ?? '').trim(),
    err: (r.stderr || r.error?.message || '').trim(),
  };
}
const git = (...args) => run('git', ...args);
const lines = (text) => text.split('\n').filter(Boolean);

function resolveRange(pr) {
  const asked = run('gh', 'api', 'graphql', '-F', 'owner={owner}', '-F', 'repo={repo}',
    '-F', `pr=${pr}`, '-f', `query=${QUERY}`);
  if (!asked.ok) {
    throw new Halt(`GitHub did not say what PR #${pr} targets: ${asked.err}`, 'transient-dependency');
  }
  const { baseRefName: baseRef, baseRef: branch } = JSON.parse(asked.out).data.repository.pullRequest;
  if (!branch) {
    throw new Halt(`PR #${pr} targets ${baseRef}, which GitHub no longer has`, 'invariant-violation');
  }
  const tip = branch.target.oid;

  // The commit itself is the test, not the fetch's exit code: a fork's stale copy
  // of the branch fetches fine, and a fetch that lost a ref lock to a parallel
  // session still brought the commit in.
  const have = () => git('cat-file', '-e', `${tip}^{commit}`).ok;
  const tried = [];
  for (const remote of have() ? [] : lines(git('remote').out)) {
    const { err } = git('fetch', '--quiet', '--no-tags', remote, `refs/heads/${baseRef}`);
    if (have()) break;
    tried.push(`${remote}: ${err || 'its copy of the branch does not contain that commit'}`);
  }
  if (!have()) {
    throw new Halt(
      `no git remote supplied ${baseRef} at ${tip.slice(0, 10)}, the commit PR #${pr} targets `
      + `(${tried.join('; ') || 'there are no remotes'})`,
      'transient-dependency',
    );
  }

  const baseSha = git('merge-base', tip, 'HEAD').out;
  if (!baseSha) {
    throw new Halt(
      `HEAD and ${baseRef} have no common commit (in a shallow clone: git fetch --unshallow)`,
      'invariant-violation',
    );
  }
  const diff = git('diff', '--name-only', baseSha, 'HEAD');
  if (!diff.ok) throw new Halt(`cannot diff ${baseSha} against HEAD: ${diff.err}`, 'invariant-violation');
  const files = lines(diff.out).length;
  if (files === 0) {
    throw new Halt(`HEAD changes nothing compared with ${baseRef}; is this the PR's worktree?`,
      'invariant-violation');
  }
  return { baseRef, baseSha, headSha: git('rev-parse', 'HEAD').out, files };
}

const [pr, ...extra] = process.argv.slice(2);
if (!/^[1-9]\d*$/.test(pr ?? '') || extra.length > 0) {
  process.stderr.write('usage: pr-range.mjs <pr-number>\n');
  process.exitCode = 1;
} else {
  try {
    process.stdout.write(`${JSON.stringify(resolveRange(pr))}\n`);
  } catch (err) {
    if (!(err instanceof Halt)) throw err;
    process.stderr.write(`HALT: ${err.message} (reason_class: ${err.reasonClass})\n`);
    process.exitCode = 1;
  }
}
