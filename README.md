<!-- SPDX-License-Identifier: Apache-2.0 -->
# Lenovo Tab P11 Pro (`TB-J706F`) — Local Manifest

[J706F.xml](J706F.xml) configures a **LineageOS 24.0 (Android 17)** workspace for the Lenovo Tab P11 Pro Wi-Fi (`TB-J706F`), pairing the device tree, Revanta kernel (`4.14.357.revanta.2026.12.32` standalone / `4.14.357-revanta.2026.12.32` ROM release), and required upstream platform revisions.

## Prerequisites

- **Git** 2.47.3 or newer (required for SHA-256 repositories)
- **repo** 2.54 or newer
- **Python** 3.11 or newer

> The platform repositories use Git SHA-1 while the `TB-J706F` device and kernel repositories use Git SHA-256. Keep them in the split sync flow below.

## Sync & Apply Platform Patches

Start in an empty Android build directory with `MANIFEST_DIR` set to the absolute path of this repository (outside the Android root):

```bash
set -e
repo init -u https://github.com/LineageOS/android.git -b lineage-24.0 --git-lfs
mkdir -p .repo/local_manifests

# 1. Extract platform overrides for repo (SHA-1) and sync
python3 -B - "${MANIFEST_DIR:?}/J706F.xml" <<'PY'
import sys, xml.etree.ElementTree as ET
root = ET.parse(sys.argv[1]).getroot()
platform = ET.Element("manifest")
platform.extend(root.findall("extend-project"))
ET.ElementTree(platform).write(".repo/local_manifests/J706F-platform.xml")
PY
repo sync -c -j8

# 2. Clone and check out pinned SHA-256 device and kernel trees
python3 -B - "$MANIFEST_DIR/J706F.xml" <<'PY'
import subprocess, sys, xml.etree.ElementTree as ET
root = ET.parse(sys.argv[1]).getroot()
for p in root.findall("project"):
    path = p.get("path")
    url = root.find("remote").get("fetch") + p.get("name") + ".git"
    subprocess.run(["git", "clone", "--no-checkout", "-b", "next", url, path], check=True)
    subprocess.run(["git", "-C", path, "checkout", "--detach", p.get("revision")], check=True)
PY

# 3. Preflight check and apply local platform patches
python3 -B "$MANIFEST_DIR/apply_platform.py"
python3 -B "$MANIFEST_DIR/apply_platform.py" --apply
```

Continue with the [device tree build guide](https://github.com/DegreeCode/android_device_lenovo_TB-J706F/blob/next/README.md) to extract S630601 ROW vendor files, build the ROM, and install/preserve GApps via `addon.d`.

## Included Patches (`patches/`)

`apply_platform.py` validates every preimage in a temporary Git index, applies patches atomically with rollback on failure, and also integrates the kernel-hosted ART userfaultfd GC and Connectivity BPF backports.

| Category | Patches | Purpose |
| --- | --- | --- |
| Display & Scroll | `display.patch`, `short_buffer_waits.patch`, `scroll_tail.patch`, `brightness.patch` | HWC UBWC alignment usage bits, 60 Hz short-wait buffer-stuffing recovery with unshifted batched input, delayed-UP fling fallback (360 ms hint), linear brightness control |
| Power & Network | `interaction_placement.patch`, `adb_discovery.patch`, `network_refresh.patch`, `gauge.patch` | 720 ms `INTERACTION_PLACEMENT` Power HAL hint, screen-off ADB multicast lock release, Settings Wi-Fi pane refresh fix, external BQ27541 fuel gauge & USB presence reporting |
| Audio & Media | `audio.patch`, `dms_foundation.patch`, `bluetooth.patch` | Quad CS35L41 DSP `CH_BAL` 4-way speaker rotation, legacy LP64 Stagefright `AHandler` compatibility for ROW Dolby service, Bluetooth HFP/SCO relay diagnostics |
| Sensors & System | `sensors.patch`, `axes.patch`, `bootctrl.patch`, `recovery.patch`, `zygote.patch` | HIDL 2.1 Multi-HAL sensor binding, landscape SSC sensor axis mapping, CAF Boot Control service startup, Lineage Recovery F2FS/metadata map, Zygote capability drop |
| Settings & UI | `revanta_settings.patch`, `settingslib.patch`, `notifications.patch`, `statusbar_tint.patch`, `volume_steps.patch`, `volume_haptics.patch`, `launcher_haptics.patch` | Device settings categories, off-UI-thread Wi-Fi MAC lookup, tablet status bar & notification layout, configurable volume steps, haptic cleanup |

## Offline Verification & Export

- **Host unit tests:** `python3 -B -m unittest discover -v` (runs Java and Kotlin patch tests automatically when `java`, `javac`, and `kotlinc` are on `PATH`).
- **Source archive export:** Validate or export committed `device` and `kernel` archives against a flattened LineageOS manifest (`repo manifest -r -o "$BASE_MANIFEST"`):
  ```bash
  python3 -B "$MANIFEST_DIR/prepare.py" --source-root "$SOURCES" --base "$BASE_MANIFEST" --export "$EXPORT"
  (cd "$EXPORT" && sha256sum -c SHA256SUMS)
  ```
- **Standalone patch bundle:** Export unified Git diffs and `series.json` outside the Android root with:
  ```bash
  python3 -B "$MANIFEST_DIR/apply_platform.py" --root "$ANDROID_BUILD_TOP" --bundle "$BUNDLE"
  ```

## License

Licensed under the [Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for attribution notices.
