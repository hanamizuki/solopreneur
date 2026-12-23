"""The vendor sync's `exclude` field, and the taste-skill patch that relies on it."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from urllib.parse import unquote


REPO_ROOT = Path(__file__).resolve().parents[2]
SYNC_SCRIPT = REPO_ROOT / "src" / "solopreneur" / "scripts" / "sync-vendored.sh"
TASTE_SKILL = REPO_ROOT / "skills" / "designer" / "taste-skill"


def git(cwd: Path, *args: str) -> None:
    identity = ["-c", "user.name=test", "-c", "user.email=test@example.com"]
    subprocess.run(["git", *identity, *args], cwd=cwd, check=True, capture_output=True)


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

    def sync(self, exclude: list[str]) -> subprocess.CompletedProcess[str]:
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
        result = self.sync(["media/img"])

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.synced / "media" / "img").exists())
        self.assertTrue((self.synced / "media" / "index.json").is_file())
        sidecar = (self.synced / "_VENDOR.md").read_text(encoding="utf-8")
        self.assertIn("`media/img`", sidecar)

    def test_stops_when_upstream_no_longer_has_the_path(self) -> None:
        # A renamed folder would otherwise ship again without anyone noticing.
        result = self.sync(["media/photos"])

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("media/photos", result.stderr)

    def test_refuses_a_path_outside_the_skill(self) -> None:
        bystander = self.synced.parent / "bystander"
        bystander.mkdir()

        result = self.sync(["../bystander"])

        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(bystander.is_dir())


class TasteSkillPhotoTests(unittest.TestCase):
    # Stands in for the network: writes down each address and answers with an empty JPEG.
    FAKE_NETWORK = """
import fs from "node:fs";
globalThis.fetch = async (url) => {
  fs.appendFileSync(process.env.REQUESTED, url + "\\n");
  return new Response(Buffer.from([0xff, 0xd8, 0xff, 0xd9]), { status: 200 });
};
"""

    def test_a_photo_without_its_file_is_downloaded_from_commons(self) -> None:
        self.assertFalse((TASTE_SKILL / "assets" / "photos" / "img").exists())
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            skill = root / "skill"
            shutil.copytree(
                TASTE_SKILL,
                skill,
                ignore=shutil.ignore_patterns("*.webp", "*.jpg", "*.png", "*.html"),
            )
            # A photo whose address upstream publishes, rewritten as one that is listed
            # by file name only: the script has to arrive at the published address.
            index_path = skill / "assets" / "photos" / "photos.json"
            index = json.loads(index_path.read_text(encoding="utf-8"))
            photo = next(
                p
                for p in index["photos"]
                if p["source"] == "commons" and p.get("url") and not p.get("weak")
            )
            published = unquote(photo.pop("url"))
            photo["files"] = [{"w": 1200, "file": "img/left-out-1200.webp"}]
            index_path.write_text(json.dumps(index), encoding="utf-8")

            network = root / "network.mjs"
            network.write_text(self.FAKE_NETWORK, encoding="utf-8")
            requested = root / "requested.txt"
            result = subprocess.run(
                ["node", "--import", network.as_uri(), "scripts/photos.mjs",
                 "fetch", photo["id"], "--out", str(root / "site")],
                cwd=skill,
                env={**os.environ, "REQUESTED": str(requested), "TASTE_SKILL_RECENT": "off"},
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(requested.exists(), result.stdout + result.stderr)
            addresses = unquote(requested.read_text(encoding="utf-8")).splitlines()
            thumbnail = published.replace("/commons/", "/commons/thumb/") + "/"
            self.assertTrue(addresses)
            for address in addresses:
                self.assertTrue(address.startswith(thumbnail), address)


if __name__ == "__main__":
    unittest.main()
