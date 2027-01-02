"""merge-pr must not delete unmerged work or publish a state that is not true.

The shell lives in the body of SKILL.md, so these tests lift the fenced blocks
out of it and run them as the skill does: against real git repositories with a
bare `origin`, and a `gh` stub that answers from a JSON file. Every case runs in
bash and, where it is installed, in zsh, because Claude Code runs a block in the
user's own shell.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL = REPO_ROOT / "skills/solopreneur/merge-pr/SKILL.md"

GH_STUB = r'''#!/usr/bin/env python3
import json, os, subprocess, sys

args = sys.argv[1:]
with open(os.environ["CALL_LOG"], "a") as log:
    log.write(json.dumps(args) + "\n")
path = os.environ["GH_STATE"]
state = json.load(open(path))


def option(name, default=None):
    return args[args.index(name) + 1] if name in args else default


def answer(value):
    # gh prints an empty line for null, where jq prints the word.
    query = f'({option("--jq")}) | if . == null then "" else . end'
    sys.exit(subprocess.run(["jq", "-r", query], input=json.dumps(value), text=True).returncode)


kind = args[:2]
if any(part in " ".join(args) for part in state.get("fail", [])):
    sys.exit("gh stub: simulated failure")
if kind == ["pr", "list"]:
    wanted = option("--state", "open").upper()
    answer([
        pr for pr in state["prs"]
        if pr["headRefName"] == option("--head") and wanted in ("ALL", pr["state"])
    ])
elif kind == ["pr", "view"]:
    if not state["prs"]:
        sys.exit("no pull requests found")
    answer(state["prs"][0])
elif kind == ["pr", "merge"]:
    state["prs"][0].update(state.get("merge_result", {"state": "MERGED"}))
    json.dump(state, open(path, "w"))
    if "after_merge" in state:
        subprocess.run(state["after_merge"], shell=True, check=True, capture_output=True)
    sys.exit(state.get("merge_exit", 0))
elif kind == ["api", "graphql"]:
    answer({"data": {"repository": {"pullRequest": {"isMergeQueueEnabled": state.get("queue", False)}}}})
elif args[0] == "api" and "check-runs" in " ".join(args):
    print('[{"total_count":1,"check_runs":[{"status":"completed","conclusion":"success","name":"unit"}]}]')
elif args[0] == "api":
    print('{"total_count":0,"state":"pending","statuses":[]}')
'''

PLAN = """<!--
Plan-Branch: feature
-->
# Plan

Status: in progress

## Handoff Context (2026-01-01, branch: feature)

old notes

## Handoff Context (2026-01-02, branch: other)

other branch

## Handoff Context (2026-01-03, branch: feature)

- [x] finished
- [ ] left open
"""


def blocks(heading: str) -> list[str]:
    """The bash fences under a heading. Each is its own shell call, as in a real run."""
    text = SKILL.read_text(encoding="utf-8").split(f"\n{heading}", 1)[1].split("\n### ", 1)[0]
    return [
        textwrap.dedent(body)
        for _, body in re.findall(r"^( *)```bash\n(.*?)^\1```", text, re.MULTILINE | re.DOTALL)
    ]


def block(heading: str) -> str:
    (only,) = blocks(heading)
    return only


class MergePrCase:
    shell = "/bin/bash"

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="merge-pr-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "repo"
        self.origin = self.root / "acme/widgets.git"
        stubs = self.root / "bin"
        stubs.mkdir()
        (self.root / "home").mkdir()
        (stubs / "gh").write_text(GH_STUB, encoding="utf-8")
        (stubs / "sleep").write_text("#!/bin/sh\n", encoding="utf-8")
        for stub in stubs.iterdir():
            stub.chmod(0o755)
        self.gh_state = self.root / "gh.json"
        self.call_log = self.root / "calls.jsonl"
        self.env = {
            key: value for key, value in os.environ.items()
            if not key.startswith(("GIT_", "CODEX_", "CLAUDE_"))
        } | {
            "PATH": f"{stubs}:{os.environ['PATH']}",
            "HOME": str(self.root / "home"),
            "CLAUDE_CONFIG_DIR": str(self.root / "home/.claude"),
            "GH_STATE": str(self.gh_state),
            "CALL_LOG": str(self.call_log),
            "GIT_CONFIG_NOSYSTEM": "1",
            # HOME alone leaves the one under XDG_CONFIG_HOME, hooks included.
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.com",
        }
        # With a HEAD that resolves, as on GitHub: `git fetch origin ""` works there.
        self.git("init", "-q", "--bare", "-b", "main", str(self.origin), cwd=self.root)
        self.git("init", "-q", "-b", "main", str(self.repo), cwd=self.root)
        self.git("remote", "add", "origin", str(self.origin))
        self.commit("README.md", "base\n")
        self.git("push", "-q", "-u", "origin", "main")
        self.gh()

    # --- fixtures --------------------------------------------------------

    def git(self, *args: str, cwd: Path | None = None, check: bool = True) -> str:
        done = subprocess.run(
            ["git", *args], cwd=cwd or self.repo, env=self.env,
            capture_output=True, text=True, check=False,
        )
        if check and done.returncode:
            self.fail(f"git {' '.join(args)}: {done.stderr}")
        return done.stdout.strip()

    def commit(self, name: str, text: str, cwd: Path | None = None) -> str:
        target = (cwd or self.repo) / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        self.git("add", "--", name, cwd=cwd)
        self.git("commit", "-q", "-m", f"change {name}", cwd=cwd)
        return self.git("rev-parse", "HEAD", cwd=cwd)

    def worktree(self, branch: str = "feature", files: dict[str, str] | None = None) -> tuple[Path, str]:
        path = self.root / f"wt {branch}"  # a space, on purpose
        self.git("worktree", "add", "-q", "-b", branch, str(path))
        for name, text in (files or {"work.txt": "done\n"}).items():
            head = self.commit(name, text, cwd=path)
        self.git("push", "-q", "-u", "origin", branch, cwd=path)
        return path, head

    def gh(self, *prs: tuple[int, str, str, str], head_repo: str = "acme/widgets", base: str = "main", **extra: object) -> None:
        keys = ("number", "state", "headRefName", "headRefOid")
        owner, _, name = head_repo.partition("/")
        rest = {"headRepositoryOwner": {"login": owner}, "headRepository": {"name": name} if name else None, "baseRefName": base}
        self.gh_state.write_text(json.dumps({"prs": [dict(zip(keys, pr)) | rest for pr in prs], **extra}))

    def push_to_remote(self, branch: str = "feature") -> str:
        """A commit by somebody else, straight onto the remote branch."""
        clone = self.root / f"someone-{branch}"
        self.git("clone", "-q", "-b", branch, str(self.origin), str(clone), cwd=self.root)
        head = self.commit("theirs.txt", "theirs\n", cwd=clone)
        self.git("push", "-q", "origin", branch, cwd=clone)
        return head

    def run_shell(self, script: str, cwd: Path, **variables: str) -> subprocess.CompletedProcess[str]:
        prelude = "".join(f"{key}='{value}'\n" for key, value in variables.items())
        script = script.replace("${CLAUDE_SKILL_DIR}", str(SKILL.parent))
        return subprocess.run(
            [self.shell, "-c", prelude + script], cwd=cwd, env=self.env,
            capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL,
        )

    def race_git(self, subcommand: str, then: str, before: bool = False) -> None:
        """Run `then` once, next to git's first `subcommand` (a regex): a concurrent session."""
        real = shutil.which("git")
        wrapper = self.root / "bin/git"
        shutil.rmtree(self.root / "fired", ignore_errors=True)
        race = (
            f"if grep -qE ' {subcommand} ' <<<\" $* \" && mkdir '{self.root}/fired' 2>/dev/null; then\n"
            f'  {then.replace("git ", real + " ", 1)} >/dev/null 2>&1\nfi\n'
        )
        wrapper.unlink(missing_ok=True)
        wrapper.write_text(
            "#!/bin/bash\n" + (race if before else "") + f'"{real}" "$@"; rc=$?\n' + ("" if before else race) + "exit $rc\n"
        )
        wrapper.chmod(0o755)

    def remote_head(self, branch: str = "feature") -> str:
        return self.git("rev-parse", "--verify", "-q", f"refs/heads/{branch}", cwd=self.origin, check=False)

    def local_head(self, branch: str = "feature") -> str:
        return self.git("rev-parse", "--verify", "-q", f"refs/heads/{branch}", check=False)

    def calls(self, *prefix: str) -> list[list[str]]:
        if not self.call_log.exists():
            return []
        lines = [json.loads(line) for line in self.call_log.read_text().splitlines()]
        return [call for call in lines if tuple(call[: len(prefix)]) == prefix]

    # --- Step 0: stale-worktree cleanup ----------------------------------

    def cleanup_run(self) -> subprocess.CompletedProcess[str]:
        result = self.run_shell(block("### Step 0:"), self.repo)
        self.assertIn("=== Step 0 complete ===", result.stdout, result.stderr)
        return result

    def assert_kept(self, path: Path, head: str, result: subprocess.CompletedProcess[str]) -> None:
        self.assertTrue(path.is_dir(), result.stdout)
        self.assertEqual(self.local_head(), head)
        self.assertTrue(self.remote_head(), "the remote branch was deleted")

    def test_cleanup_removes_a_worktree_whose_tip_is_the_merged_head(self) -> None:
        path, head = self.worktree()
        # A project's pre-push hook is about the remote, not about the local branch.
        hook = self.repo / ".git/hooks/pre-push"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text('#!/bin/sh\n[ "$1" != . ]\n')
        hook.chmod(0o755)
        self.gh((7, "MERGED", "feature", head))
        result = self.cleanup_run()
        self.assertFalse(path.exists(), result.stdout + result.stderr)
        self.assertEqual(self.local_head(), "")
        self.assertEqual(self.remote_head(), "")
        self.assertEqual(self.git("config", "--get-regexp", r"^branch\.feature\.", check=False), "")

    def test_cleanup_finds_the_merged_pr_among_older_ones_of_the_same_name(self) -> None:
        path, head = self.worktree()
        self.gh((9, "CLOSED", "feature", "b" * 40), (8, "MERGED", "feature", "a" * 40), (7, "MERGED", "feature", head))
        self.cleanup_run()
        self.assertFalse(path.exists())

    def test_cleanup_handles_every_worktree_in_one_run(self) -> None:
        kept, kept_head = self.worktree("aaa")
        gone, gone_head = self.worktree("zzz")
        (kept / "notes.txt").write_text("unsaved\n")
        self.gh((1, "MERGED", "aaa", kept_head), (2, "MERGED", "zzz", gone_head))
        self.cleanup_run()
        self.assertTrue((kept / "notes.txt").exists())
        self.assertFalse(gone.exists())

    def test_cleanup_keeps_uncommitted_and_untracked_files(self) -> None:
        for branch, name in (("edited", "work.txt"), ("untracked", "new/notes.txt")):
            with self.subTest(file=name):
                path, head = self.worktree(branch)
                (path / name).parent.mkdir(exist_ok=True)
                (path / name).write_text("unsaved\n")
                # A user's own setting must not hide the untracked file.
                self.git("config", "status.showUntrackedFiles", "no")
                self.gh((7, "MERGED", branch, head))
                result = self.cleanup_run()
                self.assertTrue((path / name).exists(), result.stdout)
                self.assertEqual(self.local_head(branch), head)
                self.assertEqual(self.remote_head(branch), head)
                self.assertIn(f"Kept {path}", result.stdout)

    def test_cleanup_keeps_commits_made_after_the_merge(self) -> None:
        path, merged = self.worktree()
        later = self.commit("later.txt", "later\n", cwd=path)
        self.gh((7, "MERGED", "feature", merged))
        result = self.cleanup_run()
        self.assert_kept(path, later, result)
        self.assertIn(f"Kept {path}", result.stdout)

    def test_cleanup_keeps_everything_when_a_pr_is_open_or_the_query_fails(self) -> None:
        path, head = self.worktree()
        self.gh((8, "OPEN", "feature", head), (7, "MERGED", "feature", head))
        self.assert_kept(path, head, self.cleanup_run())

        self.gh((7, "MERGED", "feature", head), fail=["--state open", "--state all"])
        result = self.cleanup_run()
        self.assert_kept(path, head, result)
        self.assertIn(f"Kept {path}", result.stdout)

    def test_cleanup_reads_a_prs_state_not_its_repositorys_name(self) -> None:
        path, head = self.worktree()
        self.gh((7, "CLOSED", "feature", head), head_repo="acme/MERGED-tools")
        self.assertNotIn("Kept", self.cleanup_run().stdout)
        self.assertTrue(path.is_dir())

        self.gh((7, "MERGED", "feature", head), head_repo="acme/OPEN-tools")
        self.cleanup_run()
        self.assertFalse(path.exists())

    def test_cleanup_never_removes_the_worktree_it_runs_in(self) -> None:
        path, head = self.worktree()
        self.gh((7, "MERGED", "feature", head))
        self.assert_kept(path, head, self.run_shell(block("### Step 0:"), path))

    def test_cleanup_keeps_a_worktree_with_another_one_inside(self) -> None:
        path, head = self.worktree()
        (self.repo / ".git/info/exclude").write_text(".worktrees/\n")
        child = path / ".worktrees/child"
        self.git("worktree", "add", "-q", "-b", "child", str(child), cwd=path)
        (child / "notes.txt").write_text("unsaved\n")
        self.gh((7, "MERGED", "feature", head))
        result = self.cleanup_run()
        self.assertTrue((child / "notes.txt").exists(), result.stdout)
        self.assert_kept(path, head, result)
        self.assertIn(f"Kept {path}", result.stdout)

    def test_cleanup_never_touches_a_local_branch_that_is_in_use_or_moved(self) -> None:
        main = self.git("rev-parse", "main")
        for case in ("checked-out-twice", "checked-out-late", "moved-late"):
            with self.subTest(case=case):
                path, head = self.worktree(case)
                second = self.root / f"second {case}"
                reflog = self.git("reflog", "show", "--format=%H", case)
                if case == "checked-out-twice":
                    self.git("worktree", "add", "-q", "--force", str(second), case)
                    (second / "notes.txt").write_text("unsaved\n")
                else:
                    action = f"worktree add '{second}' {case}" if case == "checked-out-late" else f"update-ref refs/heads/{case} {main}"
                    self.race_git("(push --quiet|update-ref -d)", f"git -C '{self.repo}' {action}", before=True)
                self.gh((7, "MERGED", case, head))
                result = self.cleanup_run()
                (self.root / "bin/git").unlink(missing_ok=True)
                self.assertFalse(path.exists(), result.stdout)
                self.assertEqual(self.local_head(case), main if case == "moved-late" else head)
                self.assertEqual(self.remote_head(case), head)
                self.assertIn(f"Kept branch {case}", result.stdout)
                # Deleting the branch and putting it back would have lost this.
                self.assertTrue(reflog)
                self.assertTrue(self.git("reflog", "show", "--format=%H", case).endswith(reflog))
                if case != "moved-late":
                    self.assertEqual(self.git("rev-parse", "HEAD", cwd=second), head)

    def test_a_remote_that_moves_after_it_was_read_survives(self) -> None:
        for step in ("cleanup", "merge"):
            with self.subTest(step=step):
                path, head = self.worktree(step)
                theirs = self.push_to_remote(step)
                self.git("update-ref", f"refs/heads/{step}", head, cwd=self.origin)
                self.gh((42, "MERGED" if step == "cleanup" else "OPEN", step, head))
                self.race_git("ls-remote", f"git -C '{self.origin}' update-ref refs/heads/{step} {theirs}")
                self.cleanup_run() if step == "cleanup" else self.merge(path, head)
                (self.root / "bin/git").unlink()
                self.assertEqual(self.remote_head(step), theirs)

    def assert_every_step_writes_to_origin(self, head_repo: str = "acme/widgets") -> dict[str, str]:
        """Run each step that pushes to origin on a branch named after it; returns the old heads."""
        self.configure()
        heads = {}
        for step in ("cleanup", "merge", "plan"):
            with self.subTest(step=step):
                path, head = self.worktree(step, files={"todos/doing/plan.md": PLAN.replace("feature", step)})
                heads[step] = head
                self.gh((42, "MERGED" if step == "cleanup" else "OPEN", step, head), head_repo=head_repo)
                expected = ""
                if step == "cleanup":
                    self.cleanup_run()
                elif step == "merge":
                    self.merge(path, head)
                else:
                    result, expected = self.consolidate(path, expect=head)
                    self.assertTrue(expected, result.stdout)
                self.assertEqual(self.remote_head(step), expected)
        return heads

    def test_only_the_push_url_that_was_checked_is_written_to(self) -> None:
        mirror = self.root / "acme/mirror.git"
        self.git("init", "-q", "--bare", str(mirror), cwd=self.root)
        for url in (self.origin, mirror):
            self.git("remote", "set-url", "--add", "--push", "origin", str(url))
        for step, head in self.assert_every_step_writes_to_origin().items():
            self.assertEqual(self.git("rev-parse", f"refs/heads/{step}", cwd=mirror), head)

    def test_a_repository_is_the_same_one_in_any_case(self) -> None:
        self.origin = self.origin.rename(self.root / "Widgets.git").rename(self.root / "acme/Widgets.git")
        self.git("remote", "set-url", "origin", str(self.origin))
        self.assert_every_step_writes_to_origin(head_repo="ACME/widgets")

    def test_origin_is_left_alone_when_the_pr_branch_lives_elsewhere(self) -> None:
        # origin has a branch of the same name at the same commit; it is not the PR's.
        # A fork, an upstream that is not origin, a name origin's only ends in, a deleted fork.
        for at, head_repo in enumerate(("someone/widgets", "acme/upstream", "me/widgets", "acme")):
            for step in ("cleanup", "merge"):
                with self.subTest(step=step, head_repo=head_repo):
                    branch = f"{step}-{at}"
                    path, head = self.worktree(branch)
                    self.gh((42, "MERGED" if step == "cleanup" else "OPEN", branch, head), head_repo=head_repo)
                    result = self.cleanup_run() if step == "cleanup" else self.merge(path, head)
                    self.assertEqual(self.remote_head(branch), head, result.stdout)
                    self.assertIn("another repository", result.stdout)
                    self.assertEqual(path.exists(), step == "merge")

    def test_cleanup_touches_no_branch_when_the_worktree_cannot_be_removed(self) -> None:
        path, head = self.worktree()
        self.git("worktree", "lock", str(path))
        self.gh((7, "MERGED", "feature", head))
        result = self.cleanup_run()
        self.assert_kept(path, head, result)
        self.assertIn(f"Kept {path}", result.stdout)

    def test_cleanup_keeps_a_remote_branch_that_moved(self) -> None:
        path, head = self.worktree()
        theirs = self.push_to_remote()
        self.gh((7, "MERGED", "feature", head))
        result = self.cleanup_run()
        self.assertFalse(path.exists(), result.stdout)
        self.assertEqual(self.remote_head(), theirs)

    def test_the_skill_never_forces_a_removal(self) -> None:
        text = SKILL.read_text(encoding="utf-8")
        for forced in ("worktree remove --force", "branch -D", "push origin --delete"):
            self.assertNotIn(forced, text)

    # --- expect-head preflight -------------------------------------------

    def preflight(self, expected: str) -> subprocess.CompletedProcess[str]:
        script = block("### Preflight")
        self.assertIn('EXPECT_HEAD=""', script)
        return self.run_shell(script.replace('EXPECT_HEAD=""', f'EXPECT_HEAD="{expected}"'), self.repo)

    def test_expect_head_is_checked_before_anything_changes(self) -> None:
        text = SKILL.read_text(encoding="utf-8")
        self.assertLess(text.index("\n### Preflight"), text.index("\n### Step 0:"))

        head = "a" * 40
        self.gh((42, "OPEN", "feature", head))
        self.assertEqual(self.preflight("").returncode, 0)
        result = self.preflight(head)
        self.assertEqual(result.returncode, 0)
        # Codex skips Step 3, so this is the only place it can get PLAN_COMMIT from.
        self.assertEqual(result.stdout, f"EXPECT_HEAD={head}\nPLAN_COMMIT=\n")
        for wrong in ("b" * 40, head[:12], "HEAD", head + "a"):
            with self.subTest(expected=wrong):
                result = self.preflight(wrong)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("nothing was changed", result.stdout)

        # Nothing pins the commit that a merge queue, or the auto-merge gh turns on there, lands.
        for answer in ({"queue": True}, {"queue": None}, {"fail": ["api graphql"]}):
            with self.subTest(merge_queue=answer):
                self.gh((42, "OPEN", "feature", head), **answer)
                self.assertEqual(self.preflight("").returncode, 0)
                result = self.preflight(head)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("nothing was changed", result.stdout)
        self.assertIn("pr=42", self.calls("api", "graphql")[-1])

        self.gh((42, "MERGED", "feature", head))
        self.assertNotEqual(self.preflight(head).returncode, 0)
        self.gh(fail=["pr view"])
        self.assertNotEqual(self.preflight(head).returncode, 0)

    def test_step_1_does_not_take_a_merged_pr_for_an_open_one(self) -> None:
        self.gh((42, "MERGED", "feature", "a" * 40))
        result = self.run_shell(block("### Step 1:"), self.repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Ready to merge", result.stdout)
        self.assertIn("42 MERGED", result.stdout)

        self.gh((42, "OPEN", "feature", "a" * 40))
        result = self.run_shell(block("### Step 1:"), self.repo)
        self.assertIn("PR=#42", result.stdout)

    # --- Step 3: plan consolidation --------------------------------------

    def configure(self, **dirs: str) -> None:
        home = self.root / "home/.claude"
        home.mkdir(exist_ok=True)
        todos = {"backlog": "todos/backlog", "doing": "todos/doing", "done": "todos/done"} | dirs
        (home / "solopreneur.json").write_text(json.dumps({"default": {"todos": todos, "plans": {"dir": "docs/plans"}}}))

    def plan_worktree(self) -> tuple[Path, str]:
        self.configure()
        path, head = self.worktree(files={"todos/doing/plan.md": PLAN, "work.txt": "done\n"})
        self.gh((42, "OPEN", "feature", head))
        return path, head

    def consolidate(self, path: Path, expect: str = "", pr: str = "42") -> tuple[subprocess.CompletedProcess[str], str]:
        """Step 3 block by block, handing on only what each block printed."""
        carried = {"PR_NUMBER": pr, "EXPECT_HEAD": expect}
        for script in blocks("### Step 3:"):
            result = self.run_shell(script, path, **carried)
            if result.returncode:
                break
            carried |= re.findall(r"^([A-Z_]+)=(.*)$", result.stdout, re.MULTILINE)
        return result, carried.get("PLAN_COMMIT", "")

    def test_a_branch_never_says_merged_before_the_merge(self) -> None:
        path, head = self.plan_worktree()
        result, commit = self.consolidate(path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("parse error", result.stderr)
        self.assertEqual(self.remote_head(), commit)

        plan = self.git("show", f"{commit}:todos/done/plan.md", cwd=path)
        self.assertNotIn("merged", plan)
        self.assertIn("Status: lands with PR #42", plan)
        self.assertIn("## Final Progress (PR #42, branch: feature)\n\n- [x] finished\n- [ ] left open", plan)
        self.assertIn("## Handoff Context (2026-01-02, branch: other)", plan)
        self.assertNotIn("old notes", plan)

    def test_consolidation_is_one_commit_on_top_of_the_head_it_found(self) -> None:
        path, head = self.plan_worktree()
        (path / "staged.txt").write_text("not part of the plan\n")
        self.git("add", "staged.txt", cwd=path)
        result, commit = self.consolidate(path, expect=head)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.git("rev-parse", f"{commit}^@", cwd=path), head)
        self.assertEqual(
            self.git("diff", "--no-renames", "--name-only", head, commit, cwd=path).split(),
            ["todos/doing/plan.md", "todos/done/plan.md"],
        )

        self.gh((42, "OPEN", "feature", commit))
        result, again = self.consolidate(path)
        self.assertEqual((result.returncode, again), (0, ""), result.stdout + result.stderr)
        self.assertEqual(self.remote_head(), commit)

    def test_a_handoff_added_after_a_stop_replaces_the_earlier_section(self) -> None:
        path, _ = self.plan_worktree()
        self.consolidate(path)
        plan = path / "todos/done/plan.md"
        self.commit("todos/done/plan.md", plan.read_text() + "\n## Handoff Context (2026-01-09, branch: feature)\n\nnewest\n", cwd=path)
        result, commit = self.consolidate(path)
        self.assertTrue(commit, result.stdout + result.stderr)
        text = plan.read_text()
        self.assertEqual(text.count("## Final Progress"), 1)
        self.assertIn("## Final Progress (PR #42, branch: feature)\n\nnewest", text)
        self.assertNotIn("left open", text)

        # The next PR of this branch leaves the record of this one alone.
        self.commit("todos/done/plan.md", text + "\n## Handoff Context (2026-01-10, branch: feature)\n\nround two\n", cwd=path)
        self.consolidate(path, pr="43")
        text = plan.read_text()
        self.assertIn("## Final Progress (PR #42, branch: feature)\n\nnewest", text)
        self.assertIn("## Final Progress (PR #43, branch: feature)\n\nround two", text)

    def test_only_this_branchs_own_plan_is_touched(self) -> None:
        self.configure()
        # Two records of earlier PRs under this branch name, and a longer name.
        self.commit("todos/done/a-old.md", PLAN)
        self.commit("docs/plans/a-old.md", PLAN.replace("in progress", "lands with PR #7"))
        other = PLAN.replace("Plan-Branch: feature", "Plan-Branch: feature-two")
        self.commit("todos/doing/a-other.md", other)
        self.commit("todos/doing/b-other.md", other.replace("\n", "\r\n"))
        self.git("push", "-q", "origin", "main")
        path, head = self.worktree()
        self.gh((42, "OPEN", "feature", head))
        result, commit = self.consolidate(path)
        self.assertEqual((result.returncode, commit), (0, ""), result.stdout + result.stderr)
        self.assertEqual(self.local_head(), head)
        self.assertEqual(self.git("status", "--porcelain", cwd=path), "")

        # Found with Windows line endings too.
        head = self.commit("todos/doing/plan.md", PLAN.replace("\n", "\r\n"), cwd=path)
        result, commit = self.consolidate(path)
        self.assertEqual(
            self.git("diff", "--no-renames", "--name-only", head, commit, cwd=path).split(),
            ["todos/doing/plan.md", "todos/done/plan.md"],
        )

    def test_an_earlier_prs_plan_is_told_by_this_prs_own_base(self) -> None:
        self.configure()
        self.git("checkout", "-q", "-b", "release")
        self.commit("todos/done/a-old.md", PLAN)
        self.git("commit", "-q", "--amend", "-m", "docs(handoff): context for feature")
        self.git("push", "-q", "origin", "release", "release:never-fetched")
        self.git("update-ref", "-d", "refs/remotes/origin/never-fetched")
        # As in a single-branch clone, where a plain fetch does not bring it.
        self.git("config", "remote.origin.fetch", "+refs/heads/feature:refs/remotes/origin/feature")
        path, head = self.worktree()
        for base, tracking, goes_on in (
            ("release", "release", True), ("release", "main", True), ("never-fetched", "", True),
            # Without a refresh, a tracking ref that happens to be there proves nothing.
            ("not-on-origin", "release", False), ("", "", False),
        ):
            with self.subTest(base=base, tracking_ref_at=tracking):
                self.git("reset", "-q", "--hard", head, cwd=path)
                if tracking:
                    self.git("update-ref", f"refs/remotes/origin/{base}", tracking)
                self.gh((42, "OPEN", "feature", head), base=base)
                result, commit = self.consolidate(path)
                self.assertEqual((result.returncode == 0, commit), (goes_on, ""), result.stdout + result.stderr)
                self.assertEqual(self.local_head(), head)
                self.assertEqual(self.git("status", "--porcelain", cwd=path), "")

        # This PR's own handoff commit still finds a plan that has no marker.
        self.commit("todos/doing/plan.md", PLAN.replace("Plan-Branch: feature", ""), cwd=path)
        self.git("commit", "-q", "--amend", "-m", "docs(handoff): context for feature", cwd=path)
        self.gh((42, "OPEN", "feature", self.local_head()), base="release")
        result, commit = self.consolidate(path)
        self.assertTrue(commit, result.stdout + result.stderr)
        self.assertIn("todos/done/plan.md", self.git("show", "--name-only", "--format=", commit, cwd=path))

    def test_consolidation_stops_before_writing_on_an_unreviewed_base(self) -> None:
        path, head = self.plan_worktree()
        extra = self.commit("unreviewed.txt", "x\n", cwd=path)
        result, _ = self.consolidate(path, expect=head)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.local_head(), extra)
        self.assertEqual(self.remote_head(), head)
        self.assertEqual(self.git("status", "--porcelain", cwd=path), "")

    def test_consolidation_stops_on_an_unsaved_plan_edit(self) -> None:
        path, head = self.plan_worktree()
        plan = path / "todos/doing/plan.md"
        plan.write_text(PLAN + "\nunsaved\n")
        for expect in ("", head):
            with self.subTest(expect=expect):
                result, _ = self.consolidate(path, expect=expect)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.local_head(), head)
                self.assertEqual(plan.read_text(), PLAN + "\nunsaved\n")

    def test_consolidation_stops_before_writing_when_the_plan_cannot_move(self) -> None:
        path, head = self.plan_worktree()
        self.configure(done=str(self.root / "elsewhere"))
        result, _ = self.consolidate(path)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.local_head(), head)
        self.assertEqual(self.git("status", "--porcelain", cwd=path), "")

    def test_a_plan_commit_that_could_not_be_pushed_waits_for_the_user(self) -> None:
        path, head = self.plan_worktree()
        for reason in ("unreachable remote", "no upstream"):
            with self.subTest(reason=reason):
                self.git("reset", "-q", "--hard", head, cwd=path)
                if reason == "no upstream":
                    self.git("branch", "--unset-upstream", "feature")
                else:
                    self.git("remote", "set-url", "--push", "origin", str(self.root / "missing.git"))
                result, _ = self.consolidate(path)
                commit = self.local_head()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(commit, result.stdout)
                self.assertEqual(self.git("rev-parse", f"{commit}^@", cwd=path), head)
                self.assertEqual(self.git("status", "--porcelain", cwd=path), "")

                # Whatever else is unpushed would go out with it, so a re-run does not push.
                # That another remote has the commit does not put it in the PR.
                self.git("update-ref", "refs/remotes/backup/feature", commit)
                self.git("remote", "set-url", "--push", "origin", str(self.origin))
                result, _ = self.consolidate(path)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual((self.remote_head(), self.local_head()), (head, commit))

        self.git("push", "-q", "origin", "feature", cwd=path)
        theirs = self.push_to_remote()
        self.assertNotEqual(self.git("cat-file", "-t", theirs, check=False), "commit")
        for pr_head, fail, goes_on in (
            (commit, [], True), (theirs, [], True), ("d" * 40, [], False), ("", [], False), (commit, ["headRefOid"], False),
        ):
            with self.subTest(pr_head=pr_head, fail=fail):
                self.gh((42, "OPEN", "feature", pr_head), fail=fail)
                result, again = self.consolidate(path)
                self.assertEqual((result.returncode == 0, again), (goes_on, ""), result.stdout + result.stderr)
                self.assertEqual((self.remote_head(), self.local_head()), (theirs, commit))

    def test_the_plan_push_does_not_undo_a_rewind_under_expect_head(self) -> None:
        path, head = self.plan_worktree()
        rewound = self.git("rev-parse", "HEAD^", cwd=path)
        self.git("config", "push.default", "upstream")
        # The tracking ref says "feature", "feature" and "pr/third" for these.
        for remote_name, tracking in (("feature", ""), ("their-name", ""), ("third", "pr/")):
            with self.subTest(remote_branch=remote_name, tracking=tracking):
                self.git("config", "remote.origin.fetch", f"+refs/heads/*:refs/remotes/origin/{tracking}*")
                self.git("reset", "-q", "--hard", head, cwd=path)
                self.git("push", "-q", "-u", "origin", f"feature:{remote_name}", cwd=path)
                self.gh((42, "OPEN", remote_name, head))
                self.race_git("commit", f"git -C '{self.origin}' update-ref refs/heads/{remote_name} {rewound}")
                result, _ = self.consolidate(path, expect=head)
                (self.root / "bin/git").unlink()
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.remote_head(remote_name), rewound)
                self.assertIn(self.local_head(), result.stdout)

    def test_the_plan_push_publishes_no_other_commit_under_expect_head(self) -> None:
        path, head = self.plan_worktree()
        theirs = f"git -C '{path}' commit -q --allow-empty -m theirs"
        for when, subcommand in (
            ("before our commit", "diff --quiet .*"), ("right after it", "commit"), ("before the push", r"rev-parse .*\^@"),
        ):
            with self.subTest(they_commit=when):
                self.git("reset", "-q", "--hard", head, cwd=path)
                self.race_git(subcommand, theirs)
                result, commit = self.consolidate(path, expect=head)
                (self.root / "bin/git").unlink()
                self.assertIn("theirs", self.git("log", "--format=%s", f"{head}..HEAD", cwd=path).split("\n"))
                if when == "before the push":
                    self.assertEqual((result.returncode, self.remote_head()), (0, commit), result.stdout + result.stderr)
                    self.assertEqual(self.git("rev-parse", f"{commit}^@", cwd=path), head)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("another session committed", result.stdout)
                    self.assertEqual(self.remote_head(), head)

    def test_the_plan_goes_to_origin_only_if_the_pr_branch_lives_there_under_expect_head(self) -> None:
        # origin has a branch of the same name at the same commit every time.
        path, head = self.plan_worktree()
        for head_repo, fail in (("someone/widgets", []), ("acme", []), ("acme/widgets", ["headRefName"])):
            with self.subTest(head_repo=head_repo, fail=fail):
                self.git("reset", "-q", "--hard", head, cwd=path)
                self.gh((42, "OPEN", "feature", head), head_repo=head_repo, fail=fail)
                result, _ = self.consolidate(path, expect=head)
                commit = self.local_head()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("not on origin", result.stdout)
                self.assertIn(f"expect-head {commit}", result.stdout)
                self.assertEqual(self.remote_head(), head)

        # The user has pushed it to the fork by hand.
        self.gh((42, "OPEN", "feature", commit), head_repo="someone/widgets")
        result, again = self.consolidate(path, expect=commit)
        self.assertEqual((result.returncode, again), (0, ""), result.stdout + result.stderr)
        self.assertEqual(self.remote_head(), head)

    def test_consolidation_refuses_to_overwrite_a_finished_plan(self) -> None:
        path, _ = self.plan_worktree()
        head = self.commit("todos/done/plan.md", "another plan\n", cwd=path)
        result, _ = self.consolidate(path)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.local_head(), head)
        self.assertEqual(self.git("status", "--porcelain", cwd=path), "")

    def test_a_plan_outside_the_repository_is_updated_but_not_committed(self) -> None:
        outside = self.root / "vault"
        outside.mkdir()
        plan = outside / "plan.md"
        plan.write_text(PLAN)
        path, head = self.worktree()
        self.gh((42, "OPEN", "feature", head))
        self.configure(doing=str(outside))

        def run() -> str:
            result, commit = self.consolidate(path)
            self.assertEqual((result.returncode, commit), (0, ""), result.stdout + result.stderr)
            self.assertEqual(self.local_head(), head)
            return plan.read_text()

        first = run()
        self.assertIn("Status: lands with PR #42", first)
        self.assertEqual(run(), first)

        # Still this PR's plan on a later run, with Windows line endings as well.
        later = first + "\n## Handoff Context (2026-01-09, branch: feature)\n\nnewest\n"
        plan.write_bytes(later.replace("\n", "\r\n").encode())
        self.assertIn("## Final Progress (PR #42, branch: feature)\n\nnewest", run())

    def test_an_earlier_prs_plan_outside_the_repository_is_left_alone(self) -> None:
        outside = self.root / "vault"
        outside.mkdir()
        plan = outside / "plan.md"
        path, head = self.worktree()
        self.gh((42, "OPEN", "feature", head))
        for folder in ("doing", "done"):
            self.configure(**{folder: str(outside)})
            for status in ("lands with PR #4", "lands with PR #421", "merged 2026-01-01"):
                with self.subTest(folder=folder, status=status):
                    record = PLAN.replace("in progress", status)
                    plan.write_text(record)
                    result, commit = self.consolidate(path)
                    self.assertEqual((result.returncode, commit), (0, ""), result.stdout + result.stderr)
                    self.assertEqual(plan.read_text(), record)

        # Without such a status nothing says it is another PR's, wherever it lies.
        plan.write_text(PLAN)
        self.assertEqual(self.consolidate(path)[0].returncode, 0)
        self.assertIn("Status: lands with PR #42", plan.read_text())

    def test_no_plan_and_no_config_is_not_an_error(self) -> None:
        path, head = self.worktree()
        self.gh((42, "OPEN", "feature", head), base="never-fetched")
        result, commit = self.consolidate(path)
        self.assertEqual((result.returncode, commit), (0, ""), result.stderr)
        self.assertEqual(self.local_head(), head)

    # --- Steps 4 and 5: gate and merge -----------------------------------

    def gated_head(self, path: Path, **variables: str) -> str:
        values = {"PR_NUMBER": "42", "EXPECT_HEAD": "", "PLAN_COMMIT": ""}
        result = self.run_shell(block("### Step 4:"), path, **values | variables)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return re.search(r"head SHA: (.*)", result.stdout)[1]

    def merge(self, path: Path, head: str, **variables: str) -> subprocess.CompletedProcess[str]:
        values = {"PR_NUMBER": "42", "HEAD_SHA": head, "EXPECT_HEAD": "", "PLAN_COMMIT": ""}
        return self.run_shell(block("### Step 5:"), path, **values | variables)

    def test_the_gate_pins_our_own_commit_then_the_expected_one(self) -> None:
        path, _ = self.worktree()
        self.gh((42, "OPEN", "feature", "c" * 40))
        self.assertEqual(self.gated_head(path), "c" * 40)
        self.assertEqual(self.gated_head(path, EXPECT_HEAD="a" * 40), "a" * 40)
        self.assertEqual(self.gated_head(path, EXPECT_HEAD="a" * 40, PLAN_COMMIT="b" * 40), "b" * 40)

    def test_a_merge_that_landed_is_a_success_whatever_gh_exits_with(self) -> None:
        path, head = self.worktree()
        self.gh((42, "OPEN", "feature", head), merge_exit=1)
        result = self.merge(path, head)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.remote_head(), "")
        self.assertIn("Remote branch: deleted", result.stdout)
        self.assertTrue(path.is_dir())
        self.assertEqual(
            self.calls("pr", "merge"),
            [["pr", "merge", "42", "--squash", "--match-head-commit", head]],
        )

    def test_a_merge_that_did_not_land_is_a_failure_and_deletes_nothing(self) -> None:
        path, head = self.worktree()
        outcomes = {
            "still open": {"merge_result": {"state": "OPEN"}},
            "merged at another head": {"merge_result": {"state": "MERGED", "headRefOid": "d" * 40}},
        }
        for name, outcome in outcomes.items():
            with self.subTest(outcome=name):
                self.gh((42, "OPEN", "feature", head), **outcome)
                self.assertNotEqual(self.merge(path, head).returncode, 0)
                self.assertEqual(self.remote_head(), head)

    def test_an_unreadable_outcome_is_not_called_a_failed_merge(self) -> None:
        path, head = self.worktree()
        self.gh((42, "OPEN", "feature", head), after_merge=f"rm '{self.gh_state}'")
        result = self.merge(path, head)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unknown", result.stdout)
        self.assertEqual(self.remote_head(), head)

    def test_the_remote_branch_is_deleted_only_at_the_merged_commit(self) -> None:
        path, head = self.worktree()
        self.gh((42, "OPEN", "feature", head))
        theirs = self.push_to_remote()
        result = self.merge(path, head)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.remote_head(), theirs)
        self.assertIn("Remote branch: kept", result.stdout)

    def test_the_remote_branch_goes_by_the_prs_name_for_it(self) -> None:
        path, head = self.worktree()
        self.git("push", "-q", "origin", f"{head}:refs/heads/their-name")
        unrelated = self.push_to_remote()
        self.gh((42, "OPEN", "their-name", head))
        result = self.merge(path, head)
        self.assertEqual((self.remote_head("their-name"), self.remote_head()), ("", unrelated), result.stdout)

    def test_a_remote_branch_github_already_deleted_is_not_debt(self) -> None:
        path, head = self.worktree()
        self.gh((42, "OPEN", "feature", head), after_merge=f"git -C '{self.origin}' update-ref -d refs/heads/feature")
        result = self.merge(path, head)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Remote branch: already deleted", result.stdout)

    def test_expect_head_allows_only_itself_or_our_commit_on_top(self) -> None:
        path, head = self.plan_worktree()
        _, commit = self.consolidate(path, expect=head)
        foreign = self.commit("foreign.txt", "x\n", cwd=path)
        cases = {
            "the expected head": (head, "", True),
            "our commit on top of it": (commit, commit, True),
            "a commit that is not ours": (commit, "", False),
            "our commit with another in between": (foreign, foreign, False),
        }
        for name, (merged, plan_commit, allowed) in cases.items():
            with self.subTest(case=name):
                self.call_log.unlink(missing_ok=True)
                self.gh((42, "OPEN", "feature", merged))
                result = self.merge(path, merged, EXPECT_HEAD=head, PLAN_COMMIT=plan_commit)
                self.assertEqual(result.returncode == 0, allowed, result.stdout + result.stderr)
                self.assertEqual(bool(self.calls("pr", "merge")), allowed)

    def test_a_block_that_lost_expect_head_stops(self) -> None:
        path, head = self.worktree()
        self.gh((42, "OPEN", "feature", head))
        for step in ("### Step 4:", "### Step 5:"):
            with self.subTest(step=step):
                result = self.run_shell(block(step), path, PR_NUMBER="42", HEAD_SHA=head, PLAN_COMMIT="")
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.calls("pr", "merge"), [])


class MergePrBashTests(MergePrCase, unittest.TestCase):
    pass


@unittest.skipUnless(shutil.which("zsh"), "zsh is not installed")
class MergePrZshTests(MergePrCase, unittest.TestCase):
    shell = shutil.which("zsh") or ""


if __name__ == "__main__":
    unittest.main()
