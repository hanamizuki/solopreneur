"""A skill body must read the same whatever arguments the skill is loaded with.

Claude Code replaces `$N` — its shorthand for `$ARGUMENTS[N]`, counted from
zero — everywhere in a SKILL.md body when the skill is invoked with an argument
at that position: fenced shell, comments and prose alike. `/greenlight
unattended size=s` turned `case "$1"` into `case "size=s"` and the first awk
field into the same text, and nothing failed loudly. Once a placeholder has
taken an argument, the loader also stops appending `ARGUMENTS: …` to the body.

Only the body of SKILL.md is loaded this way: the frontmatter is metadata, and
files a skill reads later arrive untouched.

First-party skills only. A vendored body is escaped by its own sync
(`sync-vendored.sh`), which leaves a placeholder alone where upstream means it.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]

# What the loader expands: a dollar sign and digits that no word character
# follows, unless a single backslash escapes it — two backslashes do not ("Only
# a single backslash directly before the token escapes it",
# https://code.claude.com/docs/en/skills). Claude Code 2.1.345 ships the token
# as `\$(\d+)(?!\w)`. Applied to the released greenlight body with the
# arguments of a recorded load, this substitution reproduced what the model was
# handed byte for byte.
EXPANDS = re.compile(r"(?:(?<!\\)|(?<=\\\\))\$(\d+)(?![A-Za-z0-9_])")

HOW_TO_FIX = (
    "Claude Code rewrites these lines when the skill is invoked with arguments. "
    "A skill body cannot carry a positional parameter: hand the value over in a "
    "named variable (`SIZE=m rank`), name awk fields with `-v`, or move the "
    "shell into a script the body sources (src/solopreneur/shared/config.sh). "
    "Escaping it as `\\$N` works on Claude Code only — Codex shows the "
    "backslash — so it is no fix for a skill published to both. A placeholder "
    "that is meant is written `$ARGUMENTS[N]`."
)


def loaded_with_arguments(text: str) -> str:
    """The text as Claude Code hands it over when every position has an argument."""
    return EXPANDS.sub(lambda match: f"<argument {match[1]}>", text)


def body_lines(skill: Path) -> list[tuple[int, str]]:
    """The lines after the frontmatter, numbered as they are in the file."""
    lines = skill.read_text(encoding="utf-8").splitlines()
    start = 0
    if lines and lines[0] == "---" and "---" in lines[1:]:
        start = lines.index("---", 1) + 1
    return list(enumerate(lines, 1))[start:]


class SkillBodyPlaceholderTests(unittest.TestCase):
    def test_the_loader_expands_a_bare_shorthand_and_nothing_else(self) -> None:
        cases = {
            'case "$1" in': 'case "<argument 1>" in',
            "{ a+=$1; d+=$2 }": "{ a+=<argument 1>; d+=<argument 2> }",
            "a budget of $30K": "a budget of $30K",
            "it costs $9.99": "it costs <argument 9>.99",
            r'local key="\$1"': r'local key="\$1"',
            r"doubled: \\$1": r"doubled: \\<argument 1>",
            "meant: $ARGUMENTS[1]": "meant: $ARGUMENTS[1]",
            'jq --arg bot "$BOT"': 'jq --arg bot "$BOT"',
        }
        for source, loaded in cases.items():
            with self.subTest(source=source):
                self.assertEqual(loaded_with_arguments(source), loaded)

    def test_arguments_do_not_rewrite_any_first_party_skill_body(self) -> None:
        rewritten = []
        for skill in sorted((REPO_ROOT / "skills").glob("*/*/SKILL.md")):
            if (skill.parent / "_VENDOR.md").exists():
                continue
            for number, source in body_lines(skill):
                loaded = loaded_with_arguments(source)
                if loaded != source:
                    rewritten.append(
                        f"{skill.relative_to(REPO_ROOT)}:{number}: {loaded.strip()}"
                    )

        if rewritten:
            self.fail(HOW_TO_FIX + "\n  " + "\n  ".join(rewritten))


if __name__ == "__main__":
    unittest.main()
