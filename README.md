# Lenovo TB-J706F local manifest

[J706F.xml](J706F.xml) pins the Wi-Fi device tree and kernel for LineageOS 24.0 (Android 17).

## Sync

Run from a LineageOS 24.0 source root with Git and repo support for SHA-256 projects.

```bash
mkdir -p .repo/local_manifests
curl -fsSL https://raw.githubusercontent.com/DegreeCode/android_local_manifests_TB-J706F/next/J706F.xml \
    -o .repo/local_manifests/J706F.xml
repo sync -c -j8
```

Follow the [device tree README](https://github.com/DegreeCode/android_device_lenovo_TB-J706F) to extract the S630601 ROW vendor files and build the images.

## Revanta kernel

The kernel project is pinned to the signed tag `4.14.357.revanta.2026.12.25`
by commit ID. The device settings come from the .23 ROW build.
The ROM targets `4.14.357-revanta.2026.12.25`
with Clang 12, XZ ramdisk support and 44 matching signed modules. Build
from the pinned sources. The standalone release and the ROM build use
different kernel release strings and module signing certificates.

To validate the pins offline, place the two Git repositories in sibling
directories named `device` and `kernel` under the source root. Supply a
flattened LineageOS manifest without the J706F projects. The export uses
committed objects and checks the kernel revision and ROW builder against
the device tree before creating the archives.

```bash
python3 -B prepare.py --source-root "$SOURCES" --base "$BASE_MANIFEST" --export "$EXPORT"
(cd "$EXPORT" && sha256sum -c SHA256SUMS)
```
