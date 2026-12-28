# Lenovo TB-J706F local manifest

[J706F.xml](J706F.xml) pins the Wi-Fi device tree, kernel, ART,
Connectivity and system/bpf for LineageOS 24.0 (Android 17).
The remaining platform projects follow the base manifest.

## Sync

Run from a LineageOS 24.0 source root with Git and repo support for SHA-256 projects.

```bash
mkdir -p .repo/local_manifests
curl -fsSL https://raw.githubusercontent.com/DegreeCode/android_local_manifests_TB-J706F/next/J706F.xml \
    -o .repo/local_manifests/J706F.xml
repo sync -c -j8
```

Sync selects the source revisions. Before lunch, apply the ART and
Connectivity changes from the pinned kernel in the Android source root.
The first command checks the inputs without making changes.

```bash
python3 -IB device/lenovo/J706F/tools/d5/integrate_sources.py
python3 -IB device/lenovo/J706F/tools/d5/integrate_sources.py --apply
```

Follow the [device build instructions](https://github.com/DegreeCode/android_device_lenovo_TB-J706F/blob/next/README.md)
to extract the S630601 ROW vendor files, prepare the toolchain and check
the images. The source integration accepts a second run on the same tree.

## Revanta kernel

The kernel project is pinned to the signed tag `4.14.357.revanta.2026.12.25`
by commit ID.
The ROM targets `4.14.357-revanta.2026.12.25`
with Clang 12, XZ ramdisk support and 44 matching signed modules. Build
from the pinned sources. The standalone release and the ROM build use
different kernel release strings and module signing certificates.

To validate the pins offline, place the two Git repositories in sibling
directories named `device` and `kernel` under the source root. Supply a
flattened LineageOS manifest without the J706F projects. The export uses
committed objects and checks the kernel revision, ROW builder and
platform revisions against the device tree before creating the archives.
The archives omit Git metadata. Use a synced checkout for the source check.

```bash
python3 -B prepare.py --source-root "$SOURCES" --base "$BASE_MANIFEST" --export "$EXPORT"
(cd "$EXPORT" && sha256sum -c SHA256SUMS)
```
