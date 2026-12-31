---
name: sign-offs
description: Publish a temporary review page when a decision needs the reader to look at screenshots, compare designs, or rule on several items one by one. Each item gets approve / revise / reject (or custom) buttons and a note, wording can be edited right on the page (a whole text with a live diff, or short texts in a table), and the page builds one structured reply the reader pastes back. Pages expire after 7 days by default. Publishes to a local folder until configured, to a folder an existing web server serves, or to the bundled server behind Tailscale Serve or any reverse proxy. Use for e2e test results, screenshot comparisons, copy or design sign-off, and batches of trade-offs. A choice that fits in plain text needs no page, and documents meant to last belong in preview.
---

# sign-offs

One page per decision batch. You write only the content; the publisher wraps it
in the shared review UI, publishes it wherever the user's setup allows, reads
every file back, and only then prints the link. The reader opens it (phone or
desktop), taps one choice per item, adds notes, and copies a single reply back
to you.

| Situation | Use |
|---|---|
| The reader must see screenshots, compare screens, or rule item by item | **this skill** |
| The reader reviews wording: an article, interface strings, translations, a clause, a caption | **this skill**, with the text editable (see Review editable copy) |
| The reader only needs to approve, choose between fixed alternatives, or leave feedback | Standard item choices and a note |
| Two to four options that plain text explains | ask in the conversation, no page |
| A proposal, plan or document meant to last | `preview` |

## Skill directory

Start every Bash call that runs a script with these lines (shell state does not
carry over between calls):

```bash
SOLO_SKILL_DIR='${CLAUDE_SKILL_DIR}'
[ -d "$SOLO_SKILL_DIR" ] || SOLO_SKILL_DIR="<absolute path of the directory holding this SKILL.md>"
SIGNOFF="$SOLO_SKILL_DIR/scripts/signoff.py"
```

`${CLAUDE_SKILL_DIR}` is a load-time token, not an environment variable: Claude
Code replaces it before you read this, other harnesses leave it as is. It is
single-quoted so an unreplaced token stays inert; then substitute the absolute
path of this skill's directory, which your harness states. Run the scripts from
the project directory: settings are looked up from the current directory.

## First use: check the setup

```bash
python3 "$SIGNOFF" config
```

`"userConfig": null` means no target is configured: pages go to
`docs/solopreneur/sign-offs/` in the main working tree and open over `file://`,
on this machine only. That is fine when the reader sits at this computer. When
they need the page elsewhere (a phone, another machine), look before asking:

1. The user's instruction files (`CLAUDE.md`, `AGENTS.md`) for a portal, web
   server, or hosting notes.
2. `tailscale status` and `tailscale serve status` (on macOS the CLI may only be
   at `/Applications/Tailscale.app/Contents/MacOS/Tailscale`): which machine the
   phone can reach, and whether port 443 is already served there.
3. Listening web servers (`lsof -nP -iTCP -sTCP:LISTEN` on macOS,
   `ss -ltnp` on Linux) that already serve a folder over https.
4. SSH destinations the user already uses for that machine.

Offer the options you found, each with what it needs (see Providers), and
recommend `local` when nothing fits or the user is unsure. Save the choice in the
`signoffs` block of the user config, `~/.config/solopreneur/config.json` (or the
file `$SOLOPRENEUR_CONFIG` names), merged into the file if it exists: keep its
other top-level keys and `"schemaVersion": 2`. `targets` and `defaultTarget` are
read from nowhere else, so a remote target always goes there: a cloned
repository's own `.solopreneur.json` must never choose where pages are sent, and
one that sets `targets` or `defaultTarget` is refused.

A project's `.solopreneur.json` (the nearest one with a `signoffs` block) may set
only `root`, `lang`, `ttlDays` and `replyTo`, each overriding the user config's
value for that project.

Caution: when the user config has no `preview` block, preview from a plugin
version before sign-offs (one machine may run several, say one per harness
profile) reports it as broken in every project without a nearer `preview` block.
Update every installed copy of the plugin before writing it.

Never start services, change Tailscale, or open ports without the user's
explicit go-ahead. Full key reference: "The `signoffs` block" of
`src/solopreneur/shared/config.md` in the solopreneur repository; a Claude Code
package carries it at `../../shared/config.md` relative to this skill, the
Codex package does not.

## Write the page

```bash
W="$(mktemp -d)/page" && mkdir -p "$W/shots" && echo "$W"
```

Use the printed path in later calls: `$W` is gone by the next Bash call.

`$W/index.html` holds **content only** — no `<html>`, `<head>` or `<body>`;
the publisher adds the header, buttons, reply builder and styles:

```html
<p>What this page decides and how to judge it. The reader has not seen our conversation.</p>

<section data-item="1">
  <h2>1. Reconnect prompt</h2>
  <p>What to look at, and what good looks like.</p>
  <div class="shots">
    <figure><a href="shots/1-ios.jpg"><img src="shots/1-ios.jpg" alt="iOS" loading="lazy"></a><figcaption>iOS</figcaption></figure>
  </div>
</section>

<section data-item="2" data-choices="Open a ticket|Fold into existing|Drop">
  <h2>2. Leftover bug</h2>
</section>
```

- Each item is a `<section data-item="id">`; ids are short, unique on the
  page, and without spaces (they lead each reply line). Default choices are approve / revise /
  reject; `data-choices="A|B|C"` sets a single-choice list of your own (no
  ` — ` inside a label: it starts the note in the reply).
- Images live inside `$W` and use relative paths. Wrap a thumbnail in an
  `<a href>` pointing to the full image so it opens in the page's lightbox.
  Multiple linked thumbnails in the same item share a gallery. The reader
  starts on the clicked image and moves through the item with thumbnails,
  the left and right arrow keys, or a horizontal swipe at the fitted size.
  The adjacent image slides in as the reader drags. A downward swipe at the
  fitted size, a tap outside the image, the close button or Escape dismisses
  the preview and keeps the reader’s input intact.
  Shrink screenshots first (macOS:
  `sips -Z 1600 -s format jpeg -s formatOptions 80 in.png --out "$W/shots/1-ios.jpg"`).
- `.shots` (an image grid) and plain tables are already styled; a `<style>`
  element in the content works for anything else.
- No secrets, passwords or personal data: anyone who can reach the target's
  `url` can read the page, and the `static` and `server` index lists every page
  that has not expired.
- A page with its own complete UI can go out with `--raw`, untouched. Its reply must still
  start with `sign-off <id> r<revision>`, read from `meta.json` over http(s) or
  from `window.SIGNOFF_META` (loaded by `<script src="meta.js">`) under `file://`.
  It must also stop building replies once `expiresAt` (in the same metadata) has
  passed: on `local` and `static` nothing else enforces expiry.

## Review editable copy

Whenever the reader is judging wording, make the wording itself editable, so they
can fix it in place instead of describing the fix in a note. Pick the form by how
the text is read:

| The text is | Use |
|---|---|
| One piece read from start to end: an article, a post, an announcement, an app prompt | the full-text editor, `data-copy-source` |
| Separate short texts, each with its own place or explanation: interface strings, translations, single clauses, titles, captions, A/B wordings | the editable table, `data-copy-cell` |

Text shown only for reference stays plain. Include screenshots in the item when
the reader also needs to see where the wording appears. Both forms save edits
with the other review input, and both keep line breaks. Editing alone records a
wording suggestion, and the reviewer can still choose a decision for the item.
In both, escape `&` and `<` as HTML entities; if the text starts with a newline,
add one extra newline after the opening tag because the browser skips the first
one.

### Full text

Put one direct-child `<textarea data-copy-source>` in the item and fill it with
the exact wording under review. Put separate texts or languages in separate
items if they need independent review.

```html
<section data-item="welcome">
  <h2>Welcome announcement</h2>
  <textarea data-copy-source rows="5">Welcome back.
Your records are ready to view.</textarea>
</section>
```

The editor and live changes sit side by side on wide screens and stack on
phones. The reply includes the full revised text.

### Table of short texts

Write an ordinary table and put a `<textarea data-copy-cell="label">` in each
cell the reader may edit. The first column says where the text appears; add a
column for the explanation or the source text when the reader needs it to judge.

```html
<section data-item="4" data-choices="Use these|Use my edits|Rework">
  <h2>4. Japanese strings for the export screen</h2>
  <table>
    <tr><th>Where</th><th>English</th><th>Japanese</th></tr>
    <tr><th>Save button</th><td>Save</td><td><textarea data-copy-cell="Save button">保存</textarea></td></tr>
    <tr><th>Empty state</th><td>Nothing to export yet</td><td><textarea data-copy-cell="Empty state">書き出すデータがありません</textarea></td></tr>
  </table>
</section>
```

- The page adds the rest: a line saying the text can be edited, cells that grow
  with the text, a highlight and the original wording under each changed cell.
- The label names the cell in the reply, so use the words the reader sees on that
  row. Each is unique within its item. With several editable columns, add the
  column: `Save button / ja`.
- For A/B wordings, put both in one table with the variant in the label
  (`A: button`, `B: button`) and one choice per variant, plus one for the
  reader's own edits.
- One item holds either a full text or a table, not both.

## Publish

```bash
python3 "$SIGNOFF" publish "$W" --slug e2e-sync --title "Cloud Sync e2e, round 2" --dry-run
python3 "$SIGNOFF" publish "$W" --slug e2e-sync --title "Cloud Sync e2e, round 2"
```

The dry run only checks: missing files, `file://`, root-absolute and folder
links (name the file: `details/index.html`, not `details/`), links leaving the
folder or a `<base href>` moving them, symlinks, pipes and other special files, dot files, the 30 MB cap,
heavy images, duplicate item ids or ids with spaces, ids that read as the
reply's own lines (`sign-off`, or starting with `Pending:`, `Overall:` or `Revisions:`) and
choices named `no choice` (these words follow `lang`), `data-item` outside a
`<section>`, editable text whose edits would not reach the reply, and the title length (120 characters). The slug is lowercase letters, digits and
hyphens, at most 12 characters; the page id adds a random suffix (`e2e-sync-k3f`).

| Exit | Meaning |
|---|---|
| 0 | Published and read back: hand out the printed link |
| 2 | A check or the publish failed: fix what the `→` line says |
| 3 | Published, but the read-back did not match: **do not hand out the link**; fix what the `→` line says, then publish again with `--update <id>`, using the id the error names, or `rm` it before starting over |

Whatever fails, publish only where the settings point: never switch the
target, `root` or config to get a page out. Ask the user instead.

Write the link out in full (not as a Markdown link), and say in the message
itself what the reader is deciding: the page holds the detail, not the question.
`--reply-to "…"` overrides where the page tells the reader to paste the reply
(default: `signoffs.replyTo`).

## Read the reply

```
sign-off e2e-sync-k3f r2
1 Approve
2 Revise — rename the button to "Reconnect"
A2 Fold into existing
4 no choice — check the mobile version
  The title needs more room.
Revisions: {"2":"Welcome back.\nYour records are ready to view.","4":{"Save button":"Save changes"}}
Pending: 4, 5
Overall: …
```

- Line 1: page id and revision. When it is not the latest revision, tell the
  reader they reviewed an older version and send the current link.
- Each item starts with its id, choice, and ` — note` when there is one. An
  item with only a note says `no choice`. The note field starts at one row and
  grows with line breaks up to five visible rows. In the reply, lines indented
  by two spaces continue the preceding item's note. Remove the two-space prefix
  to recover the text, including blank lines and any additional indentation.
- `Revisions:` is a JSON object keyed by item id. An edited full text comes back
  as one string, the complete revised text. An edited table comes back as an
  object of label to complete revised text, holding only the cells the reader
  changed: every other cell stands as published. Read the JSON string values to
  preserve newlines and an intentional empty replacement. Use the accompanying
  choice, if any, to determine whether the revision was approved or proposed.
- `Pending:` lists undecided ids; everything after `Overall:` is the overall
  comment and may span lines.
- With `"lang": "zh-Hant"` the keywords are `未選`, `修訂文案：`, `未批：` and `整體：`, and ids
  are joined with `、`. The reader may also just answer in their own words.

## Update or remove

```bash
python3 "$SIGNOFF" publish "$W" --update e2e-sync-k3f   # same URL, revision +1, expiry restarts
python3 "$SIGNOFF" rm e2e-sync-k3f                      # take a page down at once
```

Edit the same folder and publish with `--update`; tell the reader "updated to
revision N". The reply's first line shows which revision they saw.

## Providers

| Provider | For | Needs |
|---|---|---|
| `local` (default; `--target local` selects it by name) | the reader is at this computer | nothing |
| `static` | the user already serves a folder as a website | a folder used only for sign-offs, served at `url` (https, so the copy button works; without long-lived caching, so an update's images are fetched again; with no Content-Security-Policy that blocks the page's inline script or same-origin fetches, sandboxes it without allow-scripts and allow-same-origin, or requires Trusted Types for scripts) on a network only the readers and the publishing machine can reach, such as a tailnet or a VPN; for a remote `host`, SSH and `python3` 3.9+ there |
| `server` | the user wants a dedicated service, e.g. behind Tailscale Serve | the bundled server installed on `host`, reachable only by the readers and the publishing machine (Tailscale Serve on a tailnet, or a reverse proxy on a VPN) |

A login page in front of `url` does not work: the read-back fetches every file
from `url` without credentials, so every publish would exit 3.

```jsonc
// ~/.config/solopreneur/config.json
{
  "schemaVersion": 2,
  "signoffs": {
    "lang": "en",
    "defaultTarget": "home",
    "targets": {
      "home":   { "provider": "server", "host": "me@box", "url": "https://box.example.ts.net/" },
      "portal": { "provider": "static", "host": "me@web", "dir": "/srv/www/sign-offs", "url": "https://portal.example/sign-offs/" }
    }
  }
}
```

**Remote hosts.** For a `host` other than this machine, every publish connects
with `ssh -o BatchMode=yes` and runs the store code it brings along under the
host's `python3`, so publishing never waits for an update on the host. A config
shared by several machines can name the store host itself: there the publisher
recognizes its own name or address and writes locally.

**Installing the server.** On the machine that will serve the pages, after the
user agrees:

```bash
python3 "$SOLO_SKILL_DIR/scripts/server.py" install --port 8791 --lang en --ttl-days 7
```

- It copies `server.py` and `strings.json` to `~/.local/share/solopreneur/sign-offs/`
  (`--dir` to change; then set the target's `dir` to match) and writes a
  launchd agent (macOS) or a systemd user unit (Linux). Pass the same `lang`
  and `ttlDays` as the config: they set the language and wording of the index
  and expired pages.
- It **prints** the commands that start the service and the
  `tailscale serve --bg --https=443 http://127.0.0.1:<port>` line instead of
  running them. Show them to the user and run them only with their go-ahead;
  if the port is taken, whatever holds it has to stop first.
- The server binds to 127.0.0.1 only; https comes from Tailscale Serve or any
  reverse proxy (a sub-path works too). On Linux, `loginctl enable-linger "$USER"`
  keeps it running after logout; a macOS launch agent runs while the user is
  logged in to the desktop.
- On a host without this plugin, copy `scripts/server.py` and
  `assets/strings.json` there and run `python3 server.py install …` beside them.
  Re-run install after a plugin update to update the running server.

## Errors

| Message | What to do |
|---|---|
| In a sandboxed session: `Operation not permitted`, `Read-only file system`, `No usable temporary directory found`, or `Permission denied` on a local path | The sandbox blocked a write outside the workspace (a `static` folder, a `server` store, the temporary folder, or a `local` root outside it, such as the main working tree from a linked worktree) or the network SSH and the read-back use. Ask the user to allow it (an approval prompt, or a session that may write there and reach `url`), then rerun the publish; when the `→` line names a stored page, run its `--update <id>` command instead of `--slug`. `Permission denied (publickey)` from SSH is a login problem: see `cannot reach <host> over SSH` |
| `the page did not pass its checks` | Fix each listed file |
| `index.html is a whole HTML document` | Keep only the content, or publish with `--raw` |
| `cannot reach <host> over SSH` | This machine cannot publish there: fix SSH (key, known host) or publish from one that can |
| `unreadable answer from <host>` | The host needs `python3` 3.9+ on the PATH of a non-interactive SSH session |
| `… was not written by sign-offs` | `dir` points at a real site: give sign-offs a folder of its own |
| `cannot read back …` / `read-back mismatch` (exit 3) | Do not hand out the link. Check that the service runs and `url` reaches it (or that the web server serves `dir`), then publish again with `--update <id>` |
| `<id> has expired` | Publish a new page with `--slug` |
| `… cannot be set in a project's .solopreneur.json` | A repository's file named where pages go. Never copy those targets on your own: ask the user whether the hosts and URLs are theirs before moving them to the user config, and remove the keys from the project file |
| `$SOLOPRENEUR_CONFIG must be an absolute path` | Ask the user to set it to the full path of their config file |

## Limits

- A page stops accepting review at its expiry on every provider. The server
  answers 410 and deletes it within the hour; `local` and `static` delete
  expired pages on the next publish. To keep a page, move it into `preview`.
- Choices are saved in the reader's browser; another browser starts empty.
- The copy button needs https (or `file://` on this machine); over plain http
  the reader copies the selected text by hand.
- `local` links open only on this machine. macOS and Linux only.
