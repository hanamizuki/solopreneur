/**
 * Tests for scripts/pr-range.mjs.
 *
 * Requires Node.js >= 20 (stable `node:test`), git and bash.
 * Run with:  cd skills/solopreneur/greenlight && node --test tests/*.test.mjs
 *
 * Real git repositories and a fake `gh`. `hub` plays GitHub: other people's
 * pushes are commits made there, and the fake answers from its live state, so
 * "the target branch moved on" is a commit and never a hand-written SHA. `work`
 * is the clone the PR was written in.
 */

import { test, after } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const skillDir = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const SCRIPT = path.join(skillDir, 'scripts', 'pr-range.mjs');

const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'gl-range-')));
after(() => fs.rmSync(root, { recursive: true, force: true }));
const tmp = () => fs.mkdtempSync(path.join(root, 'd-'));

// Allowlist, as in reviewer-state.test.mjs: a developer's git config or an
// inherited GIT_DIR would silently change what these assertions mean.
const ENV = {
  PATH: process.env.PATH,
  HOME: root,
  GIT_CONFIG_NOSYSTEM: '1',
  GIT_AUTHOR_NAME: 't', GIT_AUTHOR_EMAIL: 't@example.com',
  GIT_COMMITTER_NAME: 't', GIT_COMMITTER_EMAIL: 't@example.com',
};

function git(cwd, ...args) {
  const r = spawnSync('git', args, { cwd, env: ENV, encoding: 'utf8' });
  assert.equal(r.status, 0, `git ${args.join(' ')}: ${r.stderr}`);
  return r.stdout.trim();
}

function commit(repo, file) {
  fs.mkdirSync(path.dirname(path.join(repo, file)), { recursive: true });
  fs.writeFileSync(path.join(repo, file), `${file}\n`);
  git(repo, 'add', '--', file);
  git(repo, 'commit', '-qm', file);
}

/**
 * GitHub with `main` and a `v2/next` two files ahead of it, and a clone that has
 * not fetched since `main` was all there was. Built once and copied: a test then
 * spawns git only for what makes it different.
 */
let template;
function world({ remote = 'origin' } = {}) {
  if (!template) {
    template = tmp();
    const hub = path.join(template, 'hub');
    git(template, 'init', '-q', '-b', 'main', hub);
    commit(hub, 'main.txt');
    fs.cpSync(hub, path.join(template, 'work'), { recursive: true });
    git(hub, 'switch', '-qc', 'v2/next');
    commit(hub, 'next.txt');
    commit(hub, 'migrations/next.sql');   // a path that sizes L, so a wrong base shows
    git(hub, 'switch', '-q', 'main');
  }
  const dir = tmp();
  fs.cpSync(template, dir, { recursive: true });
  const hub = path.join(dir, 'hub');
  const work = path.join(dir, 'work');
  git(work, 'remote', 'add', remote, hub);
  return { hub, work, remote };
}

/** The PR: branch `feature`, cut from the remote's `from`, one file, pushed. */
function feature({ work, remote }, from) {
  git(work, 'fetch', '-q', remote);
  git(work, 'switch', '-qc', 'feature', '--no-track', `${remote}/${from}`);
  commit(work, 'mine.txt');
  git(work, 'push', '-q', remote, 'feature');
}

/**
 * Run the script in `work` with a `gh` that knows one PR: number 7, `feature`
 * into `base`. A branch `hub` does not have answers null, and a pair it cannot
 * compare answers 404, both as GitHub does. `outage` is how many calls get a bad
 * gateway first.
 */
function range({ hub, work }, base, { args = ['7'], outage = 0 } = {}) {
  const ref = (branch) => {
    const oid = spawnSync('git', ['rev-parse', '-q', '--verify', `refs/heads/${branch}`],
      { cwd: hub, env: ENV, encoding: 'utf8' }).stdout.trim();
    return oid ? { target: { oid } } : null;
  };
  const pullRequest = {
    baseRefName: base, baseRef: ref(base), headRefName: 'feature', headRef: ref('feature'),
  };
  const bin = tmp();
  fs.writeFileSync(path.join(bin, 'gh'), `#!/bin/sh
args="$*"
echo x >> '${bin}/calls'
[ "$(wc -l < '${bin}/calls')" -le ${outage} ] && { echo 'gh: Bad Gateway (HTTP 502)' >&2; exit 1; }
case "$args" in
  *graphql*pr=7*) echo '${JSON.stringify({ data: { repository: { pullRequest } } })}';;
  *compare/*)
    pair="\${args#*compare/}"; pair="\${pair%%\\?*}"
    sha=$(git -C '${hub}' merge-base "\${pair%...*}" "\${pair#*...}" 2>/dev/null) \\
      || { echo 'gh: Not Found (HTTP 404)' >&2; exit 1; }
    echo "{\\"merge_base_commit\\":{\\"sha\\":\\"$sha\\"}}";;
  *) echo "unexpected call: $args" >&2; exit 1;;
esac
`, { mode: 0o755 });
  const r = spawnSync(process.execPath, [SCRIPT, ...args], {
    cwd: work, encoding: 'utf8', env: { ...ENV, PATH: `${bin}${path.delimiter}${ENV.PATH}` },
  });
  return { code: r.status, stdout: r.stdout, stderr: r.stderr };
}

function resolved(result) {
  assert.equal(result.code, 0, result.stderr);
  return JSON.parse(result.stdout);
}

/** Nothing on stdout, so a caller that ignores the exit code has no range to use. */
function assertHalts({ code, stdout, stderr }, pattern, reasonClass = 'invariant-violation') {
  assert.equal(code, 1);
  assert.equal(stdout, '', 'a run that halts must not hand out a range');
  assert.match(stderr, /^HALT: /);
  assert.match(stderr, pattern);
  assert.match(stderr, new RegExp(`\\(reason_class: ${reasonClass}\\)`));
}

const changed = (work, ...spec) => git(work, 'diff', '--name-only', ...spec).split('\n').sort();

test('a PR into a branch other than main is compared with that branch', () => {
  const w = world();
  feature(w, 'v2/next');
  assert.deepEqual(changed(w.work, 'main...HEAD'), ['migrations/next.sql', 'mine.txt', 'next.txt'],
    'the fixture must show the old mistake');
  const out = resolved(range(w, 'v2/next'));
  assert.equal(out.baseRef, 'v2/next');
  assert.equal(out.headSha, git(w.work, 'rev-parse', 'HEAD'));
  assert.deepEqual(changed(w.work, out.baseSha, 'HEAD'), ['mine.txt']);
});

test('a local main that is behind does not widen the range', () => {
  const w = world();
  commit(w.hub, 'others-1.txt');
  feature(w, 'main');
  commit(w.hub, 'others-2.txt');   // the target moves on; this clone has not seen it
  assert.deepEqual(changed(w.work, 'main...HEAD'), ['mine.txt', 'others-1.txt'],
    'the fixture must show the old mistake');
  const out = resolved(range(w, 'main'));
  assert.deepEqual(changed(w.work, out.baseSha, 'HEAD'), ['mine.txt']);
});

test('the remote does not have to be called origin', () => {
  const w = world({ remote: 'github' });
  feature(w, 'v2/next');
  const out = resolved(range(w, 'v2/next'));
  assert.deepEqual(changed(w.work, out.baseSha, 'HEAD'), ['mine.txt']);
});

test('a base that changes mid-loop is picked up, and says whether the diff grew', () => {
  const w = world();
  feature(w, 'v2/next');
  const first = resolved(range(w, 'v2/next'));
  assert.ok(!('grew' in first), 'nothing to compare with yet');
  const again = (base, { baseSha }) => resolved(range(w, base, { args: ['7', baseSha] }));
  assert.equal(again('v2/next', first).grew, false);

  // Retargeted to an earlier branch, whose missing commits are now part of the PR.
  const earlier = again('main', first);
  assert.equal(earlier.baseRef, 'main');
  assert.equal(earlier.grew, true);
  // And back: the new range is inside the one that was reviewed.
  const later = again('v2/next', earlier);
  assert.equal(later.baseSha, first.baseSha);
  assert.equal(later.grew, false);

  // Same branch name, but it was reset.
  git(w.hub, 'branch', '-qf', 'v2/next', 'main');
  assert.equal(again('v2/next', first).grew, true);
});

test('taking in newer commits of the target does not make the diff grow', () => {
  const w = world();
  feature(w, 'main');
  const first = resolved(range(w, 'main'));
  commit(w.hub, 'others.txt');
  git(w.work, 'pull', '-q', '--no-rebase', '--no-edit', 'origin', 'main');
  git(w.work, 'push', '-q', 'origin', 'feature');
  const merged = resolved(range(w, 'main', { args: ['7', first.baseSha] }));
  assert.notEqual(merged.baseSha, first.baseSha);
  assert.equal(merged.grew, false);
  assert.deepEqual(changed(w.work, merged.baseSha, 'HEAD'), ['mine.txt']);
});

test('a target or source branch that was deleted halts', () => {
  const w = world();
  feature(w, 'main');
  assertHalts(range(w, 'gone'), /targets gone, which GitHub no longer has/);
  git(w.hub, 'branch', '-qD', 'feature');
  assertHalts(range(w, 'main'), /comes from feature, which GitHub no longer has/);
});

test('a HEAD that is not the PR\'s halts, though it has a readable range of its own', () => {
  const w = world();
  feature(w, 'main');

  // Ahead of the PR, and pushed — but to another branch. GitHub can compare it.
  commit(w.work, 'pushed-elsewhere.txt');
  git(w.work, 'push', '-q', 'origin', 'HEAD:refs/heads/another');
  assertHalts(range(w, 'main'), /PR #7 is at/);

  // Behind the PR: somebody else pushed to it.
  git(w.work, 'switch', '-qc', 'behind', 'HEAD~1');
  git(w.hub, 'switch', '-q', 'feature');
  commit(w.hub, 'pushed-by-others.txt');
  assertHalts(range(w, 'main'), /push or pull first/);
});

test('a branch that shares no history with its target halts', () => {
  const w = world();
  git(w.work, 'switch', '-q', '--orphan', 'feature');
  commit(w.work, 'mine.txt');
  git(w.work, 'push', '-q', 'origin', 'feature');
  assertHalts(range(w, 'main'), /cannot compare HEAD with main/);
});

test('a range this clone cannot read halts', () => {
  // A shallow clone: GitHub names the right commit, and it is not here.
  const w = world();
  feature(w, 'v2/next');
  const shallow = tmp();
  git(shallow, 'clone', '-q', '--depth=1', '--branch', 'feature', `file://${w.hub}`, 'work');
  assertHalts(range({ ...w, work: path.join(shallow, 'work') }, 'v2/next'), /cannot diff/);
});

test('an empty range halts instead of sending reviewers nothing', () => {
  const w = world();
  git(w.work, 'switch', '-qc', 'feature');
  git(w.work, 'push', '-q', 'origin', 'feature');
  assertHalts(range(w, 'main'), /changes nothing/);
});

test('one failed call is asked again; a GitHub that stays down halts as retryable', () => {
  const w = world();
  feature(w, 'main');
  assert.equal(resolved(range(w, 'main', { outage: 1 })).baseRef, 'main');
  assertHalts(range(w, 'main', { outage: 9 }), /PR #7.*HTTP 502/, 'transient-dependency');
});

test('anything but a PR number and a commit halts', () => {
  const w = world();
  for (const args of [[], ['main'], ['0'], ['7', 'main'], ['7', '1234567', '8']]) {
    assertHalts(range(w, 'main', { args }), /usage/);
  }
});

test('the size is counted on that range, and a broken one stops the run', () => {
  // The symptom that was reported: a small PR sized L because the count ran
  // against the wrong branch. This runs the cascade as SKILL.md ships it.
  const md = fs.readFileSync(path.join(skillDir, 'SKILL.md'), 'utf8');
  const cascade = md.match(/```bash\n(# Compute COMPUTED_SIZE[\s\S]*?)\n```/)?.[1];
  assert.ok(cascade, 'the sizing cascade is no longer where this test looks for it');
  const w = world();
  feature(w, 'v2/next');
  const size = (diffRange) => spawnSync('bash', ['-c', cascade],
    { cwd: w.work, encoding: 'utf8', env: { ...ENV, DIFF_RANGE: diffRange } });

  assert.match(size('main...HEAD').stdout, /COMPUTED_SIZE=L/, 'the fixture must show the old mistake');
  const { baseSha } = resolved(range(w, 'v2/next'));
  assert.match(size(`${baseSha}..HEAD`).stdout, /COMPUTED_SIZE=M/);

  // The placeholder never filled in, and a shell variable that did not survive.
  for (const broken of ['<BASE_SHA>..HEAD', '..HEAD']) {
    const { status, stdout } = size(broken);
    assert.equal(status, 1, `${broken} would have sized as M`);
    assert.match(stdout, /HALT: /);
  }
  // Post-commit mode uses the same block, and a commit plus its revert is a range
  // with nothing in the end result but two patches to review.
  assert.match(size('HEAD..HEAD').stdout, /COMPUTED_SIZE=M/);
});
