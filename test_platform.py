# SPDX-License-Identifier: Apache-2.0
"""Exercise Git preflight and rollback on disposable trees without commits."""
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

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

    def test_dms_foundation_is_a_separate_lp64_variant(self):
        self.assertIn("frameworks/av", prepare.PLATFORM)
        self.assertIn('"frameworks/av": [HERE / "patches/dms_foundation.patch"]',
                      (prepare.HERE / "apply_platform.py").read_text())
        text = self.patch("dms_foundation.patch").read_text()
        additions = "\n".join(line[1:] for line in text.splitlines()
                              if line.startswith("+") and not line.startswith("+++"))
        self.assertEqual(additions.count("-DJ706F_DMS_LEGACY_AHANDLER"), 1)
        self.assertIn('name: "libstagefright_dms_legacy"', additions)
        self.assertIn('compile_multilib: "64"', additions)
        self.assertIn('defaults: ["libstagefright_foundation_defaults"]', additions)
        self.assertIn('static_assert(sizeof(AHandler) == 0x58)', additions)
        self.assertIn("uint32_t mMessageCounter;", additions)
        self.assertIn("static_cast<uint64_t>(handler->mMessageCounter)", additions)
        self.assertNotIn("cfi: false", additions)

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

    def framework_diff(self, name, *targets, new_files=()):
        path = self.patch(name)
        data = path.read_bytes()
        self.assertEqual(path.stat().st_mode & 0o7777, 0o644)
        self.assertEqual(data, data.rstrip() + b"\n")
        self.assertNotIn(b"\r", data)
        self.assertNotIn(b"\\ No newline at end of file", data)
        stats = git(prepare.HERE, "apply", "--numstat", "--whitespace=error-all", path)
        self.assertEqual([row.split("\t")[2] for row in stats.decode().splitlines()], list(targets))
        prefix, *sections = data.decode().split("diff --git ")
        self.assertEqual(prefix, "")
        self.assertEqual(len(sections), len(targets))
        for target, section in zip(targets, sections):
            self.assertTrue(section.startswith(f"a/{target} b/{target}\n"))
            if target in new_files:
                self.assertRegex(section, r"\nnew file mode 100644\nindex 0{40}\.\.[0-9a-f]{40}\n")
                self.assertIn(f"--- /dev/null\n+++ b/{target}\n@@ -0,0 +1,", section)
                continue
            self.assertRegex(section, r"\nindex [0-9a-f]{40}\.\.[0-9a-f]{40} 100644\n")
            self.assertIn(f"--- a/{target}\n+++ b/{target}\n@@ ", section)
        return sections

    @staticmethod
    def additions(section):
        return "\n".join(line[1:].strip() for line in section.splitlines()
                         if line.startswith("+") and not line.startswith("+++"))

    def test_scoped_interaction_and_wifi_patches(self):
        script = (prepare.HERE / "apply_platform.py").read_text()
        self.assertIn("hardware/lineage/interfaces", prepare.PLATFORM)
        self.assertIn('"hardware/lineage/interfaces": [HERE / "patches/interaction_placement.patch"]',
                      script)
        self.framework_diff("interaction_placement.patch",
                            "power-libperfmgr/aidl/InteractionHandler.cpp")
        self.assertIn('"patches/scroll_tail.patch"', script)
        self.framework_diff("scroll_tail.patch",
                            "services/core/java/com/android/server/wm/SystemGesturesPointerEventListener.java")
        self.assertIn('"patches/adb_discovery.patch"', script)
        services = "services/core/java/com/android/server/adb/"
        self.framework_diff("adb_discovery.patch", services + "AdbDebuggingManager.java",
                            services + "AdbdIServicesManager.java",
                            services + "AdbdServicesManager.java")

    def test_repeated_release_waits_keep_stock_recovery(self):
        self.assertIn('"patches/short_buffer_waits.patch"',
                      (prepare.HERE / "apply_platform.py").read_text())
        choreographer, root = self.framework_diff(
            "short_buffer_waits.patch", "core/java/android/view/Choreographer.java",
            "core/java/android/view/ViewRootImpl.java")
        code = self.additions(choreographer)
        # Wiring and cross-thread contracts outside the host's simulated frame loop.
        self.assertIn("volatile long mLastFrameIntervalNanos", code)
        self.assertIn("volatile long mCommitted", code)
        self.assertRegex(code, r"synchronized void publishRelease\(")
        self.assertRegex(code, r"synchronized \w+ consumeRelease\(")
        self.assertNotIn("RecoveryAction.DELAY_FRAME", code)
        self.assertNotIn("scheduleVsync", code)
        self.assertRegex(choreographer, r"inputVsyncNanos = frameTimeNanos;\n"
                         r" +frameTimeNanos -= frameIntervalNanos;")
        self.assertRegex(root, r"duration -> choreographer.onWaitForBufferRelease"
                         r"\(duration, releaseSource\)")
        self.assertLess(root.index("noteRootDraw(mReleaseSource, timeNs)"),
                        root.index("mThreadedRenderer.draw("))
        self.assertIn("registerRtFrameCallback(mReleaseSource)", root)

    def test_revanta_settings_entries(self):
        self.assertIn("packages/apps/Settings", prepare.PLATFORM)
        script = (prepare.HERE / "apply_platform.py").read_text()
        entries = script.split('"packages/apps/Settings": [', 1)[1].split("]", 1)[0]
        self.assertIn('HERE / "patches/revanta_settings.patch"', entries)
        self.assertIn('HERE / "patches/network_refresh.patch"', entries)
        self.framework_diff("network_refresh.patch",
                            "src/com/android/settings/network/InternetPreferenceRepository.kt")
        drawable = "res/drawable/ic_revanta_ram_expansion.xml"
        icon, ko, en, sound, system, desktop = self.framework_diff(
            "revanta_settings.patch", drawable, "res/values-ko/cm_strings.xml", "res/values/cm_strings.xml",
            "res/xml/sound_settings.xml", "res/xml/system_dashboard_fragment.xml",
            "res/xml/system_dashboard_fragment_desktop.xml", new_files=(drawable,))
        android = "{http://schemas.android.com/apk/res/android}"
        vector = ET.fromstring(self.additions(icon))
        self.assertEqual(vector.tag, "vector")
        for axis in ("width", "height"):
            self.assertEqual(vector.get(android + axis), "24dp")
        self.assertEqual(vector.get(android + "tint"), "?android:attr/colorControlNormal")
        self.assertTrue(vector.findall("path"))
        for path in vector.findall("path"):
            self.assertTrue(path.get(android + "pathData"))
        names = lambda block: re.findall(r'<string name="(revanta_\w+)"', self.additions(block))
        self.assertEqual(len(names(en)), 7)
        self.assertCountEqual(names(ko), names(en))

        def preference(block):
            root = ET.fromstring(
                '<root xmlns:android="http://schemas.android.com/apk/res/android" '
                'xmlns:settings="http://schemas.android.com/apk/res-auto">'
                + self.additions(block) + '</root>')
            self.assertEqual(len(root), 1)
            return root[0]

        audio = preference(sound)
        self.assertEqual(audio.tag, "PreferenceCategory")
        self.assertEqual(audio.get(android + "key"), "revanta_sound_category")
        self.assertEqual(len(audio.findall(".//intent")), 2)
        self.assertEqual([row.get(android + "key") for row in audio],
                         ["revanta_dolby", "revanta_volume_steps"])
        for row, suffix in zip(audio, ("dolby.DolbyActivity", "tuning.VolumeStepsActivity")):
            self.assertNotIn(android + "icon", row.attrib)
            self.assertEqual(row.get("{http://schemas.android.com/apk/res-auto}iconSpaceReserved"), "false")
            self.assertEqual(row.find("intent").get(android + "targetClass"),
                             "io.github.degreecode.revanta." + suffix)
        for block in (system, desktop):
            ram = preference(block)
            self.assertEqual(len(ram.findall("intent")), 1)
            self.assertEqual(ram.get(android + "key"), "revanta_ram_expansion")
            self.assertEqual(ram.get(android + "icon"), "@drawable/ic_revanta_ram_expansion")
            self.assertEqual(ram.find("intent").get(android + "targetClass"),
                             "io.github.degreecode.revanta.tuning.RamExpansionActivity")

    def test_normal_health_loop_gates_hvdcp_on_physical_presence(self):
        service, section = self.framework_diff("gauge.patch", "aidl/android.hardware.health-service.qti.rc",
                                               "aidl/main.cpp")
        self.assertEqual(self.additions(service), "group system wakelock")
        code = self.additions(section)
        self.assertIn("config->batteryChargeCounterPath = android::String8(remaining)", code)
        self.assertIn('"/sys/class/power_supply/usb/present"', code)
        self.assertNotIn("/usb/online", code)
        self.assertIn("health_->OnHealthInfoChanged(info)", code)
        self.assertIn("if (argc < 2 || argv[1] != gChargerArg)", code)
        self.assertIn("std::make_shared<HalHealthLoop>(binder, callback)", code)
        self.assertIn('property_set("vendor.j706f.hvdcp.present"', code)
        self.assertNotRegex(code, r"(?:timerfd_create|usleep|sleep_for|WAKE_ALARM|ctl\.stop)")
        # No falling edge on a missing node, an input current limit or an
        # interrupted handshake. Only the confirmed absent path can stop it.
        wait = code[code.index("int OnPrepareToWait()"):code.index("static int usbPresent()")]
        self.assertEqual(wait.count("publish(false)"), 1)
        self.assertRegex(wait, r"(?s)if \(present < 0\).*?return 5000;.*?if \(present\).*?"
                         r"return publish\(true\);.*?if \(!detaching_\).*?"
                         r"std::chrono::seconds\(3\).*?if \(now < deadline_\).*?return publish\(false\);")
        self.assertIn('property_get("init.svc.vendor.hvdcp_opti"', code)
        self.assertIn('if (!strcmp(state, "stopped")) {\nif (releaseOrphans())', code)
        self.assertCountEqual(re.findall(r'name != "CHG_PLCY_(\w+)_WL"', code),
                              ["MAIN", "CTM", "HVDCP2", "STD_PD", "CP", "SOH"])

    def test_brightness_linear_conversion_and_live_percentage(self):
        core, lib, interactor, slider, display = self.framework_diff(
            "brightness.patch",
            "core/java/com/android/internal/display/BrightnessUtils.java",
            "packages/SettingsLib/DisplayUtils/src/com/android/settingslib/display/BrightnessUtils.java",
            "packages/SystemUI/pods/brightness/src/main/domain/interactor/ScreenBrightnessInteractorImpl.kt",
            "packages/SystemUI/src/com/android/systemui/brightness/ui/compose/BrightnessSlider.kt",
            "services/core/java/com/android/server/display/DisplayManagerService.java",
        )
        for section in (lib, core):
            self.assertIn('SystemProperties.getBoolean("sys.brightness.disable_gamma_conversion", true)',
                          self.additions(section))
        self.assertEqual(self.additions(core).count(
            "Float.isFinite(val) ? MathUtils.constrain(val, 0f, 1f) : 0f"), 2)
        settings = self.additions(lib)
        self.assertEqual(settings.count("max <= min"), 3)
        self.assertEqual(settings.count("!Float.isFinite(max - min)"), 2)
        self.assertIn("!Float.isFinite(val)) {\nreturn GAMMA_SPACE_MIN;", settings)
        self.assertEqual(settings.count("MathUtils.constrain(normalizedVal, 0f, 1f)"), 2)
        self.assertIn("MathUtils.constrain(MathUtils.norm(min, max, val), 0f, 1f)", settings)

        service = self.additions(display)
        for fragment in (
            "brightness = MathUtils.constrain(brightness, PowerManager.BRIGHTNESS_MIN,",
            "!Float.isFinite(brightness)", "!Float.isFinite(value) || value < 0 || value > 100",
            "Float.isFinite(info.brightnessMinimum)", "Float.isFinite(info.brightnessMaximum)",
            "info.brightnessMaximum > info.brightnessMinimum", "value / 100f",
            "!Float.isFinite(info.brightness)", "MathUtils.norm(info.brightnessMinimum,",
            "info.brightnessMaximum, info.brightness)", "MathUtils.constrain(fraction, 0f, 1f) * 100f",
        ):
            self.assertIn(fragment, service)
        self.assertEqual(service.count("!hasValidBrightnessRange(info)"), 2)
        self.assertNotIn("BrightnessUtils.convert", service)
        self.assertIn("-                    float linearBrightness = BrightnessUtils.convertGammaToLinear", display)
        self.assertIn("-                    float gammaBrightness = BrightnessUtils.convertLinearToGamma", display)

        mapping = self.additions(interactor)
        self.assertEqual(mapping.count("!(span > 0f) || !span.isFinite()"), 2)
        self.assertIn("!floatValue.isFinite()) return minGammaBrightness", mapping)
        self.assertIn("(value - minGammaBrightness.value).toFloat() /", mapping)
        self.assertIn("bounds.first.floatValue + fraction * span", mapping)
        self.assertIn("((floatValue - min.floatValue) / span).coerceIn(0f, 1f)", mapping)
        self.assertIn("(fraction * (maxGammaBrightness.value - minGammaBrightness.value)).roundToInt()", mapping)

        for removed in (
            "-import androidx.compose.foundation.gestures.Orientation",
            "-import com.android.systemui.haptics.slider.SeekableSliderTrackerConfig",
            "-import com.android.systemui.haptics.slider.SliderHapticFeedbackConfig",
            "-import com.android.systemui.lifecycle.rememberViewModel",
            "-    val hapticsViewModel: SliderHapticsViewModel =",
            '-        rememberViewModel(traceName = "SliderHapticsViewModel") {',
            "-            hapticsViewModelFactory.create(",
            "-                        hapticsViewModel.onValueChange(it)",
            "-                        hapticsViewModel.onValueChangeEnded()",
        ):
            self.assertIn(removed + "\n", slider)
        live = self.additions(slider)
        self.assertNotIn("haptic", live.lower())
        self.assertNotRegex(slider, r"(?m)^-\s*(hapticsViewModelFactory:|onDrag\(|onStop\()")
        self.assertIn("(value - valueRange.first).toFloat() / span", live)
        self.assertIn(".sliderPercentage { fraction }", live)
        self.assertIn("NumberFormat.getPercentInstance()", live)
        self.assertIn("Text(\ntext = percentFormat.format(fraction.toDouble())", live)
        self.assertIn("Modifier.widthIn(min = 42.dp).clearAndSetSemantics {}", live)
        self.assertIn("maxLines = 1,\nsoftWrap = false,", live)
        self.assertLess(slider.index("text = percentFormat.format"), slider.index("drawAutoBrightnessButton("))

    def test_volume_haptics_and_numeric_levels(self):
        panel, dialog = self.framework_diff(
            "volume_haptics.patch",
            "packages/SystemUI/compose/features/src/com/android/systemui/volume/panel/component/volume/ui/composable/VolumeSlider.kt",
            "packages/SystemUI/src/com/android/systemui/volume/dialog/sliders/ui/VolumeDialogSliderViewBinder.kt",
        )
        for section, model, level in ((panel, "state", "current"), (dialog, "sliderStateModel", "level")):
            added = self.additions(section)
            self.assertEqual(added.count("haptics = Haptics.Disabled,"), 1)
            self.assertNotRegex(added, r"Haptics.Enabled|hapticsViewModelFactory|VolumeHapticsConfigsProvider")
            self.assertRegex(section, r"(?m)^-\s*Haptics\.Enabled\(")
            self.assertRegex(section, r"(?m)^-\s*VolumeHapticsConfigsProvider\.continuousConfigs\(")
            self.assertNotRegex(section, r"(?m)^-\s*(private val )?hapticsViewModelFactory:")
            self.assertIn("maxLines = 1,\nsoftWrap = false,", added)
            self.assertIn("import kotlin.math.roundToInt", added)
            self.assertIn(
                f"val rawValue = {model}.value\nval valueRange = {model}.valueRange\n"
                "val valid =\nrawValue.isFinite() &&\n!valueRange.isEmpty() &&\n"
                "valueRange.start.isFinite() &&\nvalueRange.endInclusive.isFinite()\n"
                f"val {level} = if (valid) rawValue.coerceIn(valueRange).roundToInt() else 0",
                added,
            )
            self.assertEqual(added.count(".coerceIn("), 1)
            self.assertIn("val enabled = valid &&", added)
            self.assertIn("value = if (valid) rawValue else 0f,\n"
                          "valueRange = if (valid) valueRange else 0f..1f,", added)
            self.assertIn("isEnabled = enabled,", added)
        binder = self.additions(dialog)
        self.assertIn("text = level.toString()", binder)
        self.assertIn("Column(modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally) {\n"
                      "levelLabel()\nslider(Modifier.weight(1f))", binder)
        self.assertIn("Row(modifier.fillMaxSize(), verticalAlignment = Alignment.CenterVertically) {\n"
                      "slider(Modifier.weight(1f))\nlevelLabel()", binder)
        self.assertIn("sliderModifier.pointerInput(Unit)", binder)
        self.assertIn("viewModel.onTouchEvent(awaitPointerEvent())", binder)
        self.assertIn("viewModel.setStreamVolume(value, true)", binder)
        label = self.additions(panel)
        self.assertIn("horizontalArrangement = Arrangement.SpaceBetween", label)
        self.assertIn("text = state.label", label)
        self.assertIn("if (state !is SliderState.Empty) {\nVolumeLevel(current, max)", label)
        self.assertIn("if (!showLabel) {\nVolumeLevel(current, max)", label)
        self.assertIn("val max = if (valid) valueRange.endInclusive.roundToInt() else 0", label)
        self.assertIn('text = "$current/$max"', label)

    def test_statusbar_tint_updates_and_bounds(self):
        ui = "packages/SystemUI/src/com/android/systemui/"
        bar = ui + "statusbar/"
        battery = bar + "pipeline/battery/ui/composable/"
        shade, binder, dispatcher, keyguard, transitions, row, icon = map(self.additions, self.framework_diff(
            "statusbar_tint.patch",
            ui + "shade/ShadeHeaderController.kt",
            bar + "notification/icon/ui/viewbinder/StatusBarIconViewBinder.kt",
            bar + "phone/DarkIconDispatcherImpl.java",
            bar + "phone/KeyguardStatusBarView.java",
            bar + "phone/LightBarTransitionsController.java",
            battery + "BatteryWithPercent.kt",
            battery + "UnifiedBattery.kt",
        ))
        self.assertIn("for (Rect area : mTintAreas) {\nareas.add(new Rect(area));", dispatcher)
        self.assertIn("new DarkChange(areas, mDarkIntensity, mIconTint)", dispatcher)
        self.assertIn("mMainHandler.removeCallbacks(mTransitionDeferringDoneRunnable)", transitions)
        self.assertIn("mTintAnimator.cancel();\nmTintAnimator = null;", transitions)
        self.assertEqual(transitions.count("cancelTintChange();"), 4)
        self.assertEqual(transitions.count("mTintChangePending = false;"), 2)
        self.assertIn("mDarkIntensity == targetDarkIntensity", transitions)
        self.assertIn("|| (mTintAnimator != null && mTintAnimator.isStarted())", transitions)
        self.assertIn("luminance < 0.5f ? 1f : 0f", keyguard)
        self.assertIn("userSwitcherName.setTextColor(iconColor)", keyguard)
        self.assertIn("MutableStateFlow(android.graphics.Color.luminance(getFgColor()) >= 0.5f)", shade)
        self.assertEqual(shade.count("batteryDarkTheme.value = android.graphics.Color.luminance(fgColor) >= 0.5f"), 2)
        self.assertIn("val darkTheme by batteryDarkTheme.collectAsStateWithLifecycle()", shade)
        self.assertIn("isDarkProvider = { IsAreaDark { darkTheme } }", shade)
        self.assertIn("val tint = colors.staticDrawableColor(view.viewBoundsOnScreen())", binder)
        self.assertIn("view.staticDrawableColor = if (isColorized) tint else NO_COLOR", binder)
        self.assertIn("view.setDecorColor(tint)", binder)
        self.assertIn("latestColors?.let(::applyColors)", binder)
        self.assertIn("view.addOnLayoutChangeListener(listener)\ntry {", binder)
        self.assertIn("latestColors = colors\napplyColors(colors)", binder)
        self.assertIn("} finally {\nview.removeOnLayoutChangeListener(listener)", binder)
        self.assertIn("boundsOverride = bounds,", row)
        self.assertIn("boundsOverride: Rect? = null,", icon)
        self.assertIn("isDarkProvider().isDarkTheme(boundsOverride ?: bounds)", icon)

    def test_volume_steps_defaults_and_saved_device_migration(self):
        audio, = self.framework_diff("volume_steps.patch",
                                     "services/core/java/com/android/server/audio/AudioService.java")
        added = self.additions(audio)
        limits = dict(music=60, alarm=30, ring=30, notification=30, voice_call=20, system=30)
        self.assertEqual(added.count("configureVolumeSteps(AudioSystem."), len(limits))
        for stream, limit in limits.items():
            self.assertIn(f'configureVolumeSteps(AudioSystem.STREAM_{stream.upper()}, '
                          f'"j706f_vol_steps_{stream}", {limit});', added)
        self.assertLess(audio.index("DEFAULT_STREAM_VOLUME[streams[s]] = defaultVol;"),
                        audio.index("configureVolumeSteps(AudioSystem.STREAM_MUSIC"))
        self.assertLess(audio.index("configureVolumeSteps(AudioSystem.STREAM_SYSTEM"),
                        audio.index("createAudioSystemThread();"))
        self.assertIn(
            "final int userId = (stream == AudioSystem.STREAM_MUSIC && !isPlatformAutomotive())\n"
            "? UserHandle.USER_SYSTEM : UserHandle.USER_CURRENT;\n"
            "final int requested = mSettings.getSystemIntForUser(mContentResolver, key, UNSET_INDEX,\n"
            "userId);", added)
        self.assertIn(
            "private static int scaleVolumeSteps(int index, int min, int oldMax, int newMax) {\n"
            "if (oldMax <= min || newMax <= min) return min;\n"
            "final int clamped = Math.max(min, Math.min(oldMax, index));\n"
            "final int scaled = min + Math.round(\n"
            "(clamped - min) * (float) (newMax - min) / (oldMax - min));\n"
            "return Math.max(min, Math.min(newMax, scaled));\n}", added)
        for fragment in (
            "mStockVolumeSteps.put(stream, stockMax)", "requested == UNSET_INDEX",
            "Math.max(5, Math.min(requested, limit))", "MAX_STREAM_VOLUME[stream] = max;",
            "if (defaultIndex != UNSET_INDEX)",
            "DEFAULT_STREAM_VOLUME[stream] = scaleVolumeSteps(defaultIndex,\nMIN_STREAM_VOLUME[stream], stockMax, max)",
            "userId = getVolumePersistenceUserId()",
            "sStreamVolumeAlias.get(mStreamType, -1) == mStreamType",
            '"j706f_vol_steps_applied_" + mStreamType', "appliedMax > 0 ? appliedMax : stockMax",
            "Math.max(oldMax, MAX_STREAM_VOLUME[AudioSystem.STREAM_BLUETOOTH_SCO])",
            "ownsLevels && appliedMax != newMax", "name = getSettingNameForDevice(device)",
            "if (index == UNSET_INDEX)", "index = defaultIndex;", "oldMax != storedMax",
            "scaleVolumeSteps(index, mIndexMin / 10,\noldMax, storedMax)",
            "changes.put(name, new Pair<>(index, scaled))", "index = scaled;",
            "written == changes.size() && mSettings.putSystemIntForUser(",
            "mContentResolver, appliedKey, newMax, userId", "changes.valueAt(i).first, userId",
        ):
            self.assertIn(fragment, added)
        self.assertLess(added.index("changes.valueAt(written).second, userId"),
                        added.index("mContentResolver, appliedKey, newMax, userId"))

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
        self.assertIn("mixer_ctl_get_type(controls[i]) != MIXER_CTL_TYPE_BYTE", patch_text)
        self.assertIn("mixer_ctl_get_num_values(controls[i]) != sizeof(old)", patch_text)
        self.assertIn("mixer_ctl_get_array(ctl, check, sizeof(check))", patch_text)
        self.assertIn("!memcmp(check, bal, sizeof(check))", patch_text)
        self.assertIn("previous & (1U << i)", patch_text)
        self.assertNotIn("AMP PCM Gain", patch_text)
        self.assertNotIn("CAL_R", patch_text)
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
