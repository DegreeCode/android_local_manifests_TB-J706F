# SPDX-License-Identifier: Apache-2.0
"""Offline checks for the pinned device/kernel pair."""
import hashlib
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import prepare


class PinTest(unittest.TestCase):
    def check(self, revision, row):
        device, kernel = "a" * 64, "b" * 64
        spec = {"row_py": hashlib.sha256(b"row").hexdigest()}
        if revision:
            spec["revision"] = revision
        root = Path("sources")
        with patch.object(prepare.subprocess, "check_output",
                          side_effect=[json.dumps(spec).encode(), row]) as git:
            prepare.check_pair(root, device, kernel)
        self.assertEqual(git.call_args_list[0].args[0][-1], device + ":tools/d5/s630601.json")
        self.assertEqual(git.call_args_list[1].args[0][-1], kernel + ":scripts/tb-j706f/row.py")

    def test_matching_commits(self):
        self.check(None, b"row")
        self.check("b" * 64, b"row")

    def test_mixed_revisions(self):
        with self.assertRaisesRegex(SystemExit, "revisions do not match"):
            self.check("c" * 64, b"row")

    def test_stale_row_tool(self):
        with self.assertRaisesRegex(SystemExit, "ROW device tree"):
            self.check("b" * 64, b"other")


class PlatformTest(unittest.TestCase):
    def setUp(self):
        self.local = ET.parse(prepare.HERE / "J706F.xml").getroot()
        self.base = ET.Element("manifest")
        for p in self.local.findall("extend-project"):
            ET.SubElement(self.base, "project", name=p.get("name"), path=p.get("path"),
                          revision="refs/heads/lineage-24.0")

    def test_launcher3_pin(self):
        entry = self.local.find("extend-project[@path='packages/apps/Launcher3']")
        self.assertIsNotNone(entry)
        self.assertEqual(entry.get("name"), "LineageOS/android_packages_apps_Launcher3")
        self.assertEqual(entry.get("upstream"), "refs/heads/lineage-24.0")
        self.assertEqual(entry.get("revision"), "09d6825267129355be19677e3caf513ba3e7b3ef")
        self.assertIn("packages/apps/Launcher3", prepare.PLATFORM)

    def test_override_branch(self):
        prepare.check_platform(self.base, self.local)

    def test_export_requires_resolved_overrides(self):
        with self.assertRaisesRegex(SystemExit, "repo manifest -r"):
            prepare.check_platform(self.base, self.local, exporting=True)
        for entry in self.local.findall("extend-project"):
            self.base.find(f"project[@path='{entry.get('path')}']").set("revision", entry.get("revision"))
        prepare.check_platform(self.base, self.local, exporting=True)

    def test_locked_base_must_agree_with_override(self):
        entry = self.local.find("extend-project")
        self.base.find("project").set("revision", entry.get("revision"))
        prepare.check_platform(self.base, self.local)
        entry.set("revision", "1" * 40)
        with self.assertRaisesRegex(SystemExit, "Base revision mismatch"):
            prepare.check_platform(self.base, self.local)

    def test_unexpected_checkout_override(self):
        entry = self.local.find("extend-project")
        for attr in ("remote", "dest-path"):
            entry.set(attr, "unexpected")
            with self.subTest(attr=attr), self.assertRaisesRegex(SystemExit, "Unexpected platform"):
                prepare.check_platform(self.base, self.local)
            del entry.attrib[attr]

    def test_caf_upstream_is_project_specific(self):
        self.local.find("extend-project[@path='hardware/qcom-caf/bootctrl']").set(
            "upstream", "refs/heads/lineage-24.0")
        with self.assertRaisesRegex(SystemExit, "pin mismatch"):
            prepare.check_platform(self.base, self.local)

    def test_checkout_boundaries(self):
        for path in prepare.BASE_PATHS - prepare.PLATFORM:
            ET.SubElement(self.base, "project", path=path)
        ET.SubElement(self.base, "project", path="vendor/lenovo/J706F_extra")
        prepare.check_paths(self.base)
        extra = ET.SubElement(self.base, "project")
        for name in ("vendor/lenovo", "device/lenovo/J706F", "kernel/lenovo/sm6150/sub",
                     "vendor/lenovo//J706F/.", "device/lenovo"):
            extra.set("path", name)
            with self.subTest(name=name), self.assertRaisesRegex(SystemExit, "collision"):
                prepare.check_paths(self.base)
        extra.set("path", "vendor/lenovo/J706F_extra/.")
        with self.assertRaisesRegex(SystemExit, "collision"):
            prepare.check_paths(self.base)
        self.base.remove(extra)
        self.base.remove(self.base.find("project[@path='bootable/recovery']"))
        with self.assertRaisesRegex(SystemExit, "Missing base projects.*bootable/recovery"):
            prepare.check_paths(self.base)

    def test_base_required(self):
        with patch("sys.argv", ["prepare.py"]), patch("sys.stderr", new_callable=io.StringIO) as err:
            with self.assertRaises(SystemExit) as result:
                prepare.main()
        self.assertEqual(result.exception.code, 2)
        self.assertIn("--base", err.getvalue())

    def test_invalid_revisions(self):
        for rev in ("0" * 40, "a" * 12, "a" * 64, "next", "Z" * 40):
            self.local.find("extend-project").set("revision", rev)
            with self.subTest(rev=rev), self.assertRaisesRegex(SystemExit, "pin mismatch"):
                prepare.check_platform(self.base, self.local)

    def test_wrong_project(self):
        self.base.find("project").set("name", "other")
        with self.assertRaisesRegex(SystemExit, "Wrong base"):
            prepare.check_platform(self.base, self.local)

    def test_duplicate_override(self):
        self.local.append(self.local.find("extend-project"))
        with self.assertRaisesRegex(SystemExit, "Unexpected platform"):
            prepare.check_platform(self.base, self.local)


if __name__ == "__main__":
    unittest.main()
