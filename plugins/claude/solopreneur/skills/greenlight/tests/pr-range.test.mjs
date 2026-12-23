/**
 * Tests for scripts/pr-range.mjs.
 *
 * Requires Node.js >= 20 (stable `node:test`), git and bash.
 * Run with:  cd skills/solopreneur/greenlight && node --test tests/*.test.mjs
 *
 * Real git repositories and a fake `gh`. `hub` plays GitHub: other people's
 * pushes are commits made there, and the fake answers from its live state, so
 * "GitHub's branch moved on" is a commit and never a hand-written SHA. `work` is
 * the clone the PR was written in.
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
  GIT_CONFIG_GLOBAL: '/dev/null',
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
  return { dir, hub, work, remote };
}

/** A feature branch cut from the remote's `from`, carrying one file of its own. */
function feature({ work, remote }, from) {
  git(work, 'fetch', '-q', remote);
  git(work, 'switch', '-qc', 'feature', '--no-track', `${remote}/${from}`);
  commit(work, 'mine.txt');
}

/**
 * Run the script in `work` with a `gh` that knows PR 7, targeting `base`.
 * The branch's commit is read from `hub` at call time; a branch `hub` does not
 * have answers `baseRef: null`, which is what GitHub returns for a deleted one.
 */
function range({ hub, work }, base, { args = ['7'], oid, ghFails } = {}) {
  const live = spawnSync('git', ['rev-parse', '-q', '--verify', `refs/heads/${base}`],
    { cwd: hub, env: ENV, encoding: 'utf8' }).stdout.trim();
  const target = oid ?? live;
  const answer = JSON.stringify({ data: { repository: { pullRequest: {
    baseRefName: base, baseRef: target ? { target: { oid: target } } : null,
  } } } });
  const bin = tmp();
  fs.writeFileSync(path.join(bin, 'gh'), ghFails
    ? `#!/bin/sh\necho '${ghFails}' >&2\nexit 1\n`
    : `#!/bin/sh\ncase "$*" in *pr=7*) echo '${answer}';; *) echo "asked for another PR: $*" >&2; exit 1;; esac\n`,
  { mode: 0o755 });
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
function assertHalts({ code, stdout, stderr }, pattern, reasonClass) {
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
  const out = resolved(range(w, 'v2/next'));
  assert.equal(out.baseRef, 'v2/next');
  assert.equal(out.headSha, git(w.work, 'rev-parse', 'HEAD'));
  assert.equal(out.files, 1);
  assert.deepEqual(changed(w.work, 'main...HEAD'),
    ['migrations/next.sql', 'mine.txt', 'next.txt'], 'the fixture must show the old mistake');
  // However a caller writes the range, it is the same patch.
  for (const spec of [[out.baseSha, 'HEAD'], [`${out.baseSha}..HEAD`], [`${out.baseSha}...HEAD`], [out.baseSha]]) {
    assert.deepEqual(changed(w.work, ...spec), ['mine.txt'], spec.join(' '));
  }
});

test('a local main that is behind does not widen the range', () => {
  const w = world();
  commit(w.hub, 'others-1.txt');
  feature(w, 'main');
  commit(w.hub, 'others-2.txt');   // GitHub moves on; this clone has not seen it
  assert.deepEqual(changed(w.work, 'main...HEAD'), ['mine.txt', 'others-1.txt'],
    'the fixture must show the old mistake');
  const out = resolved(range(w, 'main'));
  assert.deepEqual(changed(w.work, out.baseSha, 'HEAD'), ['mine.txt']);
});

test('the remote does not have to be called origin', () => {
  const w = world({ remote: 'github' });
  feature(w, 'main');
  commit(w.hub, 'others.txt');   // has to be fetched, from a remote found by looking
  const out = resolved(range(w, 'main'));
  assert.deepEqual(changed(w.work, out.baseSha, 'HEAD'), ['mine.txt']);
});

test('a fork whose own copy of the branch is stale is passed over', () => {
  // `origin` is the contributor's fork and answers first. Its `main` is real and
  // readable, just not the commit GitHub says the PR targets — which is exactly
  // how a wrong range would get in quietly.
  const w = world();
  const fork = path.join(w.dir, 'fork');
  fs.cpSync(w.hub, fork, { recursive: true });
  git(w.work, 'remote', 'set-url', 'origin', fork);
  git(w.work, 'remote', 'add', 'upstream', w.hub);
  commit(w.hub, 'others-1.txt');
  feature({ ...w, remote: 'upstream' }, 'main');
  commit(w.hub, 'others-2.txt');
  const out = resolved(range(w, 'main'));
  assert.deepEqual(changed(w.work, out.baseSha, 'HEAD'), ['mine.txt']);
});

test('a PR retargeted while the loop runs gets the new range on the next call', () => {
  const w = world();
  feature(w, 'v2/next');
  const before = resolved(range(w, 'main'));
  const after_ = resolved(range(w, 'v2/next'));
  assert.equal(before.files, 3);
  assert.equal(after_.baseRef, 'v2/next');
  assert.equal(after_.files, 1);
  assert.notEqual(after_.baseSha, before.baseSha, 'the loop tells the two apart by this field');
});

test('a target branch that was deleted halts', () => {
  const w = world();
  feature(w, 'main');
  assertHalts(range(w, 'gone'), /targets gone, which GitHub no longer has/, 'invariant-violation');
});

test('a target commit no remote can supply halts and names what was tried', () => {
  const w = world();
  feature(w, 'main');
  assertHalts(range(w, 'main', { oid: '1'.repeat(40) }), /main at 1111111111.*origin/s, 'transient-dependency');

  // Unreachable remote: a tracking ref for the branch still exists locally, and
  // falling back to it would be the silent wrong range.
  commit(w.hub, 'others.txt');
  git(w.work, 'remote', 'set-url', 'origin', path.join(w.dir, 'nowhere'));
  assertHalts(range(w, 'main'), /nowhere/, 'transient-dependency');
});

test('a branch that shares no history with its target halts', () => {
  const w = world();
  git(w.work, 'switch', '-q', '--orphan', 'feature');
  commit(w.work, 'mine.txt');
  assertHalts(range(w, 'main'), /no common commit/, 'invariant-violation');
});

test('an empty range halts instead of sending reviewers nothing', () => {
  const w = world();
  git(w.work, 'switch', '-qc', 'feature');
  assertHalts(range(w, 'main'), /changes nothing/, 'invariant-violation');
});

test('a PR GitHub will not tell us about halts with the reason', () => {
  const w = world();
  feature(w, 'main');
  assertHalts(range(w, 'main', { ghFails: 'HTTP 502' }), /PR #7.*HTTP 502/s, 'transient-dependency');
});

test('anything but one PR number is a usage error', () => {
  const w = world();
  for (const args of [[], ['main'], ['0'], ['7', '8']]) {
    const { code, stdout, stderr } = range(w, 'main', { args });
    assert.equal(code, 1, args.join(' '));
    assert.equal(stdout, '');
    assert.match(stderr, /usage/i);
  }
});

test('the size is counted on that range, and an unreadable one stops the run', () => {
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

  const unreadable = size('<BASE_SHA>..HEAD');   // the placeholder, never filled in
  assert.equal(unreadable.status, 1, 'an empty file list would have sized as M');
  assert.match(unreadable.stdout, /HALT: /);
});
