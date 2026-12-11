"""A skill body must read the same whatever arguments the skill is loaded with.

Claude Code replaces `$N` — its shorthand for `$ARGUMENTS[N]`, counted from
zero — everywhere in a SKILL.md body when the skill is invoked with an argument
at that position: fenced shell, comments and prose alike. `/greenlight
unattended size=s` turned `case "$1"` into `case "size=s"` and the first awk
field into the same text, and nothing failed loudly. Once a placeholder has
taken an argument, the loader also stops appending `ARGUMENTS: …` to the body.

Only SKILL.md is loaded this way; files a skill reads later arrive untouched.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]

# What the loader expands: a dollar sign and digits, unless a single backslash
# escapes it — two backslashes do not ("Only a single backslash directly before
# the token escapes it", https://code.claude.com/docs/en/skills). Applied to the
# released greenlight body with the arguments of a recorded load, this
# substitution reproduced what the model was handed byte for byte.
EXPANDS = re.compile(r"(?:(?<!\\)|(?<=\\\\))\$(\d+)")

HOW_TO_FIX = (
    "Claude Code rewrites these lines when the skill is invoked with arguments. "
    "A skill body cannot carry a positional parameter: hand the value over in a "
    "named variable (`SIZE=m rank`), name awk fields with `-v`, or move the "
    "shell into a script the body sources (src/solopreneur/shared/config.sh). "
    "Escaping it as `\\$N` works on Claude Code only — Codex shows the "
    "backslash — so it is no fix for a skill published to both. A placeholder "
    "that is meant is written `$ARGUMENTS[N]`."
)


def loaded_with_arguments(body: str) -> str:
    """The body as Claude Code hands it over when every position has an argument."""
    return EXPANDS.sub(lambda match: f"<argument {match[1]}>", body)


class SkillBodyPlaceholderTests(unittest.TestCase):
    def test_arguments_do_not_rewrite_any_skill_body(self) -> None:
        rewritten = []
        for skill in sorted((REPO_ROOT / "skills").glob("*/*/SKILL.md")):
            body = skill.read_text(encoding="utf-8")
            pairs = zip(body.splitlines(), loaded_with_arguments(body).splitlines())
            for number, (source, loaded) in enumerate(pairs, 1):
                if source != loaded:
                    rewritten.append(
                        f"{skill.relative_to(REPO_ROOT)}:{number}: {loaded.strip()}"
                    )

        if rewritten:
            self.fail(HOW_TO_FIX + "\n  " + "\n  ".join(rewritten))


if __name__ == "__main__":
    unittest.main()
