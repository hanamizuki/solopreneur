# Vendored Skill

This skill is vendored from a third-party source. **Do not edit in place** —
edits will be overwritten on the next `scripts/sync-vendored.sh` run.

- **Source repo**: https://github.com/TheBushidoCollective/han
- **Source path**: `plugins/specialized/android/skills/jetpack-compose`
- **Pinned commit**: a4df6472611513893a602e5cfe48a75a0a43f75f
- **Synced at**: 2026-12-24T05:47:11Z
- **License**: see `../../vendor/LICENSES/han-LICENSE` (source repo: `src/android-dev/vendor/LICENSES/han-LICENSE`)

**Not a byte-for-byte mirror.** The sync mechanically rewrites the copied
files so they work as part of a plugin: the frontmatter `name:` is
normalized to the folder name; bundled-script paths are rewritten to
`"${CLAUDE_SKILL_DIR}/"`; argument tokens (`$0`-`$9`) in a
`SKILL.md` that takes no arguments are escaped as `\$0`-`\$9`, so
Claude Code does not substitute them into the body at load time; and
`disable-model-invocation` is injected when the manifest asks for it. See
`src/android-dev/scripts/sync-vendored.sh` for the exact transformations and
the reasons.

To update: edit `src/android-dev/vendor/manifest.json` if needed, then
re-run `./src/android-dev/scripts/sync-vendored.sh`.
