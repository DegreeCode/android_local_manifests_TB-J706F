# SPDX-License-Identifier: Apache-2.0
"""Exercise Git preflight and rollback on disposable trees without commits."""
from pathlib import Path
import re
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

    def test_brightness_patch_removes_slider_haptics_and_preserves_linear_mapping(self):
        path = self.patch("brightness.patch")
        text = path.read_text()
        self.assertEqual(path.stat().st_mode & 0o777, 0o644)
        self.assertEqual(text.count("diff --git "), 2)
        files = [line.removeprefix("diff --git a/").split(" b/")[0]
                 for line in text.splitlines() if line.startswith("diff --git a/")]
        self.assertEqual(files, [
            "packages/SystemUI/pods/brightness/src/main/domain/interactor/ScreenBrightnessInteractorImpl.kt",
            "packages/SystemUI/src/com/android/systemui/brightness/ui/compose/BrightnessSlider.kt",
        ])
        for line in (
            "+        // Map the slider to the same fraction of the usable panel range in both directions.",
            "+        val fraction = (value - minGammaBrightness.value).toFloat() /",
            "+            (maxGammaBrightness.value - minGammaBrightness.value)",
            "+            bounds.first.floatValue + fraction * (bounds.second.floatValue - bounds.first.floatValue)",
            "+        val span = max.floatValue - min.floatValue",
            "+        if (span <= 0f || !floatValue.isFinite()) return minGammaBrightness",
            "+        val fraction = ((floatValue - min.floatValue) / span).coerceIn(0f, 1f)",
        ):
            self.assertIn(line + "\n", text)
        split = text.index("diff --git a/packages/SystemUI/src/com/android/systemui/brightness/ui/compose/BrightnessSlider.kt")
        slider = text[split:]
        for line in (
            "-import androidx.compose.foundation.gestures.Orientation",
            "-import com.android.systemui.haptics.slider.SeekableSliderTrackerConfig",
            "-import com.android.systemui.haptics.slider.SliderHapticFeedbackConfig",
            "-import com.android.systemui.lifecycle.rememberViewModel",
            "-    val hapticsViewModel: SliderHapticsViewModel =",
            "-        rememberViewModel(traceName = \"SliderHapticsViewModel\") {",
            "-            hapticsViewModelFactory.create(",
            "-                        hapticsViewModel.onValueChange(it)",
            "-                        hapticsViewModel.onValueChangeEnded()",
        ):
            self.assertIn(line + "\n", slider)
        added = [line for line in slider.splitlines()
                 if line.startswith("+") and not line.startswith("+++")]
        self.assertEqual(added, [])
        self.assertNotIn("-    hapticsViewModelFactory: SliderHapticsViewModel.Factory,", slider)
        self.assertNotIn("-                        onDrag(value)", slider)
        self.assertNotIn("-                        onStop(value)", slider)

    def test_volume_haptics_patch_disables_both_sliders(self):
        path = self.patch("volume_haptics.patch")
        text = path.read_text()
        self.assertEqual(path.stat().st_mode & 0o777, 0o644)
        self.assertEqual(text.count("diff --git "), 2)
        files = [line.removeprefix("diff --git a/").split(" b/")[0]
                 for line in text.splitlines() if line.startswith("diff --git a/")]
        self.assertCountEqual(files, [
            "packages/SystemUI/compose/features/src/com/android/systemui/volume/panel/component/volume/ui/composable/VolumeSlider.kt",
            "packages/SystemUI/src/com/android/systemui/volume/dialog/sliders/ui/VolumeDialogSliderViewBinder.kt",
        ])
        for line in (
            "+                    haptics = Haptics.Disabled,",
            "+        haptics = Haptics.Disabled,",
            "-                    haptics =",
            "-                        hapticsViewModelFactory?.let {",
            "-            Haptics.Enabled(",
            "-                                    VolumeHapticsConfigsProvider.continuousConfigs(",
            "-                    VolumeHapticsConfigsProvider.continuousConfigs(SliderHapticFeedbackFilter()),",
        ):
            self.assertIn(line + "\n", text)
        added = [line for line in text.splitlines()
                 if line.startswith("+") and not line.startswith("+++")]
        self.assertFalse(any("Haptics.Enabled" in line or "hapticsViewModelFactory" in line
                             for line in added))
        self.assertNotIn("-    hapticsViewModelFactory: SliderHapticsViewModel.Factory?,", text)
        self.assertNotIn("-    private val hapticsViewModelFactory: SliderHapticsViewModel.Factory,", text)
        self.assertTrue(text.endswith("\n"))
        self.assertNotIn("\\ No newline at end of file", text)

    def test_launcher_haptics_patch_removes_all_apps_haptics(self):
        path = self.patch("launcher_haptics.patch")
        text = path.read_text()
        self.assertEqual(path.stat().st_mode & 0o777, 0o644)
        self.assertEqual(text.count("diff --git "), 1)
        target = "src/com/android/launcher3/allapps/AllAppsTransitionController.java"
        self.assertTrue(text.startswith(f"diff --git a/{target} b/{target}\n"))
        for line in (
            "-import android.view.HapticFeedbackConstants;",
            "-import com.android.launcher3.Flags;",
            "-import com.android.launcher3.util.MSDLPlayerWrapper;",
            "-import com.google.android.msdl.data.model.MSDLToken;",
            "-    private final MSDLPlayerWrapper mMSDLPlayerWrapper;",
            "-        mMSDLPlayerWrapper = MSDLPlayerWrapper.INSTANCE.get(mLauncher.getApplicationContext());",
            "-        // This controls both haptics for tapping on QSB and going to all apps.",
            "-        if (ALL_APPS.equals(toState) && mLauncher.isInState(NORMAL)) {",
            "-                    mMSDLPlayerWrapper.playToken(MSDLToken.SWIPE_THRESHOLD_INDICATOR);",
            "-                    mMSDLPlayerWrapper.playToken(MSDLToken.TAP_HIGH_EMPHASIS);",
            "-                mLauncher.getAppsView().performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY,",
            "-                        HapticFeedbackConstants.FLAG_IGNORE_VIEW_SETTING);",
        ):
            self.assertIn(line + "\n", text)
        added = [line for line in text.splitlines()
                 if line.startswith("+") and not line.startswith("+++")]
        self.assertEqual(added, [])
        self.assertTrue(text.endswith("\n"))
        self.assertNotIn("\\ No newline at end of file", text)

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

    def test_bluetooth_patch_preserves_relay_and_adds_bt42_guards(self):
        path = self.patch("bluetooth.patch")
        text = path.read_text()
        self.assertEqual(path.stat().st_mode & 0o777, 0o644)
        self.assertTrue(text.startswith(
            "diff --git a/system/stack/btm/btm_sco.cc b/system/stack/btm/btm_sco.cc\n"))
        self.assertEqual(text.count("diff --git "), 4)
        files = [line.removeprefix("diff --git a/").split(" b/")[0]
                 for line in text.splitlines() if line.startswith("diff --git a/")]
        self.assertCountEqual(files, [
            "system/stack/btm/btm_sco.cc",
            "system/gd/hci/controller_impl.cc",
            "system/gd/hci/acl_manager/le_impl.h",
            "system/gd/hci/le_address_manager.cc",
        ])
        for line in (
            "+static void relay_sco_snapshot(const char* event, unsigned status) {",
            '+  log::debug("RevantaRelay event={} code=0x{:02x} connected={} distinct_peers={} hci_requested={}",',
            '+      relay_sco_snapshot("connected", 0);',
            '+  relay_sco_snapshot("command_failed", static_cast<unsigned>(hci_status));',
            '+  relay_sco_snapshot("setup_failed", static_cast<unsigned>(hci_status));',
            '+      relay_sco_snapshot("disconnected", static_cast<unsigned>(reason));',
            '+  relay_sco_snapshot("disconnected", static_cast<unsigned>(reason));',
            '+        relay_sco_snapshot("acl_removed", 0);',
            "+    if (local_version_information_.hci_version_ < HciVersion::V_5_0) {",
            "+      local_supported_commands_[35] &= 0x0f;",
            "+      local_supported_commands_[36] = 0;",
            "+      local_supported_commands_[37] = 0;",
            "+      local_supported_commands_[38] = 0;",
            "+      local_supported_commands_[39] = 0;",
            '+        log::info("Cleared Bluetooth 5.0 LE supported commands for HCI version {}",',
            "+    if (controller_.IsSupported(OpCode::LE_EXTENDED_CREATE_CONNECTION) &&",
            "+        controller_.SupportsBleExtendedAdvertising()) {",
            "+  if (supports_ble_privacy_ && controller_->IsSupported(OpCode::LE_SET_PRIVACY_MODE)) {",
        ):
            self.assertIn(line + "\n", text)
        self.assertTrue(text.endswith("\n"))
        self.assertNotIn("\\ No newline at end of file", text)


class AudioPatch(unittest.TestCase):
    def test_audio_patch_rotation_and_spkr_prot_hook(self):
        patch_text = (prepare.HERE / "patches/audio.patch").read_text()
        self.assertNotIn("speaker-reverse-", patch_text)
        self.assertIn('"SPK%d DSP1X protection cd CH_BAL"', patch_text)
        self.assertIn("mixer_get_ctl_by_name(adev->mixer, name)", patch_text)
        self.assertIn("mixer_ctl_set_array(ctl, bal, sizeof(bal))", patch_text)
        for pattern in (r"case 0:\s*\+?\s*default:\s*\+?\s*return 0x05;",
                        r"case 90:\s*\+?\s*return 0x09;",
                        r"case 180:\s*\+?\s*return 0x0A;",
                        r"case 270:\s*\+?\s*return 0x06;"):
            self.assertRegex(patch_text, pattern)

        helper = patch_text[patch_text.index("static bool j706f_is_speaker_snd_device"):
                            patch_text.index("static int s_j706f_rotation")]
        used = set(re.findall(r"SND_DEVICE_OUT_[A-Z0-9_]+", helper))
        self.assertEqual(used, {
            "SND_DEVICE_OUT_SPEAKER", "SND_DEVICE_OUT_SPEAKER_SAFE",
            "SND_DEVICE_OUT_SPEAKER_AND_BT_A2DP",
            "SND_DEVICE_OUT_SPEAKER_SAFE_AND_BT_A2DP",
        })

        hook = patch_text.index("+    if (j706f_is_speaker_snd_device(snd_device))")
        prot = patch_text.index("     if (platform_can_enable_spkr_prot_on_device(snd_device) &&")
        self.assertLess(hook, prot)
        self.assertIn("+        j706f_apply_speaker_rotation(adev);", patch_text[hook:prot])

        self.assertIn("-        bool reverse_speakers = false;", patch_text)
        self.assertIn("-            reverse_speakers = true;", patch_text)
        self.assertIn("+            s_j706f_rotation = val;", patch_text)
        self.assertIn("+            j706f_apply_speaker_rotation(adev);", patch_text)
        self.assertIn("-                platform_check_and_set_swap_lr_channels(adev, reverse_speakers);", patch_text)
        self.assertIn("+                platform_check_and_set_swap_lr_channels(adev, false);", patch_text)
        added = "\n".join(line for line in patch_text.splitlines() if line.startswith("+"))
        self.assertNotIn("reverse_speakers", added)


if __name__ == "__main__":
    unittest.main()
