"""Runs the shell blocks of todos-babysit and worktree-handoff as their SKILL.md
has them, against throwaway repos with a bare origin and a stub `gh`.

Each block runs under /bin/bash (3.2 on macOS) and, where installed, zsh: the
model runs them in the user's shell, and zsh differs on unmatched globs, word
splitting and reserved names such as `status`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2] / "skills" / "solopreneur"
SHELLS = ["/bin/bash"] + [s for s in [shutil.which("zsh")] if s]
TODOS = {k: f"plans/{k}" for k in ("backlog", "doing", "done", "later")}
DIRS = "".join(f"{k.upper()}=plans/{k}\n" for k in TODOS)

# Answers `gh pr list` from $GH_PRS the way GitHub would: filtered by --state and
# --head, newest first, through --jq. Exits 1 when the fixture is missing.
GH_STUB = r"""#!/usr/bin/env python3
import json, os, subprocess, sys
args = sys.argv[1:]
opt = lambda name, default=None: args[args.index(name) + 1] if name in args else default
assert args[:2] == ["pr", "list"], args
try:
    prs = json.load(open(os.environ["GH_PRS"]))
except OSError:
    sys.exit("gh: network down")
state, head = opt("--state", "open"), opt("--head")
prs = [p for p in prs if state in ("all", p["state"].lower()) and head in (None, p["headRefName"])]
prs.sort(key=lambda p: -p["number"])
sys.exit(subprocess.run(["jq", "-r", opt("--jq", ".")], input=json.dumps(prs), text=True).returncode)
"""


def block(skill: str, needle: str) -> str:
    """The one fenced bash block of a skill that contains `needle`, dedented."""
    body = (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")
    found = []
    for indent, text in re.findall(r"^([ \t]*)```bash\n(.*?)^[ \t]*```$", body, re.M | re.S):
        if needle in text:
            found.append("\n".join(line[len(indent):] for line in text.split("\n")))
    assert len(found) == 1, f"{skill}: {len(found)} bash blocks contain {needle!r}, expected one"
    return found[0]


def fill(text: str, values: dict[str, str]) -> str:
    """Put values where the model would; a placeholder that is gone is an error."""
    for placeholder, value in values.items():
        assert placeholder in text, f"placeholder {placeholder} is not in the block"
        text = text.replace(placeholder, value)
    return text


class Repo:
    def __init__(self, files: dict[str, str] | None = None) -> None:
        self.box = Path(tempfile.mkdtemp(prefix="todos-handoff-")).resolve()
        self.main, self.home = self.box / "my repo", self.box / "home"
        for directory in (self.main, self.home, self.box / "bin"):
            directory.mkdir()
        stub = self.box / "bin" / "gh"
        stub.write_text(GH_STUB)
        stub.chmod(0o755)
        self.env = {
            "PATH": f"{self.box / 'bin'}:{os.environ['PATH']}", "HOME": str(self.home),
            "GH_PRS": str(self.box / "prs.json"), "GIT_CONFIG_NOSYSTEM": "1", "GIT_EDITOR": "true",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
        }
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.box / "origin.git")],
                       env=self.env, check=True)
        self.git("init", "-q", "-b", "main")
        self.git("remote", "add", "origin", str(self.box / "origin.git"))
        for name, text in {"README.md": "x\n", ".gitignore": ".worktrees/\n", **(files or {})}.items():
            self.put(name, text)
        self.commit("init", push="main")
        self.prs()

    def git(self, *args: str, cwd: Path | None = None) -> str:
        done = subprocess.run(["git", *args], cwd=cwd or self.main, env=self.env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert done.returncode == 0, f"git {args}: {done.stdout}"
        return done.stdout.strip()

    def put(self, name: str, text: str, root: Path | None = None) -> None:
        target = (root or self.main) / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def commit(self, message: str, cwd: Path | None = None, push: str | None = None) -> str:
        self.git("add", "-A", cwd=cwd)
        self.git("commit", "-qm", message, cwd=cwd)
        if push:
            self.git("push", "-q", "-u", "origin", push, cwd=cwd)
        return self.git("rev-parse", "HEAD", cwd=cwd)

    def branch(self, name: str, files: dict[str, str] | None = None, push: bool = True) -> tuple[Path, str]:
        """A worktree on a new branch with one commit; returns its path and tip."""
        tree = self.main / ".worktrees" / name.replace("/", "-")
        self.git("worktree", "add", "-q", str(tree), "-b", name)
        for path, text in (files or {"work.txt": f"{name}\n"}).items():
            self.put(path, text, tree)
        return tree, self.commit(f"work on {name}", cwd=tree, push=name if push else None)

    def prs(self, *prs: tuple, fork: bool = False) -> None:
        """PRs as (number, state, branch, head)."""
        Path(self.env["GH_PRS"]).write_text(json.dumps([
            {"number": n, "state": s, "headRefName": b, "headRefOid": h, "title": b, "isCrossRepository": fork}
            for n, s, b, h in prs]))

    def config(self, value: dict) -> None:
        self.put(".claude/solopreneur.json", json.dumps(value), self.home)

    def run(self, shell: str, script: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([shell, "-c", script], cwd=cwd or self.main, env=self.env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)


class ShellBlocks(unittest.TestCase):
    """Runs every `check_*` method once per shell, each on its own repo."""

    def each_shell(self, check, files: dict[str, str] | None = None) -> None:
        for shell in SHELLS:
            with self.subTest(shell=shell):
                repo = Repo(files)
                try:
                    check(repo, shell)
                finally:
                    shutil.rmtree(repo.box)


def marked(*branches: str, text: str = "# Todo\n") -> str:
    return "<!--\n" + "".join(f"Plan-Branch: {b}\n" for b in branches) + "-->\n" + text


class LinkCheck(ShellBlocks):
    def links(self, repo: Repo, shell: str, dirs: str = DIRS) -> dict[str, list[str]]:
        done = repo.run(shell, dirs + block("todos-babysit", "REMOTE_COPIES="))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stderr, "")
        found: dict[str, list[str]] = {}
        for line in done.stdout.splitlines():
            todo, *rest = line.split("\t")
            found.setdefault(Path(todo).name, []).append(" ".join(rest))
        return found

    def test_a_marker_links_and_a_keyword_does_not(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            _, tip = repo.branch("fix/sync")
            repo.prs((7, "OPEN", "fix/sync", tip))
            found = self.links(repo, shell)
            self.assertEqual(found["linked.md"], [f"fix/sync here OPEN #7 {tip}"])
            self.assertEqual(found["sync.md"], ["- - UNLINKED"])
            self.assertEqual(found["mentions-it.md"], ["- - UNLINKED"])

        self.each_shell(check, {
            "plans/doing/linked.md": marked("fix/sync"),
            "plans/backlog/sync.md": "# Sync\n",
            "plans/backlog/mentions-it.md": "# How markers work\n\nPlan-Branch: fix/sync\n",
        })

    def test_a_marker_that_only_the_feature_branch_has(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            _, tip = repo.branch("fix/a", {"plans/doing/同步.md": marked("fix/a")})
            repo.branch("fix/ab", {"plans/doing/other.md": marked("fix/abc")})
            self.assertEqual(self.links(repo, shell)["同步.md"], ["fix/a branch NONE"])
            self.assertEqual(self.links(repo, shell)["other.md"], ["- - UNLINKED"])
            repo.prs((3, "OPEN", "fix/a", tip))
            self.assertEqual(self.links(repo, shell)["同步.md"], [f"fix/a branch OPEN #3 {tip}"])

        self.each_shell(check, {"plans/backlog/同步.md": "# S\n", "plans/backlog/other.md": "# O\n"})

    def test_pr_state_of_a_linked_branch(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            tree, tip = repo.branch("fix/a")
            state = lambda: self.links(repo, shell)["a.md"]
            repo.prs((1, "MERGED", "fix/a", tip))
            self.assertEqual(state(), [f"fix/a here MERGED #1 {tip}"])
            repo.prs((1, "MERGED", "fix/a", tip), (2, "CLOSED", "fix/a", tip))
            self.assertEqual(state(), [f"fix/a here CLOSED #2 {tip}"])
            repo.prs((1, "OPEN", "fix/a", tip), (2, "MERGED", "fix/a", tip))
            self.assertEqual(state(), [f"fix/a here OPEN #1 {tip}"])
            repo.prs((1, "MERGED", "fix/a", tip), fork=True)
            self.assertEqual(state(), ["fix/a here NONE"])
            repo.prs((1, "MERGED", "fix/a", tip))
            repo.put("more.txt", "x", tree)
            repo.commit("more", cwd=tree)
            self.assertEqual(state(), [f"fix/a here CONTINUED #1 {tip}"])

        self.each_shell(check, {"plans/doing/a.md": marked("fix/a")})

    def test_every_branch_of_a_shared_plan_is_listed(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            _, tip = repo.branch("fix/a")
            repo.prs((1, "MERGED", "fix/a", tip))
            self.assertEqual(self.links(repo, shell)["a.md"],
                             [f"fix/a here MERGED #1 {tip}", "fix/b here NONE"])

        self.each_shell(check, {"plans/doing/a.md": marked("fix/a", "fix/b")})

    def test_what_cannot_be_read_is_not_an_answer(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            os.remove(repo.env["GH_PRS"])
            done = repo.run(shell, DIRS + block("todos-babysit", "REMOTE_COPIES="))
            self.assertIn("\tUNKNOWN", done.stdout)
            outside = DIRS.replace("plans/backlog", "/elsewhere/backlog")
            unset = DIRS.replace("plans/doing", "")
            for dirs in (outside, unset):
                done = repo.run(shell, dirs + block("todos-babysit", "REMOTE_COPIES="))
                self.assertNotEqual(done.returncode, 0)
                self.assertIn("HALT", done.stdout)
            repo.git("remote", "set-url", "origin", "/nowhere")
            done = repo.run(shell, DIRS + block("todos-babysit", "REMOTE_COPIES="))
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("HALT", done.stdout)
            self.assertNotIn("a.md", done.stdout)

        self.each_shell(check, {"plans/doing/a.md": marked("fix/a")})


class Cleanup(ShellBlocks):
    def clean(self, repo: Repo, shell: str, cwd: Path | None = None) -> str:
        script = fill(block("todos-babysit", "git worktree remove"), {"{branch}": "fix/a", "{state}": "MERGED"})
        return repo.run(shell, script, cwd).stdout

    def assert_kept(self, repo: Repo, out: str, tree: Path, reason: str) -> None:
        self.assertRegex(out, rf"KEPT fix/a .*{reason}")
        self.assertTrue(tree.is_dir())
        repo.git("rev-parse", "--verify", "refs/heads/fix/a")

    def test_removes_a_clean_worktree_at_the_merged_head(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            tree, tip = repo.branch("fix/a")
            other, _ = repo.branch("fix/ab")
            # As after a squash merge with the remote branch deleted and pruned.
            repo.git("push", "-q", "origin", "--delete", "fix/a")
            repo.prs((1, "MERGED", "fix/a", tip))
            self.assertIn("Removed", self.clean(repo, shell))
            self.assertFalse(tree.exists())
            self.assertTrue(other.is_dir())
            self.assertEqual(repo.git("branch", "--format=%(refname:short)").split(), ["fix/ab", "main"])

        self.each_shell(check)

    def test_keeps_whatever_is_not_provably_merged(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            tree, tip = repo.branch("fix/a")
            merged = (1, "MERGED", "fix/a", tip)
            repo.prs(merged)

            repo.put("work.txt", "edited\n", tree)
            self.assert_kept(repo, self.clean(repo, shell), tree, "uncommitted or untracked")
            repo.git("checkout", "-q", "--", "work.txt", cwd=tree)

            # git's own check honours this setting and would delete the file.
            repo.git("config", "status.showUntrackedFiles", "no")
            repo.put("notes.txt", "mine\n", tree)
            self.assert_kept(repo, self.clean(repo, shell), tree, "uncommitted or untracked")
            os.remove(tree / "notes.txt")

            self.assert_kept(repo, self.clean(repo, shell, cwd=tree), tree, "this session")

            repo.git("worktree", "lock", str(tree))
            self.assert_kept(repo, self.clean(repo, shell), tree, "refused")
            repo.git("worktree", "unlock", str(tree))

            repo.prs(merged, (2, "OPEN", "fix/a", tip))
            self.assert_kept(repo, self.clean(repo, shell), tree, "open")
            repo.prs((1, "CLOSED", "fix/a", tip))
            self.assert_kept(repo, self.clean(repo, shell), tree, "not the head of a PR that is MERGED")
            os.remove(repo.env["GH_PRS"])
            self.assert_kept(repo, self.clean(repo, shell), tree, "could not be read")

            repo.prs(merged)
            repo.put("more.txt", "x", tree)
            repo.commit("after the merge", cwd=tree)
            self.assert_kept(repo, self.clean(repo, shell), tree, "not the head of a PR that is MERGED")

        self.each_shell(check)

    def test_keeps_a_branch_that_is_being_rebased(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            tree, tip = repo.branch("fix/a", {"README.md": "theirs\n"})
            repo.put("README.md", "ours\n")
            repo.commit("conflict", push="main")
            subprocess.run(["git", "rebase", "main"], cwd=tree, env=repo.env, capture_output=True)
            repo.prs((1, "MERGED", "fix/a", tip))
            self.assertIn("KEPT", self.clean(repo, shell))
            self.assertTrue(tree.is_dir())
            repo.git("rev-parse", "--verify", "refs/heads/fix/a")

        self.each_shell(check)


class Maintenance(ShellBlocks):
    def maintain(self, repo: Repo, shell: str) -> str:
        script = fill(block("todos-babysit", "--force-with-lease"), {"{branch}": "fix/a", "{state}": "OPEN"})
        done = repo.run(shell, script)
        return done.stdout + done.stderr

    def advance_main(self, repo: Repo, name: str = "other.txt", text: str = "x\n") -> None:
        repo.put(name, text)
        repo.commit("main moves", push="main")

    def remote(self, repo: Repo) -> str:
        return repo.git("ls-remote", "origin", "refs/heads/fix/a").split()[0]

    def test_rebases_and_pushes_the_reviewed_head(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            tree, tip = repo.branch("fix/a")
            self.advance_main(repo)
            repo.prs((1, "OPEN", "fix/a", tip))
            self.maintain(repo, shell)
            new = repo.git("rev-parse", "HEAD", cwd=tree)
            self.assertNotEqual(new, tip)
            self.assertEqual(self.remote(repo), new)
            self.assertEqual(repo.git("rev-parse", f"{new}^"), repo.git("rev-parse", "main"))

        self.each_shell(check)

    def test_leaves_a_branch_alone_that_others_are_working_on(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            tree, tip = repo.branch("fix/a")
            self.advance_main(repo)

            # Someone pushed from elsewhere, and a fetch has already seen it.
            clone = repo.box / "elsewhere"
            repo.git("clone", "-q", "-b", "fix/a", str(repo.box / "origin.git"), str(clone))
            repo.put("theirs.txt", "x", clone)
            theirs = repo.commit("theirs", cwd=clone, push="fix/a")
            repo.git("fetch", "-q")
            repo.prs((1, "OPEN", "fix/a", theirs))
            self.assertIn("KEPT", self.maintain(repo, shell))
            self.assertEqual(self.remote(repo), theirs)

            # The same while GitHub still reports the old head.
            repo.prs((1, "OPEN", "fix/a", tip))
            self.maintain(repo, shell)
            self.assertEqual(self.remote(repo), theirs)

        self.each_shell(check)

    def test_does_not_touch_a_dirty_worktree_or_an_unreadable_pr(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            tree, tip = repo.branch("fix/a")
            self.advance_main(repo)
            repo.prs((1, "OPEN", "fix/a", tip))
            repo.put("notes.txt", "mine\n", tree)
            self.assertIn("KEPT", self.maintain(repo, shell))
            os.remove(tree / "notes.txt")
            os.remove(repo.env["GH_PRS"])
            self.assertIn("KEPT", self.maintain(repo, shell))
            self.assertEqual(repo.git("rev-parse", "HEAD", cwd=tree), tip)
            self.assertEqual(self.remote(repo), tip)

        self.each_shell(check)

    def test_a_conflict_is_reported_and_not_pushed(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            tree, tip = repo.branch("fix/a", {"README.md": "theirs\n"})
            self.advance_main(repo, "README.md", "ours\n")
            repo.prs((1, "OPEN", "fix/a", tip))
            out = self.maintain(repo, shell)
            self.assertRegex(out, r"CONFLICT in .*\n(.*\n)*README\.md")
            self.assertEqual(self.remote(repo), tip)
            repo.git("rebase", "--abort", cwd=tree)
            self.assertEqual(repo.git("rev-parse", "HEAD", cwd=tree), tip)

        self.each_shell(check)


class TodoMoves(ShellBlocks):
    def move(self, repo: Repo, shell: str, todo: str, dest: str = "$DONE") -> str:
        script = fill(block("todos-babysit", 'git mv "$TODO"'), {"{todo}": todo, "{destination}": dest})
        done = repo.run(shell, DIRS + script)
        return done.stdout + done.stderr

    def test_commits_the_moved_todo_and_nothing_else(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            repo.put("plans/backlog/theirs.md", "# edited by another session\n")
            repo.put("plans/backlog/new.md", "# untracked, another session\n")
            self.move(repo, shell, "plans/doing/a.md")
            done = repo.run(shell, fill(block("todos-babysit", "--no-renames"), {"{message}": "chore: x"}))
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(repo.git("show", "--name-status", "--no-renames", "--format=", "origin/main"),
                             "D\tplans/doing/a.md\nA\tplans/done/a.md")
            self.assertEqual(repo.git("status", "--porcelain", "-uall"),
                             "M plans/backlog/theirs.md\n?? plans/backlog/new.md")

        self.each_shell(check, {"plans/doing/a.md": "# A\n", "plans/backlog/theirs.md": "# T\n"})

    def test_keeps_a_todo_it_cannot_move_safely(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            self.assertIn("KEPT", self.move(repo, shell, "plans/doing/a.md", '$NOT_SET'))
            repo.put("plans/doing/a.md", "# being edited\n")
            self.assertIn("KEPT", self.move(repo, shell, "plans/doing/a.md"))
            self.assertTrue((repo.main / "plans/doing/a.md").is_file())

        self.each_shell(check, {"plans/doing/a.md": "# A\n"})

    def test_moves_todos_that_git_ignores(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            repo.put("plans/doing/a.md", "# A\n")
            self.move(repo, shell, "plans/doing/a.md")
            self.assertTrue((repo.main / "plans/done/a.md").is_file())
            self.assertEqual(repo.git("status", "--porcelain"), "")

        self.each_shell(check, {".gitignore": "plans/\n"})


class Config(ShellBlocks):
    def test_directories_come_from_the_config_without_a_parse_error(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            helpers = f'source "{SKILLS.parents[1] / "src/solopreneur/shared/config.sh"}"\n'
            read = helpers + block("todos-babysit", "LATER=$(") + '\necho "$BACKLOG $DOING $DONE $LATER"'
            self.assertEqual(repo.run(shell, read).stdout.splitlines()[-1].strip(), "")
            repo.config({"default": {"todos": TODOS, "discord": {"channel_id": "1", "guild_id": "2"}}})
            done = repo.run(shell, read)
            self.assertEqual(done.stdout.splitlines()[-1], " ".join(TODOS.values()))
            self.assertEqual(done.stderr, "")

        self.each_shell(check)

    def test_no_default_adds_a_brace_to_a_configured_value(self) -> None:
        # "${VAR:-{}}" ends at its first brace, so a set value prints as `{"a":1}}`.
        for skill in ("todos-babysit", "worktree-handoff"):
            body = (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")
            self.assertFalse(":-{}}" in body, skill)

    def test_nothing_stages_a_whole_tree(self) -> None:
        for skill in ("todos-babysit", "worktree-handoff"):
            body = (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")
            self.assertEqual(re.findall(r"git add (?:-A|--all|\.).*", body), [], skill)


class Handoff(ShellBlocks):
    def handoff(self, repo: Repo, shell: str, plan: str, move: bool = True) -> str:
        """Steps 1, 3, 5, 6 and 7 for an existing plan, from the main checkout."""
        step = lambda needle, **values: fill(
            block("worktree-handoff", needle), {k: v for k, v in values.pop("values", {}).items()})
        script = "\n".join([
            step("read_solopreneur_config todos",
                 values={"${CLAUDE_SKILL_DIR}": str(SKILLS / "worktree-handoff")}),
            'echo "MODE=$MODE BACKLOG=$BACKLOG DOING=$DOING PLANS_DIR=$PLANS_DIR"',
            step('WT="$MAIN_REPO', values={"<slug>": "sync", "<branch-name>": "fix/sync"}),
            step("ALL_FILES=$("),
            'printf "FILE %s\\n" "$ALL_FILES"',
            step('PLAN_REL="<', values={"<path from Step 5>": plan}),
            step('git -C "$WT" mv') if move else "",
            'echo "## Handoff Context" >> "$PLAN_FILE"',
            step("docs(handoff): context", values={"<branch-name>": "fix/sync"}),
        ])
        done = repo.run(shell, script)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("parse error", done.stderr)
        return done.stdout

    def assert_main_untouched(self, repo: Repo, head: str, status: str = "") -> None:
        self.assertEqual(repo.git("rev-parse", "main"), head)
        self.assertEqual(repo.git("branch", "--show-current"), "main")
        self.assertEqual(repo.git("status", "--porcelain", "-uall"), status)

    def committed(self, repo: Repo) -> str:
        return repo.git("show", "--name-status", "--no-renames", "--format=", "origin/fix/sync")

    def test_a_backlog_plan_moves_on_the_branch_only(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            head = repo.git("rev-parse", "HEAD")
            # Both as documented and as the absolute paths older configs hold.
            absolute = {k: str(repo.main / v) for k, v in TODOS.items()}
            for config in ({"default": {"todos": TODOS}}, {"todos": absolute}):
                repo.config(config)
                self.assertIn("MODE=state-machine", self.handoff(repo, shell, "plans/backlog/sync.md"))
                self.assert_main_untouched(repo, head)
                self.assertEqual(self.committed(repo), "D\tplans/backlog/sync.md\nA\tplans/doing/sync.md")
                repo.git("worktree", "remove", str(repo.main / ".worktrees/sync"))
                repo.git("branch", "-qD", "fix/sync")
                repo.git("push", "-q", "origin", "--delete", "fix/sync")

        self.each_shell(check, {"plans/backlog/sync.md": "# Sync\n"})

    def test_a_plan_that_is_not_committed_yet_reaches_the_branch(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            repo.config({"default": {"todos": TODOS}})
            head = repo.git("rev-parse", "HEAD")
            repo.put("plans/backlog/new.md", "# New\n")
            out = self.handoff(repo, shell, "plans/backlog/new.md")
            self.assertIn("plans/backlog/new.md", out)
            self.assertIn("The original is still there", out)
            self.assert_main_untouched(repo, head, "?? plans/backlog/new.md")
            self.assertEqual(self.committed(repo), "A\tplans/doing/new.md")
            self.assertEqual(repo.git("show", "origin/fix/sync:plans/doing/new.md"), "# New\n## Handoff Context")

        self.each_shell(check)

    def test_uncommitted_edits_to_a_plan_reach_the_branch(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            repo.config({"default": {"todos": TODOS}})
            head = repo.git("rev-parse", "HEAD")
            repo.put("plans/doing/sync.md", "# Sync\nedited\n")
            self.handoff(repo, shell, "plans/doing/sync.md", move=False)
            self.assert_main_untouched(repo, head, "M plans/doing/sync.md")
            self.assertIn("edited", repo.git("show", "origin/fix/sync:plans/doing/sync.md"))

        self.each_shell(check, {"plans/doing/sync.md": "# Sync\n"})

    def test_directories_outside_the_repo_count_as_not_configured(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            repo.config({"todos": {"backlog": "/elsewhere/backlog", "doing": "/elsewhere/doing"},
                         "plans": {"dir": "/elsewhere/plans"}})
            head = repo.git("rev-parse", "HEAD")
            out = self.handoff(repo, shell, "docs/solopreneur/plans/sync.md", move=False)
            self.assertIn("MODE=flat BACKLOG= DOING= PLANS_DIR=docs/solopreneur/plans\n", out)
            self.assert_main_untouched(repo, head)
            self.assertEqual(self.committed(repo), "M\tdocs/solopreneur/plans/sync.md")

        self.each_shell(check, {"docs/solopreneur/plans/sync.md": "# Sync\n"})

    def test_the_commit_step_refuses_another_branch(self) -> None:
        def check(repo: Repo, shell: str) -> None:
            head = repo.git("rev-parse", "HEAD")
            repo.put("plans/doing/sync.md", "# Sync\nedited\n")
            commit = fill(block("worktree-handoff", "docs(handoff): context"), {"<branch-name>": "fix/sync"})
            done = repo.run(shell, f'WT="{repo.main}"; PLAN_REL=plans/doing/sync.md\n{commit}')
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("HALT", done.stdout)
            self.assertEqual(repo.git("rev-parse", "HEAD"), head)
            self.assertEqual(repo.git("status", "--porcelain"), "M plans/doing/sync.md")

        self.each_shell(check, {"plans/doing/sync.md": "# Sync\n"})


if __name__ == "__main__":
    unittest.main()
