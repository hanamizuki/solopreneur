/**
 * Keeps SKILL.md's human-readable registry table in sync with the executable
 * registry. The trigger string is the one field worth checking mechanically —
 * it is the only per-tool knowledge, and a stale one sends the wrong comment.
 * Runs in the same suite as everything else, so CI enforces it on every PR.
 */

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { RECIPES } from '../scripts/reviewer-registry.mjs';

const skillDir = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const md = fs.readFileSync(path.join(skillDir, 'SKILL.md'), 'utf8');

// Everything an agent can be told to execute: the skill body plus the reference
// files it sends a run to (the mode-specific flows live there, not in SKILL.md).
const instructionFiles = [
  ['SKILL.md', md],
  ...fs.readdirSync(path.join(skillDir, 'references'))
    .filter((name) => name.endsWith('.md'))
    .sort()
    .map((name) => [`references/${name}`,
      fs.readFileSync(path.join(skillDir, 'references', name), 'utf8')]),
];

/**
 * Markdown table rows whose first cell is exactly one backticked token, keyed by
 * that token. Row-level rather than whole-file matching is the point: two global
 * `includes` checks pass as long as the id and the trigger both appear SOMEWHERE,
 * and every trigger string also appears outside the registry table (the dispatch
 * table quotes `@codex review`, post-commit quotes `agy --print`). Swapping two
 * triggers inside the table would leave both substrings present and ship exactly
 * the drift this test exists to catch.
 */
function tableRowsByFirstCell(markdown) {
  const rows = new Map();
  for (const line of markdown.split('\n')) {
    if (!line.startsWith('|')) continue;
    const cells = line.split('|').slice(1, -1).map((c) => c.trim());
    const key = cells[0]?.match(/^`([^`]+)`$/)?.[1];
    if (key === undefined) continue;
    rows.set(key, [...(rows.get(key) ?? []), cells]);
  }
  return rows;
}

test('every registry row appears in SKILL.md with its trigger in that same row', () => {
  const rows = tableRowsByFirstCell(md);
  for (const [id, r] of Object.entries(RECIPES)) {
    const matches = rows.get(id) ?? [];
    // Exactly one, so a second table keyed by the same token fails loudly here
    // instead of letting this test silently pick whichever row it saw last.
    assert.equal(matches.length, 1, `expected exactly 1 registry row for ${id}, found ${matches.length}`);
    assert.ok(
      matches[0].some((cell) => cell.includes(r.trigger)),
      `row for ${id} does not carry its trigger ${JSON.stringify(r.trigger)}: ${matches[0].join(' | ')}`,
    );
    // Exact cell, not `includes`: `openai` would otherwise match inside a
    // trigger or a login and let a wrong family cell ship. The family drives
    // gate independence, so a table that disagrees with the executable registry
    // teaches the reader the opposite of what the loop enforces.
    assert.ok(
      matches[0].includes(r.family),
      `row for ${id} has no cell equal to its family ${JSON.stringify(r.family)}: ${matches[0].join(' | ')}`,
    );
  }
});

test('the hardcoded login allowlist stays deleted', () => {
  assert.ok(!md.includes('REVIEWER_BOT_LOGINS'), 'hardcoded login list crept back in');
});

test('no loop depends on the shell splitting an unquoted expansion', () => {
  // zsh does not word-split unquoted parameter expansions and bash does, so
  // `for n in $nums` iterates once under the shell both harnesses actually use
  // on macOS and N times under the one CI uses. Measured 2026-08-11: reviewer
  // activity detection had been silently returning an empty bot list because of
  // exactly this line. The failure is invisible by construction — the loop body
  // just runs against garbage — so guard the shape, not the symptom.
  const offenders = instructionFiles.flatMap(([name, text]) => text.split('\n')
    .map((line, i) => [`${name}:${i + 1}`, line])
    .filter(([, line]) => /^\s*for\s+\w+\s+in\s+\$[\w{]/.test(line)));
  assert.deepEqual(offenders, [],
    'use `while IFS= read -r x; do … done <<< "$list"` instead of `for x in $list`');
});

test('no instruction compares a PR with a hard-coded main', () => {
  // A PR is compared with the branch it targets, as GitHub has it now — which is
  // what scripts/pr-range.mjs works out. Local `main` is neither: measured
  // 2026-12-24, it was far enough behind to size a one-file PR on 7,575 files, and
  // most PRs in that repository do not target `main` at all.
  const offenders = instructionFiles.flatMap(([name, text]) => text.split('\n')
    .map((line, i) => [`${name}:${i + 1}`, line])
    .filter(([, line]) => /\bmain\.{2,3}HEAD\b|--base main\b|merge-base (?:HEAD )?main\b/.test(line))
    .map(([at]) => at));
  assert.deepEqual(offenders, [], 'use the baseSha that scripts/pr-range.mjs prints');
});

test('mode detection hands over its own PR, with no file another run could overwrite', () => {
  // Autopilot reviews several PRs at once, one worktree each. A fixed path in the
  // shared temp directory hands one run the PR number of whichever wrote last.
  const block = md.match(/^```bash\n(CURRENT_BRANCH=\$\(git branch --show-current\)[\s\S]*?)^```/m)?.[1];
  assert.ok(block, 'mode detection block not found');
  const detect = (view) => spawnSync('bash', ['-c', `
    git() { [ "$1" = branch ] && echo feature/x; return 0; }
    gh() {
      [ -n "$VIEW" ] || return 1
      while [ $# -gt 0 ]; do [ "$1" = --jq ] && { jq -r "$2" <<<"$VIEW"; return; }; shift; done
      echo "$VIEW"
    }
    ${block}`], { env: { PATH: process.env.PATH, RAW_ARGS: '', VIEW: view }, encoding: 'utf8' }).stdout;
  assert.match(detect('{"number":41,"state":"OPEN"}'), /PR=yes\/OPEN PR_NUMBER=41\b/);
  assert.match(detect('{"number":7,"state":"MERGED"}'), /PR=yes\/MERGED PR_NUMBER=7\b/);
  assert.match(detect(''), /PR=no\/none PR_NUMBER=none\b/);

  assert.doesNotMatch(block.replaceAll('2>/dev/null', ''), />/, 'the block writes no file, wherever it is');
  const fixed = instructionFiles.filter(([, text]) => text.includes('/tmp/')).map(([name]) => name);
  assert.deepEqual(fixed, [], 'a fixed /tmp path is shared by every concurrent run');
});

test('the loop ends only on the commit its gate judged, and says which one', () => {
  // Autopilot merges the headSha this report names, so losing either half lets a
  // commit nobody reviewed through.
  const exits = md.slice(md.indexOf('### Exit Conditions'));
  assert.match(exits, /prints the same `headSha` as this round's Step 1 check/);
  assert.match(exits.slice(exits.indexOf('### On exit')), /on exits 1 and 2 the full `headSha`/);
});

test('the grok probe runs for every name a caller can give it', () => {
  // `resolve` turns an alias into its recipe, but admits a local CLI only when the
  // probe before it ran. A name the probe misses gets another reviewer instead.
  const line = md.match(/^case .*\$SELECTED_RECIPES.*\)$/m)?.[0];
  const probed = (name) => spawnSync('bash', ['-c', `${line} echo probed;; esac`],
    { env: { PATH: process.env.PATH, SELECTED_RECIPES: name }, encoding: 'utf8' }).stdout.trim() === 'probed';
  for (const name of ['grok-cli', 'Grok', ...RECIPES['grok-cli'].aliases.filter((a) => !a.includes(' '))]) {
    assert.ok(probed(name), name);
  }
  assert.ok(!probed('codex-cli'));
});

test('an accepted gate is remembered by its recipe id, however it was typed', () => {
  // The next run looks fallback_order up by id: an entry saved as typed would be
  // skipped without a word.
  const block = md.match(/^```bash\n(CURRENT=\$\(read_solopreneur_config greenlight\)[\s\S]*?)^```/m)?.[1];
  const { stdout } = spawnSync('bash', ['-c', `
    read_solopreneur_config() { echo '{"fallback_order":["codex-bot","coderabbit"]}'; }
    write_solopreneur_repo_config() { printf '%s' "$2"; }
    GATE_RECIPE=CodeRabbit; RESOLVED='{"gate":{"recipe":"coderabbit"}}'
    ${block}`], { env: { PATH: process.env.PATH }, encoding: 'utf8' });
  assert.deepEqual(JSON.parse(stdout).fallback_order, ['coderabbit', 'codex-bot']);
});

test('every references/ file an instruction file points at exists, and none is orphaned', () => {
  const onDisk = instructionFiles.map(([name]) => name).filter((name) => name !== 'SKILL.md');
  // Not preceded by a path segment: `../autopilot/references/x.md` is another skill's file.
  // The WHOLE path token is captured, so `references/x.md.bak` is checked as
  // written instead of passing on its valid-looking prefix. A sentence's own
  // full stop is not part of the path.
  const mentions = (text) => [...new Set(
    (text.match(/(?<![\w./-])references\/[\w./-]+/g) ?? []).map((ref) => ref.replace(/\.+$/, '')))];
  assert.deepEqual(
    mentions('see `references/x.md.bak`, references/y.md. and ../other/references/z.md'),
    ['references/x.md.bak', 'references/y.md']);
  // Every instruction file is checked, not only the body: a relocated flow
  // names references of its own (post-commit mode points at the verifier's).
  const missing = instructionFiles.flatMap(([name, text]) =>
    mentions(text).filter((ref) => !fs.existsSync(path.join(skillDir, ref)))
      .map((ref) => `${name} -> ${ref}`));
  assert.deepEqual(missing, [], 'an instruction file points at a reference file that does not exist');
  assert.deepEqual(onDisk.filter((name) => !mentions(md).includes(name)), [],
    'a reference file is never mentioned in SKILL.md, so no run would ever read it');
});

test('links between the skill body and its references resolve', () => {
  // GitHub's heading slug: lowercase, drop punctuation except hyphens, spaces to hyphens.
  const slug = (heading) => heading.trim().toLowerCase().replace(/`/g, '')
    .replace(/[^\p{L}\p{N}_\- ]/gu, '').replace(/ /g, '-');
  const anchors = new Map(instructionFiles.map(([name, text]) => {
    const found = new Set();
    let fenced = false;
    for (const line of text.split('\n')) {
      if (line.trimStart().startsWith('```')) { fenced = !fenced; continue; }
      const heading = fenced ? null : line.match(/^#{1,6}\s+(.*)$/);
      if (heading) found.add(slug(heading[1]));
    }
    return [name, found];
  }));
  const broken = [];
  for (const [name, text] of instructionFiles) {
    // The fragment is optional: a file-only link has to point at a real file too.
    for (const [, target, anchor] of text.matchAll(/\]\(([^)#\s]*)(?:#([^)\s]+))?\)/g)) {
      if (/^[a-z][a-z0-9+.-]*:/i.test(target)) continue;   // http:, https:, mailto: …
      if (target === '' && anchor === undefined) continue;  // "]()" links to nothing
      const file = target === '' ? name
        : path.posix.normalize(path.posix.join(path.posix.dirname(name), target));
      if (file.startsWith('../')) continue;   // leaves this skill — not ours to check
      const label = `${name} -> ${target}${anchor === undefined ? '' : `#${anchor}`}`;
      if (!anchors.has(file)) {
        // Inside the skill but not an instruction file (a script, say): no
        // headings to check, but the file itself has to exist.
        if (!fs.existsSync(path.join(skillDir, file))) broken.push(`${label} (no such file)`);
        continue;
      }
      if (anchor !== undefined && !anchors.get(file).has(anchor)) broken.push(label);
    }
  }
  assert.deepEqual(broken, []);
});

test('the part a compaction keeps carries the loop and the way back to the rest', () => {
  // After a compaction Claude Code re-attaches only the start of an invoked skill:
  // 5,000 tokens per its documentation, measured as 20,000 characters. The rest of
  // this body — every step of the external review loop — is gone from the context.
  // Half of that allowance leaves room for text denser than four characters a token.
  const body = md.replace(/^---\n[\s\S]*?\n---\n/, '');
  const kept = body.slice(0, 10_000);
  for (const needed of [
    '[... skill content truncated',              // the marker the re-read rule is keyed to
    '(#main-loop)',                              // where the re-read starts
    'LOOP (max SIZE_MAX_ROUNDS rounds',          // first line of the loop …
    'clean    → closing sweep, end the loop',    // … and its last
  ]) assert.ok(kept.includes(needed), `not in the first 10,000 characters: ${JSON.stringify(needed)}`);
  assert.equal(md.split('LOOP (max SIZE_MAX_ROUNDS rounds').length, 2, 'the loop skeleton has a second copy, which will drift');
});
