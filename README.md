# Lenovo TB-J706F local manifest

[J706F.xml](J706F.xml) pins the Wi-Fi device tree and kernel for LineageOS 24.0 (Android 17).

## Sync

Run from a LineageOS 24.0 source root with Git and repo support for SHA-256 projects.

```bash
mkdir -p .repo/local_manifests
curl -fsSL https://raw.githubusercontent.com/DegreeCode/android_local_manifests_TB-J706F/main/J706F.xml \
    -o .repo/local_manifests/J706F.xml
repo sync -c -j8
```

Follow the [device tree README](https://github.com/DegreeCode/android_device_lenovo_TB-J706F) to extract the S630601 ROW vendor files and build the images.
