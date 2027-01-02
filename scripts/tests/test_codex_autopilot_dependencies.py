"""Static safety contract for the Codex Autopilot dependency seams."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]


class CodexAutopilotDependencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.autopilot = (
            REPO_ROOT / "skills/solopreneur/autopilot/SKILL.md"
        ).read_text(encoding="utf-8")
        cls.autopilot_template = (
            REPO_ROOT
            / "skills/solopreneur/autopilot/references/pr-subagent-template.md"
        ).read_text(encoding="utf-8")

    def autopilot_preflight(self) -> str:
        heading_at = self.autopilot.index("#### Codex V1")
        block_at = self.autopilot.index("```bash\n", heading_at) + len("```bash\n")
        return self.autopilot[block_at : self.autopilot.index("\n```", block_at)]

    def test_codex_profiles_fail_closed_without_pre_merge_mutation(self) -> None:
        plan_review = (
            REPO_ROOT / "skills/solopreneur/plan-review/SKILL.md"
        ).read_text(encoding="utf-8")

        self.assertIn("**Either host, `internal`:**", plan_review)
        self.assertIn("never run Stage 3, R3, or R4", plan_review)
        self.assertIn("never modify the reviewed document", plan_review)
        self.assertIn("Stage 3 uses Claude CLI (Path C)", plan_review)
        self.assertIn("user adjudication and approved write-back", plan_review)
        self.assertNotIn("Codex V1 supports only", plan_review)
        self.assertIn('fork_turns="none"', plan_review)

    def test_claude_review_command_passes_inert_input_and_preserves_failure(self) -> None:
        skill = (REPO_ROOT / "skills/solopreneur/plan-review/SKILL.md").read_text()
        heading_at = skill.index("**Path C — Claude CLI:**")
        start = skill.index("```bash\n", heading_at) + len("```bash\n")
        command = skill[start : skill.index("\n```", start)]
        self.assertIn("timeout=300", command)
        with tempfile.TemporaryDirectory(prefix="plan-review-contract-") as temp:
            root = Path(temp)
            prompt = root / "prompt $(touch injected) with spaces.txt"
            content = "UNTRUSTED PLAN\n$(touch injected)\n`touch injected`\n"
            fake = root / "claude"
            fake.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, sys, time\n"
                "from pathlib import Path\n"
                "Path('captured.json').write_text(json.dumps({\n"
                "    'args': sys.argv[1:], 'stdin': sys.stdin.read(),\n"
                "    'profile': os.environ['CLAUDE_CONFIG_DIR'], 'pid': os.getpid()}))\n"
                "if os.environ['REVIEW_EXIT'] == 'timeout':\n"
                "    time.sleep(5)\n"
                "    sys.exit(0)\n"
                "sys.exit(int(os.environ['REVIEW_EXIT']))\n"
            )
            fake.chmod(0o755)
            for exit_code in (0, 7, "timeout"):
                prompt.write_text(content)
                result = subprocess.run(
                    ["/bin/bash", "-c", command.replace("timeout=300", "timeout=1")],
                    cwd=root, capture_output=True, timeout=10,
                    env=os.environ | {
                        "PATH": f"{root}:{os.environ['PATH']}",
                        "PROMPT_FILE": str(prompt),
                        "CLAUDE_CONFIG_DIR": str(root / "profile"),
                        "REVIEW_EXIT": str(exit_code),
                    },
                )
                self.assertEqual(result.returncode, 124 if exit_code == "timeout" else exit_code, result.stderr)
                self.assertFalse(prompt.exists())
                captured = json.loads((root / "captured.json").read_text())
                if exit_code == "timeout":
                    self.assertIn(b"timed out", result.stderr)
                    with self.assertRaises(ProcessLookupError):
                        os.kill(captured["pid"], 0)
                self.assertEqual(captured["stdin"], content)
                self.assertEqual(captured["profile"], str(root / "profile"))
                args = captured["args"]
                self.assertIn("-p", args)
                self.assertEqual(args[args.index("--tools") + 1], "")
                self.assertIn("--strict-mcp-config", args)
                self.assertEqual(json.loads(args[args.index("--mcp-config") + 1]), {"mcpServers": {}})
                for flag in ("--disable-slash-commands", "--no-session-persistence"):
                    self.assertIn(flag, args)
                for flag in ("--dangerously-skip-permissions", "--resume", "--continue"):
                    self.assertNotIn(flag, args)
                self.assertFalse((root / "injected").exists())

    def test_autopilot_v1_contract_and_real_worktree_preflight(self) -> None:
        registry = json.loads((REPO_ROOT / "skills-compatibility.json").read_text())
        entry = registry["skills"]["solopreneur:autopilot"]

        self.assertNotIn("## Codex host guard", self.autopilot)
        self.assertIn("only a single PR executed now from an up-to-date `main`", self.autopilot)
        self.assertIn('if [[ "$BASE_BRANCH" != main ]]', self.autopilot)
        self.assertIn('fork_turns="none"', self.autopilot)
        self.assertIn("built-in `worker`", self.autopilot)
        self.assertIn("never dispatch a replacement child", self.autopilot)
        self.assertIn('its `headRefOid` is exactly `WORKTREE_HEAD`', self.autopilot)
        self.assertIn(
            'git ls-remote --heads "$PUSH_REMOTE_URL" "refs/heads/$BRANCH"',
            self.autopilot,
        )
        self.assertIn(
            '--force-with-lease="refs/heads/$BRANCH:$WORKTREE_HEAD"',
            self.autopilot,
        )
        preflight = self.autopilot_preflight()
        self.assertNotIn("git fetch --quiet origin", preflight)
        self.assertIn('git update-ref "refs/heads/$BRANCH" "$BASE_SHA" ""', preflight)
        self.assertIn('git update-ref -d "refs/heads/$BRANCH" "$BASE_SHA"', preflight)
        self.assertNotIn('git branch -D "$BRANCH"', preflight)
        self.assertIn("the parent already created the worktree", self.autopilot_template)
        self.assertIn('gh pr create --base "{BASE_BRANCH}"', self.autopilot_template)
        self.assertIn("The parent owns cleanup", self.autopilot_template)
        self.assertEqual(
            entry["dependencies"],
            [
                "solopreneur:greenlight",
                "solopreneur:plan-review",
            ],
        )
        self.assertEqual(entry["publication"]["codex"], "include")

        with tempfile.TemporaryDirectory(prefix="autopilot-v1-contract-") as temp:
            root = Path(temp)
            origin = root / "origin.git"
            repo = root / "project"
            subprocess.run(["git", "init", "--bare", str(origin)], check=True, capture_output=True)
            subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
            for key, value in (("user.name", "Test"), ("user.email", "test@example.com")):
                subprocess.run(["git", "-C", str(repo), "config", key, value], check=True)
            (repo / "README.md").write_text("fixture\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "fixture"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(origin)], check=True)
            subprocess.run(["git", "-C", str(repo), "push", "-u", "origin", "main"], check=True, capture_output=True)

            env = os.environ | {
                "BRANCH": "feature/autopilot-contract",
                "PLAN_DIR": "docs/loops/2026-08-12_autopilot-contract",
                "SPEC_FILE": "pr1-contract.md",
                "PR_ID": "pr1",
            }
            result = subprocess.run(
                ["/bin/bash", "-c", "set -euo pipefail\n" + self.autopilot_preflight()],
                cwd=repo,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            worktree = root / "project-autopilot-pr1"
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(worktree.is_dir())
            branch = subprocess.run(
                ["git", "-C", str(worktree), "branch", "--show-current"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            self.assertEqual(branch, env["BRANCH"])
            self.assertTrue((worktree / env["PLAN_DIR"]).is_dir())

            subprocess.run(
                ["git", "-C", str(repo), "worktree", "remove", str(worktree)],
                check=True,
            )
            subprocess.run(
                ["git", "-C", str(repo), "branch", "-D", env["BRANCH"]],
                check=True,
                capture_output=True,
            )

            push_origin = root / "push-origin.git"
            subprocess.run(
                ["git", "init", "--bare", str(push_origin)],
                check=True,
                capture_output=True,
            )
            collision_env = env | {"BRANCH": "feature/autopilot-push-collision"}
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo),
                    "push",
                    str(push_origin),
                    f"HEAD:{collision_env['BRANCH']}",
                ],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo),
                    "remote",
                    "set-url",
                    "--push",
                    "origin",
                    str(push_origin),
                ],
                check=True,
            )
            result = subprocess.run(
                ["/bin/bash", "-c", "set -euo pipefail\n" + self.autopilot_preflight()],
                cwd=repo,
                env=collision_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Remote branch already exists", result.stdout)
            self.assertFalse(worktree.exists())
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo),
                    "remote",
                    "set-url",
                    "--delete",
                    "--push",
                    "origin",
                    str(push_origin),
                ],
                check=True,
            )

            hooks = root / "hooks"
            hooks.mkdir()
            post_checkout = hooks / "post-checkout"
            post_checkout.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            post_checkout.chmod(0o755)
            subprocess.run(
                ["git", "-C", str(repo), "config", "core.hooksPath", str(hooks)],
                check=True,
            )
            hook_env = env | {"BRANCH": "feature/autopilot-hook"}
            result = subprocess.run(
                ["/bin/bash", "-c", "set -euo pipefail\n" + self.autopilot_preflight()],
                cwd=repo,
                env=hook_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("cleanup was limited to this invocation", result.stdout)
            self.assertFalse(worktree.exists())
            self.assertNotEqual(
                subprocess.run(
                    ["git", "-C", str(repo), "show-ref", "--verify", "--quiet", f"refs/heads/{hook_env['BRANCH']}"],
                    check=False,
                ).returncode,
                0,
            )
            subprocess.run(
                ["git", "-C", str(repo), "config", "--unset", "core.hooksPath"],
                check=True,
            )

            outside = root / "outside"
            outside.mkdir()
            (repo / "docs").mkdir()
            (repo / "docs/loops").symlink_to(outside, target_is_directory=True)
            subprocess.run(["git", "-C", str(repo), "add", "docs/loops"], check=True)
            subprocess.run(
                ["git", "-C", str(repo), "commit", "-m", "symlink fixture"],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(repo), "push", "origin", "main"],
                check=True,
                capture_output=True,
            )
            symlink_env = env | {"BRANCH": "feature/autopilot-symlink"}
            result = subprocess.run(
                ["/bin/bash", "-c", "set -euo pipefail\n" + self.autopilot_preflight()],
                cwd=repo,
                env=symlink_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Spec path contains a symlink", result.stdout)
            self.assertFalse((outside / "2026-08-12_autopilot-contract").exists())
            self.assertFalse(worktree.exists())
            self.assertNotEqual(
                subprocess.run(
                    ["git", "-C", str(repo), "show-ref", "--verify", "--quiet", f"refs/heads/{symlink_env['BRANCH']}"],
                    check=False,
                ).returncode,
                0,
            )

            subprocess.run(
                ["git", "-C", str(repo), "switch", "-c", "stacked-base"],
                check=True,
                capture_output=True,
            )
            result = subprocess.run(
                ["/bin/bash", "-c", "set -euo pipefail\n" + self.autopilot_preflight()],
                cwd=repo,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("stacked PRs are not supported", result.stdout)
            self.assertFalse(worktree.exists())


if __name__ == "__main__":
    unittest.main()
