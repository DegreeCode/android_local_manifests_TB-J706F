# SPDX-License-Identifier: Apache-2.0
"""Offline checks for the pinned device/kernel pair."""
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import prepare


class PinTest(unittest.TestCase):
    def check(self, revision, row):
        device, kernel = "a" * 64, "b" * 64
        spec = {"revision": revision, "row_py": hashlib.sha256(b"row").hexdigest()}
        root = Path("sources")
        with patch.object(prepare.subprocess, "check_output",
                          side_effect=[json.dumps(spec).encode(), row]) as git:
            prepare.check_pair(root, device, kernel)
        self.assertEqual(git.call_args_list[0].args[0][-1], device + ":tools/d5/s630601.json")
        self.assertEqual(git.call_args_list[1].args[0][-1], kernel + ":scripts/tb-j706f/row.py")

    def test_matching_commits(self):
        self.check("b" * 64, b"row")

    def test_mixed_revisions(self):
        with self.assertRaisesRegex(SystemExit, "revisions do not match"):
            self.check("c" * 64, b"row")

    def test_stale_row_tool(self):
        with self.assertRaisesRegex(SystemExit, "ROW device tree"):
            self.check("b" * 64, b"other")


if __name__ == "__main__":
    unittest.main()
