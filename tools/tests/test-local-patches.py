#!/usr/bin/env python3
"""Offline checks of the local patch entry point, using a tiny fake submodule."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = "tools/development/apply-patches.sh"


def git(where, *args):
    return subprocess.check_output(
        ["git", "-c", "user.name=Local fixture", "-c", "user.email=fixture@example.invalid",
         "-c", "commit.gpgsign=false", "-C", where, *args], text=True).strip()


class LocalPatches(unittest.TestCase):
    def test_wrong_source_under_a_release_tag_is_untouched(self):
        with tempfile.TemporaryDirectory(prefix="local patch checks ") as tmp:
            root = Path(tmp)
            ff = root / "engine/firefox"
            ff.mkdir(parents=True)
            for path in (SCRIPT, "engine/release.txt", ".gitmodules"):
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / path, root / path)
            for folder in ("patches", "tools/gecko_ci"):
                shutil.copytree(ROOT / folder, root / folder)
            git(root, "init", "-q")
            git(ff, "init", "-q")
            git(ff, "commit", "-qm", "wrong source", "--allow-empty")
            git(ff, "tag", (root / "engine/release.txt").read_text().strip())
            git(root, "add", ".gitmodules", "patches", "engine/release.txt")
            rev = git(ROOT, "ls-tree", "HEAD", "engine/firefox").split()[2]
            git(root, "update-index", "--add", "--cacheinfo", "160000", rev, "engine/firefox")
            git(root, "commit", "-qm", "reviewed inputs")
            git(root, "submodule", "init", "--", "engine/firefox")
            before = git(ff, "write-tree")
            for message in ("incorrect source revision", "Use the reviewed patch set"):
                result = subprocess.run(["zsh", root / SCRIPT], cwd=root,
                                        env=dict(os.environ, GIT_ALLOW_PROTOCOL="file"),
                                        capture_output=True, text=True, timeout=60)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr, result.stdout + result.stderr)
                self.assertEqual(git(ff, "write-tree"), before)
                self.assertFalse(git(ff, "status", "--porcelain"))
                (root / "patches/local.patch").write_text("unexpected patch")


if __name__ == "__main__":
    unittest.main()
