#!/usr/bin/env python3
"""Exercise repository pin validation without an Apple SDK or a network."""
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch


gate = runpy.run_path(str(Path(__file__).with_name("typecheck-native-app.py")))
pin = gate["FIREFOX"]


class PinTests(unittest.TestCase):
    def test_firefox_gitlink(self):
        cases = (
            "",
            f"040000 tree {pin}\tengine/firefox\n",
            f"100644 blob {pin}\tengine/firefox\n",
            f"160000 commit {'0' * 40}\tengine/firefox\n",
        )
        for result in cases:
            with self.subTest(result=result), patch("subprocess.check_output", return_value=result):
                with self.assertRaisesRegex(SystemExit, "Firefox gitlink"):
                    gate["verify_firefox_pin"]()
        with patch("subprocess.check_output", return_value=f"160000 commit {pin}\tengine/firefox\n") as tree:
            gate["verify_firefox_pin"]()
            tree.assert_called_once_with(["git", "ls-tree", "HEAD", "engine/firefox"],
                                         cwd=gate["ROOT"], text=True)


if __name__ == "__main__":
    unittest.main()
