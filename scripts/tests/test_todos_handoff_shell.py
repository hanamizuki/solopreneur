"""Runs the shell blocks of todos-babysit and worktree-handoff as their SKILL.md
has them, against throwaway repos with a bare origin and a stub `gh`.

Each block runs under /bin/bash (3.2 on macOS) and, where installed, zsh: the
model runs them in the user's shell, and zsh differs on unmatched globs, word
splitting and reserved names such as `status`.
"""

from __future__ import annotations

import functools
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
# --head, through --jq. Exits 1 when the fixture is missing. $GH_MEANWHILE is what
# another session does while GitHub is being asked.
GH_STUB = r"""#!/usr/bin/env python3
import json, os, subprocess, sys
args = sys.argv[1:]
opt = lambda name, default=None: args[args.index(name) + 1] if name in args else default
assert args[:2] == ["pr", "list"], args
subprocess.run(os.environ.get("GH_MEANWHILE", ""), shell=True, check=True, stdout=subprocess.DEVNULL)
try:
    prs = json.load(open(os.environ["GH_PRS"]))
except OSError:
    sys.exit("gh: network down")
state, head = opt("--state", "open"), opt("--head")
prs = [p for p in prs if state in ("all", p["state"].lower()) and head in (None, p["headRefName"])]
sys.exit(subprocess.run(["jq", "-r", opt("--jq", ".")], input=json.dumps(prs), text=True).returncode)
"""


def block(skill: str, needle: str) -> str:
    """The one fenced bash block of a skill that contains `needle`, dedented."""
    body = (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")
    found = []
    for indent, text in re.findall(r"^([ \t]*)```bash\n(.*?)^[ \t]*```$", body, re.M | re.S):
        if needle in text:
            found.append("\n".join(line.removeprefix(indent) for line in text.split("\n")))
    assert len(found) == 1, f"{skill}: {len(found)} bash blocks contain {needle!r}, expected one"
    return found[0]


def fill(text: str, values: dict[str, str]) -> str:
    """Put values where the model would; a placeholder that is gone is an error."""
    for placeholder, value in values.items():
        assert placeholder in text, f"placeholder {placeholder} is not in the block"
        text = text.replace(placeholder, value)
    return text


class Repo:
    def __init__(self, files: dict[str, str] | None) -> None:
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

    def prs(self, *prs: tuple, fork: bool = False, base: str = "main", merge: str | None = None) -> None:
        """PRs as (number, state, branch, head). The merge commit is on main unless given."""
        merge = merge or self.git("rev-parse", "origin/main")
        Path(self.env["GH_PRS"]).write_text(json.dumps([
            {"number": n, "state": s, "url": f"https://gh/pull/{n}", "headRefName": b, "headRefOid": h, "title": b, "baseRefName": base,
             "mergeCommit": {"oid": merge} if s == "MERGED" else None,
             "isCrossRepository": fork} for n, s, b, h in prs]))

    def config(self, value: dict) -> None:
        self.put(".claude/solopreneur.json", json.dumps(value), self.home)

    def run(self, shell: str, script: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([shell, "-c", script], cwd=cwd or self.main, env=self.env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def each_shell(files: dict[str, str] | None = None):
    """Runs a test once per shell, each on its own repo."""
    def wrap(test):
        @functools.wraps(test)
        def run(self) -> None:
            for shell in SHELLS:
                with self.subTest(shell=shell):
                    repo = Repo(files)
                    try:
                        test(self, repo, shell)
                    finally:
                        shutil.rmtree(repo.box)
        return run
    return wrap


def marked(*branches: str) -> str:
    return "<!--\n" + "".join(f"Plan-Branch: {b}\n" for b in branches) + "-->\n# Todo\n"


class LinkCheck(unittest.TestCase):
    CHECK = DIRS + block("todos-babysit", "BRANCH_COPIES=")

    def links(self, repo: Repo, shell: str) -> dict[str, list[str]]:
        done = repo.run(shell, self.CHECK)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        # find names a directory that is missing; nothing else may complain.
        self.assertEqual([e for e in done.stderr.splitlines() if "No such file" not in e], [])
        found: dict[str, list[str]] = {}
        for line in done.stdout.splitlines():
            todo, *rest = line.split("\t")
            found.setdefault(Path(todo).name, []).append(" ".join(rest))
        return found

    @each_shell({
        "plans/doing/linked.md": marked("fix/sync"),
        "plans/backlog/sync.md": "# Sync\n",
        "plans/backlog/mentions-it.md": "# How markers work\n\nPlan-Branch: fix/sync\n",
    })
    def test_a_marker_links_and_a_keyword_does_not(self, repo: Repo, shell: str) -> None:
        _, tip = repo.branch("fix/sync")
        repo.prs((7, "OPEN", "fix/sync", tip))
        found = self.links(repo, shell)
        self.assertEqual(found["linked.md"], [f"fix/sync here OPEN https://gh/pull/7 {tip}"])
        self.assertEqual(found["sync.md"], ["- - UNLINKED"])
        self.assertEqual(found["mentions-it.md"], ["- - UNLINKED"])

    @each_shell({"plans/backlog/同步.md": "# S\n", "plans/backlog/other.md": "# O\n"})
    def test_a_marker_that_only_the_feature_branch_has(self, repo: Repo, shell: str) -> None:
        for setting in ("grep.lineNumber", "grep.column"):
            repo.git("config", setting, "true")
        repo.git("config", "color.grep", "always")
        _, tip = repo.branch("fix/a", {"plans/doing/同步.md": marked("fix/a")})
        repo.branch("fix/ab", {"plans/doing/other.md": marked("fix/abc", "ab")})
        found = self.links(repo, shell)
        self.assertEqual(found["同步.md"], ["fix/a branch NONE"])
        self.assertEqual(found["other.md"], ["- - UNLINKED"])
        for state in ("OPEN", "MERGED"):
            repo.prs((3, state, "fix/a", tip))
            self.assertEqual(self.links(repo, shell)["同步.md"], [f"fix/a branch {state} https://gh/pull/3 {tip}"])

    @each_shell({"plans/backlog/a.md": "# A\n"})
    def test_a_marker_on_a_branch_that_was_never_pushed(self, repo: Repo, shell: str) -> None:
        repo.branch("fix/a", {"plans/doing/a.md": marked("fix/a")}, push=False)
        self.assertEqual(self.links(repo, shell)["a.md"], ["fix/a branch NONE"])

    @each_shell({"plans/backlog/a.md": "# A\n"})
    def test_a_marker_that_a_single_branch_clone_does_not_fetch(self, repo: Repo, shell: str) -> None:
        repo.branch("fix/a", {"plans/doing/a.md": marked("fix/a")})
        origin = str(repo.box / "origin.git")
        repo.main = repo.box / "single"
        repo.git("clone", "-q", "--single-branch", origin, str(repo.main), cwd=repo.box)
        self.assertEqual(self.links(repo, shell)["a.md"], ["fix/a branch NONE"])

    @each_shell({"plans/doing/a.md": marked("fix/a")})
    def test_pr_state_of_a_linked_branch(self, repo: Repo, shell: str) -> None:
        tree, tip = repo.branch("fix/a")
        state = lambda: self.links(repo, shell)["a.md"]
        repo.prs((1, "MERGED", "fix/a", tip))
        self.assertEqual(state(), [f"fix/a here MERGED https://gh/pull/1 {tip}"])
        repo.prs((1, "MERGED", "fix/a", tip), (2, "CLOSED", "fix/a", tip))
        self.assertEqual(state(), [f"fix/a here CLOSED https://gh/pull/2 {tip}"])
        repo.prs((1, "CLOSED", "fix/a", tip), (2, "MERGED", "fix/a", tip))
        self.assertEqual(state(), [f"fix/a here AMBIGUOUS https://gh/pull/2 {tip}"])
        repo.prs((1, "OPEN", "fix/a", tip), (2, "MERGED", "fix/a", tip))
        self.assertEqual(state(), [f"fix/a here OPEN https://gh/pull/1 {tip}"])
        repo.prs((1, "MERGED", "fix/a", tip), fork=True)
        self.assertEqual(state(), ["fix/a here NONE"])
        # Merged into another feature branch, known here or not.
        for merge in (tip, "0" * 40):
            repo.prs((1, "MERGED", "fix/a", tip), merge=merge)
            self.assertEqual(state(), [f"fix/a here ELSEWHERE https://gh/pull/1 {tip}"])
        repo.prs((1, "MERGED", "fix/a", tip))
        repo.put("more.txt", "x", tree)
        repo.commit("more", cwd=tree)
        self.assertEqual(state(), [f"fix/a here CONTINUED https://gh/pull/1 {tip}"])

    @each_shell({"plans/doing/a.md": marked("fix/a", "fix/b")})
    def test_every_branch_of_a_shared_plan_is_listed(self, repo: Repo, shell: str) -> None:
        _, tip = repo.branch("fix/a")
        repo.prs((1, "MERGED", "fix/a", tip))
        self.assertEqual(self.links(repo, shell)["a.md"],
                         [f"fix/a here MERGED https://gh/pull/1 {tip}", "fix/b here NONE"])

    @each_shell({"plans/doing/a.md": marked("fix/a")})
    def test_what_cannot_be_read_is_not_an_answer(self, repo: Repo, shell: str) -> None:
        os.remove(repo.env["GH_PRS"])
        self.assertIn("\tUNKNOWN", repo.run(shell, self.CHECK).stdout)
        for old, new in (("plans/backlog", "/elsewhere/backlog"), ("plans/doing", ""),
                         ("plans/done", "/elsewhere/done"), ("-F 'Plan-Branch: '", "--no-such-option")):
            self.assertIn(old, self.CHECK)
            done = repo.run(shell, self.CHECK.replace(old, new))
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("HALT", done.stdout)
        done = repo.run(shell, self.CHECK.replace("plans/", "typo/"))
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("HALT", done.stdout)
        repo.git("remote", "set-url", "origin", "/nowhere")
        done = repo.run(shell, self.CHECK)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("HALT", done.stdout)
        self.assertNotIn("a.md", done.stdout)

    @each_shell()
    def test_hints_list_closed_prs_and_say_when_they_are_unknown(self, repo: Repo, shell: str) -> None:
        hints = re.sub(r"\{keywords.*?\}", "sync|export", block("todos-babysit", "HINTS UNKNOWN"))
        repo.prs((1, "CLOSED", "fix/Sync", "a"), (2, "OPEN", "fix/other", "b"))
        self.assertEqual(repo.run(shell, hints).stdout, "#1 CLOSED fix/Sync fix/Sync\n")
        os.remove(repo.env["GH_PRS"])
        self.assertIn("HINTS UNKNOWN", repo.run(shell, hints).stdout)


class Cleanup(unittest.TestCase):
    def clean(self, repo: Repo, shell: str, cwd: Path | None = None) -> str:
        script = fill(block("todos-babysit", "git worktree remove"), {"{branch}": "fix/a", "{state}": "MERGED"})
        return repo.run(shell, script, cwd).stdout

    def assert_kept(self, repo: Repo, out: str, tree: Path, reason: str) -> None:
        self.assertRegex(out, rf"KEPT fix/a\b.*: .*{reason}")
        self.assertTrue(tree.is_dir())
        repo.git("rev-parse", "--verify", "refs/heads/fix/a")

    @each_shell()
    def test_removes_a_clean_worktree_at_the_merged_head(self, repo: Repo, shell: str) -> None:
        tree, tip = repo.branch("fix/a")
        other, _ = repo.branch("fix/ab")
        # As after a squash merge with the remote branch deleted and pruned.
        repo.git("push", "-q", "origin", "--delete", "fix/a")
        repo.prs((1, "MERGED", "fix/a", tip))
        self.assertIn("Removed", self.clean(repo, shell))
        self.assertFalse(tree.exists())
        self.assertTrue(other.is_dir())
        self.assertEqual(repo.git("branch", "--format=%(refname:short)").split(), ["fix/ab", "main"])

        # A new PR on the same branch name counts, even though nothing is left here.
        repo.prs((1, "MERGED", "fix/a", tip), (2, "OPEN", "fix/a", tip))
        self.assertRegex(self.clean(repo, shell), "KEPT .*a PR is open")

    @each_shell()
    def test_keeps_whatever_is_not_provably_merged(self, repo: Repo, shell: str) -> None:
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
        self.assert_kept(repo, self.clean(repo, shell), tree, "refused to remove")
        repo.git("worktree", "unlock", str(tree))

        repo.prs(merged, (2, "OPEN", "fix/a", tip))
        self.assert_kept(repo, self.clean(repo, shell), tree, "a PR is open")
        repo.prs((1, "CLOSED", "fix/a", tip))
        self.assert_kept(repo, self.clean(repo, shell), tree, "not the head of a PR that is MERGED")
        repo.prs(merged, merge=tip)
        self.assert_kept(repo, self.clean(repo, shell), tree, "not into main")
        os.remove(repo.env["GH_PRS"])
        self.assert_kept(repo, self.clean(repo, shell), tree, "could not be read")

        repo.prs(merged)
        repo.put("more.txt", "x", tree)
        repo.commit("after the merge", cwd=tree)
        self.assert_kept(repo, self.clean(repo, shell), tree, "not the head of a PR that is MERGED")

    @each_shell()
    def test_keeps_a_branch_that_is_being_rebased(self, repo: Repo, shell: str) -> None:
        tree, tip = repo.branch("fix/a", {"README.md": "theirs\n"})
        repo.put("README.md", "ours\n")
        repo.commit("conflict", push="main")
        subprocess.run(["git", "rebase", "main"], cwd=tree, env=repo.env, capture_output=True)
        repo.prs((1, "MERGED", "fix/a", tip))
        self.assert_kept(repo, self.clean(repo, shell), tree, "refused to delete")


class Maintenance(unittest.TestCase):
    def maintain(self, repo: Repo, shell: str) -> str:
        script = fill(block("todos-babysit", "--force-with-lease"), {"{branch}": "fix/a", "{state}": "OPEN"})
        done = repo.run(shell, script)
        return done.stdout + done.stderr

    def advance_main(self, repo: Repo, name: str = "other.txt") -> None:
        repo.put(name, "ours\n")
        repo.commit("main moves", push="main")

    def remote(self, repo: Repo) -> str:
        return repo.git("ls-remote", "origin", "refs/heads/fix/a").split()[0]

    @each_shell()
    def test_rebases_and_pushes_the_reviewed_head(self, repo: Repo, shell: str) -> None:
        tree, lower = repo.branch("fix/a")
        # Another branch on the way, which rebase.updateRefs would move along.
        repo.git("branch", "feature/lower", lower)
        repo.git("config", "rebase.updateRefs", "true")
        repo.put("more.txt", "x", tree)
        tip = repo.commit("more", cwd=tree, push="fix/a")
        self.advance_main(repo)
        repo.prs((1, "OPEN", "fix/a", tip))
        self.maintain(repo, shell)
        new = repo.git("rev-parse", "HEAD", cwd=tree)
        self.assertNotEqual(new, tip)
        self.assertEqual(self.remote(repo), new)
        self.assertEqual(repo.git("rev-parse", f"{new}~2"), repo.git("rev-parse", "main"))
        self.assertEqual(repo.git("rev-parse", "feature/lower"), lower)

    @each_shell()
    def test_leaves_a_branch_alone_that_others_are_working_on(self, repo: Repo, shell: str) -> None:
        _, tip = repo.branch("fix/a")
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

    @each_shell()
    def test_neither_state_ignores_commits_on_origin(self, repo: Repo, shell: str) -> None:
        tree, tip = repo.branch("fix/a")
        self.advance_main(repo)
        repo.git("commit", "-q", "--allow-empty", "-m", "pushed from elsewhere", cwd=tree)
        repo.git("push", "-q", cwd=tree)
        repo.git("reset", "-q", "--hard", tip, cwd=tree)
        for state in ("OPEN", "MERGED"):
            repo.prs((1, state, "fix/a", tip))
            script = fill(block("todos-babysit", "--force-with-lease"), {"{branch}": "fix/a", "{state}": state})
            self.assertRegex(repo.run(shell, script).stdout, "KEPT .*another commit")
        self.assertTrue(tree.is_dir())

    @each_shell()
    def test_does_not_publish_what_is_committed_during_the_check(self, repo: Repo, shell: str) -> None:
        tree, tip = repo.branch("fix/a")
        self.advance_main(repo)
        repo.prs((1, "OPEN", "fix/a", tip))
        repo.env["GH_MEANWHILE"] = f"git -C '{tree}' commit -q --allow-empty -m 'not pushed yet'"
        self.assertRegex(self.maintain(repo, shell), "KEPT .*not the head")
        self.assertEqual(self.remote(repo), tip)

    @each_shell()
    def test_does_not_publish_what_is_committed_around_the_rebase(self, repo: Repo, shell: str) -> None:
        tree, tip = repo.branch("fix/a")
        self.advance_main(repo)
        real, wrapper = shutil.which("git"), repo.box / "bin" / "git"
        commit = f'"{real}" -C "{tree}" commit -q --allow-empty -m "not pushed yet"'
        for race in (f'{commit}; "{real}" "$@"', f'"{real}" "$@"; {commit}'):
            repo.git("reset", "-q", "--hard", tip, cwd=tree)
            repo.prs((1, "OPEN", "fix/a", tip))
            wrapper.write_text(f'''#!/bin/sh
case " $* " in *" rebase origin/main "*) {race}; exit ;; esac
exec "{real}" "$@"
''')
            wrapper.chmod(0o755)
            self.assertRegex(self.maintain(repo, shell), "KEPT .*nothing was pushed")
            self.assertEqual(self.remote(repo), tip)
            wrapper.unlink()
            self.assertIn("not pushed yet", repo.git("log", "--format=%s", "fix/a"))

    @each_shell()
    def test_does_not_touch_what_it_cannot_judge(self, repo: Repo, shell: str) -> None:
        tree, tip = repo.branch("fix/a")
        self.advance_main(repo)
        repo.prs((1, "OPEN", "fix/a", tip))
        repo.put("notes.txt", "mine\n", tree)
        self.assertRegex(self.maintain(repo, shell), "KEPT .*untracked")
        os.remove(tree / "notes.txt")
        repo.prs((1, "OPEN", "fix/a", tip), base="feature/stack")
        self.assertRegex(self.maintain(repo, shell), "KEPT .*not based on main")
        os.remove(repo.env["GH_PRS"])
        self.assertRegex(self.maintain(repo, shell), "KEPT .*could not be read")
        self.assertEqual(repo.git("rev-parse", "HEAD", cwd=tree), tip)
        self.assertEqual(self.remote(repo), tip)

    @each_shell()
    def test_a_conflict_is_reported_and_not_pushed(self, repo: Repo, shell: str) -> None:
        tree, tip = repo.branch("fix/a", {"README.md": "theirs\n"})
        self.advance_main(repo, "README.md")
        repo.prs((1, "OPEN", "fix/a", tip))
        self.assertRegex(self.maintain(repo, shell), r"CONFLICT in .*\n(.*\n)*README\.md")
        self.assertEqual(self.remote(repo), tip)
        repo.git("rebase", "--abort", cwd=tree)
        self.assertEqual(repo.git("rev-parse", "HEAD", cwd=tree), tip)


class Resume(unittest.TestCase):
    @each_shell()
    def test_a_worktree_for_a_branch_that_exists_keeps_its_work(self, repo: Repo, shell: str) -> None:
        create = block("todos-babysit", "git worktree add .worktrees/{dir} -b")
        main = repo.git("rev-parse", "HEAD")
        # With a second remote, git does not pick origin's branch on its own.
        below, _ = repo.branch("fix/new/below")  # on origin only, and not fix/new
        repo.git("worktree", "remove", str(below))
        repo.git("branch", "-qD", "fix/new/below")
        for name, where in (("fix/new", ""), ("fix/local", "here"), ("fix/pushed", "origin"), ("fix/fork", "both")):
            tip = main
            if where:
                tree, tip = repo.branch(name)
                repo.git("worktree", "remove", str(tree))
            if where in ("origin", "both"):
                repo.git("branch", "-qD", name)
            if where == "both":
                repo.git("remote", "add", "fork", str(repo.box / "origin.git"))
                repo.git("fetch", "-q", "fork")
                repo.git("config", "checkout.defaultRemote", "fork")
            path = name.replace("/", "-")
            done = repo.run(shell, fill(create, {"{dir}": path, "{branch}": name}))
            self.assertEqual(done.returncode, 0, done.stderr)
            tree = repo.main / ".worktrees" / path
            self.assertEqual(repo.git("rev-parse", "HEAD", cwd=tree), tip)
            self.assertEqual(repo.git("branch", "--show-current", cwd=tree), name)
            if where in ("origin", "both"):
                self.assertEqual(repo.git("rev-parse", "--abbrev-ref", "@{u}", cwd=tree), f"origin/{name}")


class TodoMoves(unittest.TestCase):
    def move(self, repo: Repo, shell: str, dest: str = "$DONE", cwd: Path | None = None) -> str:
        script = fill(block("todos-babysit", 'git mv "$TODO"'),
                      {"{todo}": "plans/doing/同步.md", "{destination}": dest})
        done = repo.run(shell, DIRS + script, cwd)
        return done.stdout + done.stderr

    def commit(self, repo: Repo, shell: str, cwd: Path | None = None) -> str:
        script = re.sub(r"\{old and new.*?\}", "plans/doing/同步.md\nplans/done/同步.md",
                        block("todos-babysit", "--no-renames"))
        done = repo.run(shell, fill(script, {"{message}": "chore: x"}), cwd)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    @each_shell({"plans/doing/同步.md": "# A\n", "plans/backlog/theirs.md": "# T\n"})
    def test_commits_the_moved_todo_and_nothing_else(self, repo: Repo, shell: str) -> None:
        head = repo.git("rev-parse", "HEAD")
        repo.put("plans/backlog/theirs.md", "# edited by another session\n")
        repo.put("plans/backlog/new.md", "# untracked, another session\n")
        self.move(repo, shell)

        repo.git("add", "plans/backlog/theirs.md")
        self.assertIn("KEPT", self.commit(repo, shell))
        self.assertEqual(repo.git("rev-parse", "HEAD", "origin/main").split(), [head, head])

        # A commit another session has not pushed is not published.
        repo.git("restore", "--staged", "plans/backlog/theirs.md")
        held = repo.git("commit-tree", "-p", head, "-m", "held back", f"{head}^{{tree}}")
        repo.git("update-ref", "refs/heads/main", held)
        self.assertRegex(self.commit(repo, shell), "KEPT.*differ")
        self.assertEqual(repo.git("rev-parse", "HEAD", "origin/main").split(), [held, head])
        repo.git("update-ref", "refs/heads/main", head)

        # Staged only after the check has passed.
        hook = repo.main / ".git/hooks/pre-commit"
        hook.write_text("#!/bin/sh\ngit add plans/backlog/theirs.md\n")
        hook.chmod(0o755)
        staged = "plans/backlog/theirs.md\nplans/doing/同步.md\nplans/done/同步.md"
        self.assertRegex(self.commit(repo, shell), "KEPT.*taken back")
        self.assertEqual(repo.git("rev-parse", "HEAD", "origin/main").split(), [head, head])
        self.assertEqual(repo.git("-c", "core.quotePath=false", "diff", "--cached", "--name-only", "--no-renames"), staged)

        # Another session commits on top, before this commit is looked at.
        repo.git("restore", "--staged", "plans/backlog/theirs.md")
        hook.unlink()
        after = repo.main / ".git/hooks/post-commit"
        after.write_text("#!/bin/sh\nrm .git/hooks/post-commit\ngit commit -qm theirs plans/backlog/theirs.md\n")
        after.chmod(0o755)
        self.assertIn("NOT PUSHED", self.commit(repo, shell))
        self.assertEqual(repo.git("log", "--format=%s", f"{head}..main").split("\n"), ["theirs", "chore: x"])
        self.assertEqual(repo.git("rev-parse", "origin/main"), head)
        repo.git("reset", "-q", "--soft", head)

        repo.git("restore", "--staged", "plans/backlog/theirs.md")
        hook.touch(0o755)
        hook.write_text("#!/bin/sh\nexit 1\n")
        self.assertIn("KEPT: git refused", self.commit(repo, shell))
        hook.unlink()

        self.commit(repo, shell)
        self.assertEqual(repo.git("-c", "core.quotePath=false", "show", "--name-status", "--no-renames",
                                  "--format=", "origin/main"),
                         "D\tplans/doing/同步.md\nA\tplans/done/同步.md")
        self.assertEqual(repo.git("status", "--porcelain", "-uall"),
                         "M plans/backlog/theirs.md\n?? plans/backlog/new.md")

    @each_shell({"plans/doing/同步.md": "# A\n"})
    def test_never_changes_todos_on_a_feature_branch(self, repo: Repo, shell: str) -> None:
        tree, tip = repo.branch("fix/a")
        repo.git("checkout", "-q", "-b", "fix/b")
        for checkout in (tree, repo.main):
            self.assertRegex(self.move(repo, shell, cwd=checkout), "KEPT .*not on main")
            self.assertEqual(repo.git("status", "--porcelain", cwd=checkout), "")
            head = repo.git("rev-parse", "HEAD", cwd=checkout)
            (checkout / "plans/done").mkdir()
            repo.git("mv", "plans/doing/同步.md", "plans/done/同步.md", cwd=checkout)
            self.assertRegex(self.commit(repo, shell, cwd=checkout), "KEPT.*not on main")
            self.assertEqual(repo.git("rev-parse", "HEAD", cwd=checkout), head)

    @each_shell({"plans/doing/同步.md": "# A\n"})
    def test_keeps_a_todo_it_cannot_move_safely(self, repo: Repo, shell: str) -> None:
        self.assertRegex(self.move(repo, shell, "$NOT_SET"), "KEPT .*not configured")
        repo.put("plans/done/同步.md", "# another one\n")
        self.assertRegex(self.move(repo, shell), "KEPT .*already has a file")
        self.assertEqual((repo.main / "plans/done/同步.md").read_text(), "# another one\n")
        os.remove(repo.main / "plans/done/同步.md")
        repo.put("plans/doing/同步.md", "# being edited\n")
        self.assertRegex(self.move(repo, shell), "KEPT .*nobody has committed")
        self.assertTrue((repo.main / "plans/doing/同步.md").is_file())

    @each_shell({".gitignore": "plans/\n"})
    def test_moves_todos_that_git_ignores(self, repo: Repo, shell: str) -> None:
        repo.put("plans/doing/同步.md", "# A\n")
        self.assertIn("nothing to commit", self.move(repo, shell))
        self.assertTrue((repo.main / "plans/done/同步.md").is_file())
        self.assertEqual(repo.git("status", "--porcelain"), "")


class Config(unittest.TestCase):
    @each_shell()
    def test_directories_come_from_the_config_without_a_parse_error(self, repo: Repo, shell: str) -> None:
        helpers = f'source "{SKILLS.parents[1] / "src/solopreneur/shared/config.sh"}"\n'
        read = helpers + block("todos-babysit", "LATER=$(")
        self.assertEqual(repo.run(shell, read).stdout.splitlines()[:4], ["BACKLOG=", "DOING=", "DONE=", "LATER="])
        # Both as documented and as the absolute paths older configs hold.
        for todos in (TODOS, {k: str(repo.main / v) for k, v in TODOS.items()}):
            repo.config({"default": {"todos": todos, "discord": {"channel_id": "1", "guild_id": "2"}}})
            done = repo.run(shell, read)
            self.assertEqual(done.stdout.splitlines()[:4], DIRS.splitlines())
            self.assertEqual(done.stderr, "")

    def test_no_default_adds_a_brace_to_a_configured_value(self) -> None:
        # "${VAR:-{}}" ends at its first brace, so a set value prints as `{"a":1}}`.
        for skill in ("todos-babysit", "worktree-handoff"):
            body = (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")
            self.assertFalse(":-{}}" in body, skill)

    def test_nothing_stages_a_whole_tree(self) -> None:
        for skill in ("todos-babysit", "worktree-handoff"):
            body = (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")
            self.assertEqual(re.findall(r"git add (?:-A|--all|\.).*", body), [], skill)


def step(needle: str, values: dict[str, str] = {}) -> str:
    return fill(block("worktree-handoff", needle), values)


RESOLVE = step("read_solopreneur_config todos", {"${CLAUDE_SKILL_DIR}": str(SKILLS / "worktree-handoff")})
CREATE = step('WT="$MAIN_REPO', {"<slug>": "sync", "<branch-name>": "fix/sync"})
LIST = step("ALL_FILES=$(")
BRING = step('PLAN_REL="<', {"<path from Step 5>": "plans/backlog/sync.md"})
MOVE = step('git -C "$WT" mv')
MARK = step("python3 -c", {"<branch-name>": "fix/sync"})
COMMIT = step("docs(handoff): context", {"<branch-name>": "fix/sync"})


class Handoff(unittest.TestCase):
    def handoff(self, repo: Repo, shell: str, plan: str, move: bool = True) -> str:
        """Steps 1, 3, 5, 6 and 7 for an existing plan, from the main checkout."""
        done = repo.run(shell, "\n".join([
            RESOLVE, CREATE, LIST, BRING.replace("plans/backlog/sync.md", plan), MOVE if move else "", MARK,
            'echo "## Handoff Context" >> "$WT/$PLAN_REL"', COMMIT]))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("parse error", done.stderr)
        self.assertIn(plan, done.stdout.splitlines())
        return done.stdout

    def assert_main_untouched(self, repo: Repo, head: str, status: str = "") -> None:
        self.assertEqual(repo.git("rev-parse", "main"), head)
        self.assertEqual(repo.git("branch", "--show-current"), "main")
        self.assertEqual(repo.git("status", "--porcelain", "-uall"), status)

    def committed(self, repo: Repo) -> str:
        return repo.git("show", "--name-status", "--no-renames", "--format=", "origin/fix/sync")

    @each_shell({"plans/backlog/sync.md": marked("fix/old")})
    def test_a_backlog_plan_moves_on_the_branch_only(self, repo: Repo, shell: str) -> None:
        head = repo.git("rev-parse", "HEAD")
        # Both as documented and as the absolute paths older configs hold.
        absolute = {k: str(repo.main / v) for k, v in TODOS.items()}
        for config in ({"default": {"todos": TODOS}}, {"todos": absolute}):
            repo.config(config)
            self.assertIn("MODE=state-machine", self.handoff(repo, shell, "plans/backlog/sync.md"))
            self.assert_main_untouched(repo, head)
            self.assertEqual(self.committed(repo), "D\tplans/backlog/sync.md\nA\tplans/doing/sync.md")
            self.assertIn(marked("fix/old", "fix/sync"), repo.git("show", "origin/fix/sync:plans/doing/sync.md"))
            repo.git("worktree", "remove", str(repo.main / ".worktrees/sync"))
            repo.git("branch", "-qD", "fix/sync")
            repo.git("push", "-q", "origin", "--delete", "fix/sync")

    @each_shell()
    def test_a_plan_that_is_not_committed_yet_reaches_the_branch(self, repo: Repo, shell: str) -> None:
        repo.config({"default": {"todos": TODOS}})
        head = repo.git("rev-parse", "HEAD")
        repo.put("plans/backlog/new.md", marked("fix/old"))
        self.assertIn("The original is still there", self.handoff(repo, shell, "plans/backlog/new.md"))
        self.assert_main_untouched(repo, head, "?? plans/backlog/new.md")
        self.assertEqual(self.committed(repo), "A\tplans/doing/new.md")
        self.assertEqual(repo.git("show", "origin/fix/sync:plans/doing/new.md"),
                         marked("fix/old", "fix/sync") + "## Handoff Context")

    @each_shell({"plans/doing/sync.md": marked("fix/old")})
    def test_uncommitted_edits_to_a_plan_reach_the_branch(self, repo: Repo, shell: str) -> None:
        repo.config({"default": {"todos": TODOS}})
        head = repo.git("rev-parse", "HEAD")
        repo.put("plans/doing/sync.md", marked("fix/old") + "edited\n")
        self.handoff(repo, shell, "plans/doing/sync.md", move=False)
        self.assert_main_untouched(repo, head, "M plans/doing/sync.md")
        self.assertEqual(repo.git("show", "origin/fix/sync:plans/doing/sync.md"),
                         marked("fix/old", "fix/sync") + "edited\n## Handoff Context")

    @each_shell()
    def test_a_plan_that_is_a_symlink_is_not_written_to(self, repo: Repo, shell: str) -> None:
        plan, target = repo.main / "plans/backlog/sync.md", repo.box / "target.md"
        target.write_text("# Theirs\n")
        plan.parent.mkdir(parents=True)
        plan.symlink_to(target)
        repo.commit("a linked plan", push="main")
        tree, _ = repo.branch("fix/sync")
        bring = f'SRC="{repo.main}"; WT="{tree}"\n{BRING}'
        self.assertIn("HALT", repo.run(shell, bring).stdout)
        plan.unlink()
        repo.put("plans/backlog/sync.md", "# Mine\n")
        self.assertIn("HALT", repo.run(shell, bring).stdout)
        self.assertEqual(target.read_text(), "# Theirs\n")

    @each_shell()
    def test_a_plan_directory_behind_a_symlink_stops_the_handoff(self, repo: Repo, shell: str) -> None:
        (repo.box / "shared").mkdir()
        (repo.main / "plans").symlink_to(repo.box / "shared")
        repo.commit("a linked directory", push="main")
        tree, _ = repo.branch("fix/sync")
        given = f'SRC="{repo.main}"; WT="{tree}"\n{DIRS}'
        for mode in ("MODE=state-machine\n", "MODE=flat; PLANS_DIR=plans/all\n"):
            done = repo.run(shell, given + mode + LIST)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("HALT", done.stdout)

    @each_shell({"docs/solopreneur/plans/sync.md": "# Sync\n"})
    def test_directories_outside_the_repo_count_as_not_configured(self, repo: Repo, shell: str) -> None:
        repo.config({"todos": {"backlog": "/elsewhere/backlog", "doing": "../other/doing"},
                     "plans": {"dir": f"{repo.main}/../plans"}})
        head = repo.git("rev-parse", "HEAD")
        out = self.handoff(repo, shell, "docs/solopreneur/plans/sync.md", move=False)
        self.assertIn("MODE=flat\nBACKLOG=\nDOING=\nPLANS_DIR=docs/solopreneur/plans\n", out)
        self.assert_main_untouched(repo, head)
        self.assertEqual(self.committed(repo), "M\tdocs/solopreneur/plans/sync.md")

    @each_shell({"plans/backlog/sync.md": marked("fix/old")})
    def test_a_block_without_its_variables_stops(self, repo: Repo, shell: str) -> None:
        head = repo.git("rev-parse", "HEAD")
        for script in (CREATE, LIST, BRING, MOVE, MARK, COMMIT):
            for preset in ("", f"{DIRS}PLAN_REL=plans/backlog/sync.md; MODE=state-machine\n"):
                done = repo.run(shell, preset + script)
                self.assertNotEqual(done.returncode, 0, script)
                self.assertIn("set it again", done.stderr, script)
                self.assert_main_untouched(repo, head)

    @each_shell({"plans/doing/sync.md": "# Sync\n"})
    def test_no_step_goes_on_in_a_worktree_that_is_not_its_own(self, repo: Repo, shell: str) -> None:
        head = repo.git("rev-parse", "HEAD")
        repo.branch("sync")  # holds .worktrees/sync
        done = repo.run(shell, f'MAIN_REPO="{repo.main}"\n{CREATE}')
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("HALT", done.stdout)

        repo.put("plans/doing/sync.md", "# Sync\nedited\n")
        done = repo.run(shell, f'WT="{repo.main}"; PLAN_REL=plans/doing/sync.md\n{COMMIT}')
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("HALT", done.stdout)
        self.assert_main_untouched(repo, head, "M plans/doing/sync.md")


if __name__ == "__main__":
    unittest.main()
