"""The vendor sync's `exclude` field, and the taste-skill patch that relies on it."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
SYNC_SCRIPT = REPO_ROOT / "src" / "solopreneur" / "scripts" / "sync-vendored.sh"
TASTE_SKILL = REPO_ROOT / "skills" / "designer" / "taste-skill"
DESIGNER_MANIFEST = REPO_ROOT / "src" / "designer" / "vendor" / "manifest.json"


def git(cwd: Path, *args: str) -> None:
    # Unsigned: a developer's own git config may ask for a key that is not at hand here.
    options = ["-c", "user.name=test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *options, *args], cwd=cwd, check=True, capture_output=True)


class ExcludeTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)

        self.upstream = root / "upstream"
        skill = self.upstream / "skills" / "demo"
        (skill / "media" / "img").mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: demo\n---\nBody\n", encoding="utf-8")
        (skill / "media" / "index.json").write_text("[]\n", encoding="utf-8")
        (skill / "media" / "img" / "heavy.webp").write_bytes(b"heavy")
        git(self.upstream, "init", "-q", "-b", "main")
        git(self.upstream, "add", ".")
        git(self.upstream, "commit", "-q", "-m", "upstream")

        self.plugin = root / "repo" / "src" / "demo"
        self.synced = root / "repo" / "skills" / "demo" / "demo"
        (self.plugin / "scripts").mkdir(parents=True)
        (self.plugin / "vendor").mkdir()
        self.synced.parent.mkdir(parents=True)
        shutil.copy(SYNC_SCRIPT, self.plugin / "scripts" / "sync-vendored.sh")

    def sync(self, exclude: str) -> subprocess.CompletedProcess[str]:
        source = {
            "name": "demo",
            "repo": self.upstream.as_uri(),
            "branch": "main",
            "skills": [{"from": "skills/demo", "to": "demo", "exclude": exclude}],
        }
        (self.plugin / "vendor" / "manifest.json").write_text(
            json.dumps({"sources": [source]}), encoding="utf-8"
        )
        return subprocess.run(
            ["bash", str(self.plugin / "scripts" / "sync-vendored.sh")],
            capture_output=True,
            text=True,
        )

    def test_leaves_out_only_the_excluded_path_and_says_so(self) -> None:
        result = self.sync("media/img")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.synced / "media" / "img").exists())
        self.assertTrue((self.synced / "media" / "index.json").is_file())
        sidecar = (self.synced / "_VENDOR.md").read_text(encoding="utf-8")
        self.assertIn("`media/img`", sidecar)

    def test_stops_when_upstream_no_longer_has_the_path(self) -> None:
        # A renamed folder would otherwise ship again without anyone noticing.
        result = self.sync("media/photos")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("media/photos", result.stderr)

    def test_refuses_a_path_outside_the_skill(self) -> None:
        bystander = self.synced.parent / "bystander"
        bystander.mkdir()

        result = self.sync("../bystander")

        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(bystander.is_dir())

    def test_refuses_a_link_that_leads_out_of_the_skill(self) -> None:
        kept = self.synced.parent / "bystander" / "img"
        kept.mkdir(parents=True)
        media = self.upstream / "skills" / "demo" / "media"
        shutil.rmtree(media)
        media.symlink_to("../bystander")
        git(self.upstream, "add", ".")
        git(self.upstream, "commit", "-q", "-m", "link")

        result = self.sync("media/img")

        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(kept.is_dir())


class TasteSkillPhotoTests(unittest.TestCase):
    # Stands in for the network: prints each address and answers with a file.
    FAKE_NETWORK = (
        "data:text/javascript,globalThis.fetch = async (url) => {"
        " console.error(url); return new Response('a photograph'); };"
    )

    def test_fetch_downloads_the_files_that_do_not_ship(self) -> None:
        self.assertFalse((TASTE_SKILL / "assets" / "photos" / "img").exists())
        sources = json.loads(DESIGNER_MANIFEST.read_text(encoding="utf-8"))["sources"]
        commit = next(s["rev"] for s in sources if s["name"] == "taste-skill")
        with tempfile.TemporaryDirectory() as temporary:
            # A copy: fetch keeps what it downloads in the skill's own folder.
            skill = Path(temporary) / "skill"
            shutil.copytree(
                TASTE_SKILL,
                skill,
                ignore=shutil.ignore_patterns("*.webp", "*.jpg", "*.png", "*.html"),
            )
            index = json.loads(
                (skill / "assets" / "photos" / "photos.json").read_text(encoding="utf-8")
            )
            photo = next(p for p in index["photos"] if p.get("files") and not p.get("weak"))

            result = subprocess.run(
                ["node", "--import", self.FAKE_NETWORK, "scripts/photos.mjs",
                 "fetch", photo["id"], "--out", "site", "--no-recent"],
                cwd=skill,
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for file in photo["files"]:
                self.assertIn(
                    f"https://cdn.jsdelivr.net/gh/Leonxlnx/taste-skill@{commit}"
                    f"/skills/taste-skill/assets/photos/{file['file']}",
                    result.stderr,
                )
            saved = f"photo-{photo['id']}-{photo['files'][0]['w']}.webp"
            self.assertEqual(
                (skill / "site" / "assets" / "img" / saved).read_text(encoding="utf-8"),
                "a photograph",
            )


if __name__ == "__main__":
    unittest.main()
