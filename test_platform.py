# SPDX-License-Identifier: Apache-2.0
"""Exercise Git preflight and rollback on disposable trees without commits."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import prepare
from apply_platform import apply_all, git, plan


class GitPatches(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve()
        self.git("init", "-q", "--object-format=sha1")
        self.source = self.repo / "source"
        self.new = self.repo / "extra"
        self.source.write_text("original\n")
        self.git("add", "source")
        self.base = self.git("write-tree").decode().strip()
        self.diff = self.repo / "example.patch"
        self.diff.write_text("""diff --git a/source b/source
--- a/source
+++ b/source
@@ -1 +1 @@
-original
+updated
diff --git a/extra b/extra
new file mode 100644
--- /dev/null
+++ b/extra
@@ -0,0 +1 @@
+extra
""")

    def git(self, *args):
        return git(self.repo, *args)

    def check(self):
        return plan(self.repo, [self.diff], self.base)

    def test_dry_run_apply_replay_and_unrelated_staged_data(self):
        (self.repo / "keep").write_text("local\n")
        self.git("add", "keep")
        index = self.git("write-tree")
        change = self.check()
        self.assertCountEqual(change.pending, ["source", "extra"])
        self.assertEqual(self.source.read_text(), "original\n")
        self.assertFalse(self.new.exists())
        apply_all([change], lambda: None)
        self.assertEqual(self.source.read_text(), "updated\n")
        self.assertEqual(self.new.read_text(), "extra\n")
        self.assertFalse(self.check().pending)
        self.assertEqual(self.git("write-tree"), index)
        self.assertEqual((self.repo / "keep").read_text(), "local\n")

    def test_drift_and_symlinks_never_overwritten(self):
        for contents in ("original\nlocal\n", "updated\nlocal\n"):
            self.source.write_text(contents)
            with self.assertRaisesRegex(SystemExit, "local changes"):
                self.check()
            self.assertEqual(self.source.read_text(), contents)
        self.source.write_text("original\n")
        self.new.symlink_to(self.source)
        with self.assertRaisesRegex(SystemExit, "Unsupported path"):
            self.check()

    def test_partial_apply_restores_content_mode_and_index(self):
        self.source.chmod(0o640)
        change = self.check()
        index = self.git("write-tree")

        def interrupted():
            self.source.write_text("updated\n")
            self.source.chmod(0o644)
            raise OSError("interrupted")

        with patch.object(change, "apply", side_effect=interrupted), self.assertRaisesRegex(OSError, "interrupted"):
            apply_all([change], lambda: None)
        self.assertEqual(self.source.read_text(), "original\n")
        self.assertEqual(self.source.stat().st_mode & 0o777, 0o640)
        self.assertFalse(self.new.exists())
        self.assertEqual(self.git("write-tree"), index)

    def test_drift_after_preflight_preserves_local_edit(self):
        change = self.check()
        self.source.write_text("new local content\n")
        with self.assertRaisesRegex(SystemExit, "Changed after preflight"):
            apply_all([change], lambda: None)
        self.assertEqual(self.source.read_text(), "new local content\n")
        self.assertFalse(self.new.exists())

    def test_rollback_reverts_only_this_invocation(self):
        self.source.write_text("updated\n")
        change = self.check()
        self.assertEqual(list(change.pending), ["extra"])

        def fail():
            self.assertTrue(self.new.exists())
            raise ValueError("postcheck")

        with self.assertRaisesRegex(ValueError, "postcheck"):
            apply_all([change], fail)
        self.assertEqual(self.source.read_text(), "updated\n")
        self.assertFalse(self.new.exists())


class PatchFiles(unittest.TestCase):
    def patch(self, name):
        return prepare.HERE / "patches" / name

    def test_notification_patch_is_single_clean_diff(self):
        path = self.patch("notifications.patch")
        text = path.read_text()
        source = "core/java/com/android/internal/notification/SystemNotificationChannels.java"
        self.assertEqual(text.count("diff --git "), 1)
        self.assertTrue(text.startswith(f"diff --git a/{source} b/{source}\n"))
        self.assertIn("@@ -112,8 +112,10 @@", text)
        for line in (
            "-                NotificationManager.IMPORTANCE_HIGH);",
            "-        developer.setBlockable(true);",
            "+                NotificationManager.IMPORTANCE_LOW);",
            "+        developerImportant.setSound(null, null);",
            "+        developerImportant.enableVibration(false);",
            "+        developerImportant.setBlockable(true);",
        ):
            self.assertIn(line + "\n", text)
        self.assertEqual(path.stat().st_mode & 0o777, 0o644)

    def test_display_patch_only_has_ubwc_usage_flags(self):
        text = self.patch("display.patch").read_text()
        target = "sdm/libs/hwc2/hwc_buffer_allocator.cpp"
        self.assertEqual(text.count("diff --git "), 1)
        self.assertTrue(text.startswith(f"diff --git a/{target} b/{target}\n"))
        self.assertNotIn("hw_device_drm.cpp", text)
        self.assertIn("+    usage |= BufferUsage::GPU_RENDER_TARGET;\n", text)
        self.assertIn("+    usage |= BufferUsage::COMPOSER_OVERLAY;\n", text)

    def test_zygote_patch_drops_capabilities_dynamically(self):
        path = self.patch("zygote.patch")
        text = path.read_text()
        self.assertEqual(path.stat().st_mode & 0o777, 0o644)
        files = [line.removeprefix("diff --git a/").split(" b/")[0]
                 for line in text.splitlines() if line.startswith("diff --git a/")]
        self.assertEqual(text.count("diff --git "), 2)
        self.assertCountEqual(files, ["zygote-sys/src/lib.rs", "zygote/src/child_process.rs"])
        for line in (
            "-use cap::{self, CapabilitiesSet, Capability, CapabilityFlags};",
            "+use cap::{CapabilitiesSet, CapabilityFlags};",
            "+pub fn prctl_capbset_read(cap: c_int) -> Result<bool> {",
            "+pub fn prctl_capbset_drop(cap: c_int) -> Result<()> {",
            "+                Err(sys::Error::Libc(errno)) if errno.is(libc::EINVAL) => break,",
            '+                                warn!("prctl(PR_CAPBSET_DROP, {cap}) failed with EINVAL");',
        ):
            self.assertIn(line + "\n", text)
        added = [line for line in text.splitlines() if line.startswith("+")]
        self.assertFalse(any("use cap::" in line and "Capability," in line for line in added))


if __name__ == "__main__":
    unittest.main()
