# Vendored Skill

This skill is vendored from a third-party source. **Do not edit in place** —
edits will be overwritten on the next `scripts/sync-vendored.sh` run.

- **Source repo**: https://github.com/Leonxlnx/taste-skill
- **Source path**: `skills/taste-skill`
- **Pinned commit**: f6b76575f949707b4e3c37cd86cb44b0b98643e8
- **Synced at**: 2026-12-23T18:12:22Z
- **License**: see `../../vendor/LICENSES/taste-skill-LICENSE` (source repo: `src/designer/vendor/LICENSES/taste-skill-LICENSE`)

**Not a byte-for-byte mirror.** The sync mechanically rewrites the copied
files so they work as part of a plugin: the frontmatter `name:` is
normalized to the folder name; bundled-script paths are rewritten to
`"${CLAUDE_SKILL_DIR}/"`; argument tokens (`$0`-`$9`) in a
`SKILL.md` that takes no arguments are escaped as `\$0`-`\$9`, so
Claude Code does not substitute them into the body at load time; and
`disable-model-invocation` is injected when the manifest asks for it;
`../../vendor/patches/taste-skill-download-photos.patch` (source repo: `src/designer/vendor/patches/taste-skill-download-photos.patch`)
is applied after copying upstream;
`assets/photos/img` is left out to keep the plugin small. See
`src/designer/scripts/sync-vendored.sh` for the exact transformations and
the reasons.

To update: edit `src/designer/vendor/manifest.json` if needed, then
re-run `./src/designer/scripts/sync-vendored.sh`.
