<!-- SPDX-License-Identifier: Apache-2.0 -->
# Lenovo TB-J706F local manifest

[J706F.xml](J706F.xml) selects the Wi-Fi device tree, kernel, ART,
Bluetooth, Connectivity, system/bpf, system/zygote, frameworks/base, hardware/interfaces,
CAF SM8150 audio and display, CAF Boot Control, QTI healthd-ext and
Lineage Recovery for LineageOS 24.0 (Android 17). The remaining platform
projects follow the base manifest. Vendor files come from a local ROW dump.

## Sync

The device and kernel repositories use Git SHA-256. The platform uses
SHA-1. For the split checkout below use Git 2.47.3 or newer, repo 2.54 or
newer and Python 3.11 or newer. These are the baseline versions for this
procedure. [repo 2.54 recognizes 40-character revision IDs](https://github.com/GerritCodeReview/git-repo/blob/v2.54/git_config.py#L43).
Keep the two SHA-256 repositories under Git control. All three DegreeCode
repositories must be accessible to the builder.

Start in an empty Android root. Set `MANIFEST_DIR` to the absolute path
of this local-manifests checkout outside that root. Keep the generated
XML separate from the original. Do not install both in the same checkout.

```bash
set -e
git --version
repo version
repo init -u https://github.com/LineageOS/android.git -b lineage-24.0 --git-lfs
mkdir -p .repo/local_manifests
python3 -B - "${MANIFEST_DIR:?}/J706F.xml" <<'PY'
import sys
import xml.etree.ElementTree as ET
root = ET.parse(sys.argv[1]).getroot()
platform = ET.Element("manifest")
platform.extend(root.findall("extend-project"))
ET.ElementTree(platform).write(".repo/local_manifests/J706F-platform.xml")
PY
repo sync -c -j8
python3 -B - "$MANIFEST_DIR/J706F.xml" <<'PY'
import subprocess, sys
import xml.etree.ElementTree as ET
root = ET.parse(sys.argv[1]).getroot()
for p in root.findall("project"):
    path = p.get("path")
    url = root.find("remote").get("fetch") + p.get("name") + ".git"
    subprocess.run(["git", "clone", "--no-checkout", "-b", "next", url, path], check=True)
    subprocess.run(["git", "-C", path, "checkout", "--detach", p.get("revision")], check=True)
PY
```

On later updates regenerate the platform XML, sync the platform and
check out the corresponding device and kernel commits in clean trees.
Keep Git metadata for every pinned checkout. Before lunch, inspect and
apply the platform changes from the Android root.

```bash
python3 -B "$MANIFEST_DIR/apply_platform.py"
python3 -B "$MANIFEST_DIR/apply_platform.py" --apply
```

Follow the [device build instructions](https://github.com/DegreeCode/android_device_lenovo_TB-J706F/blob/next/README.md)
to extract the S630601 ROW vendor files, prepare the toolchain and check
the images. Repeating the integration on the same source tree is safe.
See the device README's **GApps installation and OTA preservation** section
for sideloading initial GApps in Lineage Recovery and preserving them via
`addon.d` across subsequent TWRP, ADB Sideload, and Android Updater OTAs.

## Offline verification and export

The kernel is Revanta `4.14.357.revanta.2026.12.30`. The ROM uses Clang 12,
XZ ramdisks and 44 signed modules built for `4.14.357-revanta.2026.12.30`.

Place the device and kernel Git repositories under `$SOURCES` in sibling
directories named `device` and `kernel`. The required `--base` argument
takes a flattened LineageOS manifest without the J706F projects. Generate it with
`repo manifest -r -o "$BASE_MANIFEST"` after syncing the platform. The
resolved platform commits must match J706F.xml. Validation accepts a base
with branch references before sync. Use a revision-locked base for export.

```bash
python3 -B "$MANIFEST_DIR/prepare.py" --source-root "$SOURCES" --base "$BASE_MANIFEST" --export "$EXPORT"
(cd "$EXPORT" && sha256sum -c SHA256SUMS)
```

Omit `--export` to validate only. Archives use committed Git objects and
omit Git metadata. Source integration needs the synced checkouts.

Maintain commit IDs only in `J706F.xml`. After changing a revision, verify
the pinned pair and run the platform preflight against a synced checkout.
The export reads committed files, so it excludes local device changes.

## Local patches and fork preparation

No forks are required for a local build. Run the two commands above from
the Android root after syncing. The applied changes stay in the affected
working trees, so review their local diffs before the next sync. Recheck
the sources after changing any pinned revision.

An optional patch bundle contains Git diffs, verification metadata
and documentation. A normal build reads the source patches directly.
Keep this archive separate from Android OTA packages.

The current manifest uses upstream LineageOS commits. The pinned kernel
supplies the ART and Connectivity patches under `scripts/tb-j706f/lineage24`.
This repository supplies Bluetooth, audio, display, Boot Control, recovery, sensors, SettingsLib and zygote patches in
[patches/](patches/). The Bluetooth patch adds `RevantaRelay` debug events for
SCO setup and teardown. It counts established links and distinguishes separate
peers without logging their addresses or connection handles. It leaves packet
routing unchanged. The audio patch programs the quad-speaker DSP
`CH_BAL` balance controls directly for all four AOSP surface rotations on
orientation changes and speaker activation, keeping ASPRX slot positions
fixed and ADM channel swap disabled. The SettingsLib change moves the factory Wi-Fi address query
off the About tablet UI thread while preserving the tap-to-reveal behavior.
The sensors patch associates the HIDL 2.1 interface with the existing Multi-HAL
service so init can handle requests from hwservicemanager. The axes patch
maps the SSC sensor frame to the landscape display. The brightness patch
uses a linear control and spaces out drag feedback in SystemUI. The gauge
patch selects the external fuel gauge for capacity reporting in Android.
These patches are specific to this tablet.
Keep the kernel kit and kernel build configuration
clean. The preflight uses a temporary Git index and object directory.
`--apply` leaves the actual indexes untouched. If a later check fails,
the tool reverses the changes made by that invocation.

To prepare standalone Git patches locally, use a new output directory
outside the Android root. No GitHub repository or commit is created.

```bash
python3 -B "$MANIFEST_DIR/apply_platform.py" --root "$ANDROID_BUILD_TOP" --bundle "$BUNDLE"
```

`series.json` records each checkout path, base commit, patch hash and
expected Git tree ID. In a disposable checkout of the corresponding base,
use `git apply --check` and `git apply --index` with the named patch.
Compare `git write-tree` with the recorded tree before creating a commit.
The tree ID cannot be used as a manifest revision.

If the forks are published later, verify each branch tip against its
expected tree. Replace each affected `extend-project` with a path-scoped
`remove-project` and a `project` pointing to the fork's actual commit and
upstream branch. Retain the base groups and other projects sharing the same
repository name, particularly CAF display. Keep `system/bpf` on LineageOS.
Update the split checkout generation and validation for the new projects
and test a clean sync before retiring the local patch step.
