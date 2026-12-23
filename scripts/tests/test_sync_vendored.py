"""The vendor sync's `exclude` field, and the taste-skill patch that relies on it."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote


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

    def sync(self, exclude: str, *others: str) -> subprocess.CompletedProcess[str]:
        skills = [{"from": "skills/demo", "to": "demo", "exclude": exclude}]
        skills += [{"from": f"skills/{name}", "to": name} for name in others]
        source = {
            "name": "demo",
            "repo": self.upstream.as_uri(),
            "branch": "main",
            "skills": skills,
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
        self.sync("media/img")

        result = self.sync("media/photos")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("media/photos", result.stderr)
        self.assertFalse((self.synced / "media" / "img").exists())
        self.assertTrue((self.synced / "_VENDOR.md").is_file())

    def test_refuses_a_path_outside_the_skill(self) -> None:
        sibling = self.upstream / "skills" / "sibling"
        sibling.mkdir()
        for name in ("SKILL.md", "part.md"):
            (sibling / name).write_text("another skill\n", encoding="utf-8")
        git(self.upstream, "add", ".")
        git(self.upstream, "commit", "-q", "-m", "sibling")

        # Vendored too: its copy would come out incomplete.
        result = self.sync("../sibling/part.md", "sibling")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("../sibling/part.md", result.stderr)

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
    def setUp(self) -> None:
        index = TASTE_SKILL / "assets" / "photos" / "photos.json"
        photos = json.loads(index.read_text(encoding="utf-8"))["photos"]
        self.photos = [p for p in photos if len(p.get("files", [])) > 1 and not p.get("weak")][:2]
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.site = Path(temporary.name)

    def run_script(self, response: str, *command: str) -> subprocess.CompletedProcess[str]:
        # Stands in for the network: prints each address and answers with `response`.
        network = "data:text/javascript," + quote(
            f"globalThis.fetch = async (url) => {{ console.error(url); return {response}; }};"
        )
        return subprocess.run(
            ["node", "--import", network, *command],
            cwd=TASTE_SKILL,
            capture_output=True,
            text=True,
        )

    def fetch(self, response: str, *options: str) -> subprocess.CompletedProcess[str]:
        ids = ", ".join(p["id"] for p in self.photos)
        return self.run_script(
            response, "scripts/photos.mjs", "fetch", ids,
            "--out", str(self.site), "--no-recent", *options,
        )

    def saved(self) -> dict[str, str]:
        folder = self.site / "assets" / "img"
        return {f.name: f.read_text(encoding="utf-8") for f in folder.glob("*.webp")}

    def test_fetch_downloads_the_files_that_do_not_ship(self) -> None:
        result = self.fetch("new Response('RIFF0000WEBP')")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        sources = json.loads(DESIGNER_MANIFEST.read_text(encoding="utf-8"))["sources"]
        commit = next(s["rev"] for s in sources if s["name"] == "taste-skill")
        for photo in self.photos:
            small, *larger = photo["files"]
            self.assertIn(
                f"https://cdn.jsdelivr.net/gh/Leonxlnx/taste-skill@{commit}"
                f"/skills/taste-skill/assets/photos/{small['file']}",
                result.stderr,
            )
            for unused in larger:
                self.assertNotIn(unused["file"], result.stderr)
            self.assertEqual(self.saved()[f"photo-{photo['id']}-{small['w']}.webp"], "RIFF0000WEBP")
        # Neither shipped nor left behind: an installed skill may be read-only.
        self.assertFalse((TASTE_SKILL / "assets" / "photos" / "img").exists())

    def test_ground_demos_come_with_the_photographs_they_show(self) -> None:
        result = self.run_script(
            "new Response('RIFF0000WEBP')",
            "scripts/ground.mjs", "demo", "all", "--out", str(self.site),
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        pages = [page.read_text(encoding="utf-8") for page in self.site.glob("*.html")]
        shown = set(re.findall(r'src="([^"]+\.webp)"', "".join(pages)))
        self.assertTrue(shown)
        for name in shown:
            self.assertTrue((self.site / name).is_file(), name)

    def test_a_ground_demo_reports_a_photograph_it_could_not_get(self) -> None:
        result = self.run_script(
            "new Response('', { status: 503 })",
            "scripts/ground.mjs", "demo", "paper", "--out", str(self.site),
        )

        self.assertNotEqual(result.returncode, 0)

    def test_a_ground_whose_snippet_names_no_photograph_works_offline(self) -> None:
        result = self.run_script(
            "Promise.reject(new TypeError('offline'))",
            "scripts/ground.mjs", "make", "paper", "--out", str(self.site),
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.site / "snippet.html").is_file())

    def test_fetch_refuses_a_reply_that_is_no_photograph(self) -> None:
        result = self.fetch("new Response('<html>Try again later</html>')")

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.saved(), {})

    def test_fetch_reports_a_size_it_could_not_get(self) -> None:
        smallest = json.dumps([p["files"][0]["file"] for p in self.photos])
        result = self.fetch(
            f"{smallest}.some((file) => url.endsWith(file))"
            " ? new Response('RIFF0000WEBP') : new Response('', { status: 503 })",
            "--big",
            self.photos[0]["id"],
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.saved()), len(self.photos))


if __name__ == "__main__":
    unittest.main()
