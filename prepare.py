#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Validate the local manifest and optionally export committed sources."""
import argparse
import hashlib
import json
import re
from pathlib import Path
import subprocess
import tempfile
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
PROJECTS = {
    "device/lenovo/J706F": ("device", "android_device_lenovo_TB-J706F", "next"),
    "kernel/lenovo/sm6150": ("kernel", "android_kernel_lenovo_TB-J706F", "next"),
}
CAF_BRANCHES = {
    "hardware/qcom-caf/sm8150/audio": "lineage-24.0-caf-sm8150",
    "hardware/qcom-caf/sm8150/display": "lineage-24.0-caf-sm8150",
    "hardware/qcom-caf/bootctrl": "lineage-24.0-caf",
}
PLATFORM = {"art", "packages/modules/Bluetooth", "packages/modules/Connectivity", "system/bpf", "system/zygote",
            "bootable/recovery", "frameworks/av", "frameworks/base", "packages/apps/Launcher3", "packages/apps/Settings",
            "hardware/interfaces", "hardware/lineage/interfaces",
            "vendor/qcom/opensource/healthd-ext", *CAF_BRANCHES}
BASE_PATHS = PLATFORM | {"vendor/lineage", "tools/extract-utils",
                         "device/qcom/sepolicy_vndr/legacy-um",
                         "hardware/qcom-caf/sm8150/media"}


def require(test, message):
    if not test:
        raise SystemExit(message)


def check_pair(source_root, device_revision, kernel_revision, *, device="device", kernel="kernel"):
    """Read both sides from Git objects, just as the export does."""
    def read(folder, revision, path):
        return subprocess.check_output(["git", "-C", source_root / folder,
                                        "show", revision + ":" + path])

    spec = json.loads(read(device, device_revision, "tools/d5/s630601.json"))
    # Older commits carry their own kernel pin. New trees use J706F.xml only.
    if "revision" in spec:
        require(spec["revision"] == kernel_revision, "Device and kernel revisions do not match")
    row = read(kernel, kernel_revision, "scripts/tb-j706f/row.py")
    require(spec.get("row_py") == hashlib.sha256(row).hexdigest(),
            "ROW device tree builder differs from the device pin")


def check_platform(base, local, *, exporting=False):
    """Resolve each local revision override against a unique base checkout."""
    overrides = local.findall("extend-project")
    require(len(overrides) == len(PLATFORM)
            and {p.get("path") for p in overrides} == PLATFORM, "Unexpected platform overrides")
    for entry in overrides:
        path = entry.get("path")
        require(set(entry.attrib) == {"name", "path", "revision", "upstream"}
                and entry.get("name", "").startswith("LineageOS/"),
                "Unexpected platform override for " + path)
        if base is not None:
            matches = [p for p in base.findall("project") if p.get("path", p.get("name")) == path]
            require(len(matches) == 1 and matches[0].get("name") == entry.get("name"),
                    "Wrong base project for " + path)
            # A locked export (repo manifest -r) records the effective checkout.
            # A branch in a base manifest can still be overridden by J706F.xml.
            locked = matches[0].get("revision", "")
            if exporting:
                require(locked == entry.get("revision"), "Export requires repo manifest -r for " + path)
            elif re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", locked):
                require(locked == entry.get("revision"), "Base revision mismatch for " + path)
        require(re.fullmatch(r"(?!0{40})[0-9a-f]{40}", entry.get("revision", ""))
                and entry.get("upstream") == "refs/heads/" + CAF_BRANCHES.get(path, "lineage-24.0"),
                "Platform pin mismatch for " + path)


def check_paths(base):
    require(base.tag == "manifest" and not base.findall(".//include"), "Use a flattened repo manifest")
    paths = set()
    reserved = [Path(name) for name in (*PROJECTS, "vendor/lenovo/J706F")]

    def visit(parent, prefix):
        for project in parent.findall("project"):
            name = project.get("path", project.get("name"))
            require(name and not Path(name).is_absolute() and ".." not in Path(name).parts,
                    "Invalid checkout path")
            path = prefix / name
            require(str(path) not in paths and
                    not any(path.is_relative_to(r) or r.is_relative_to(path) for r in reserved),
                    f"Checkout path collision: {path}")
            paths.add(str(path))
            visit(project, path)

    visit(base, Path())
    require(BASE_PATHS <= paths, f"Missing base projects {sorted(BASE_PATHS - paths)}")
    return paths


def manifest(base=None, *, exporting=False):
    root = ET.parse(HERE / "J706F.xml").getroot()
    remote = root.find("remote")
    require(root.tag == "manifest" and len(root.findall("remote")) == 1 and remote.get("name") and
            all(entry.tag in ("remote", "extend-project", "project") for entry in root) and
            remote.get("fetch") == "https://github.com/DegreeCode/", "Unexpected remote")
    if base is not None:
        require(remote.get("name") not in {r.get("name") for r in base.findall("remote")}, "Remote collision")
    check_platform(base, root, exporting=exporting)
    entries = root.findall("project")
    require(len(entries) == len(PROJECTS) and {p.get("path") for p in entries} == PROJECTS.keys(),
            "Unexpected project list")
    for p in entries:
        path = p.get("path")
        _, name, branch = PROJECTS[path]
        require(p.get("name") == name and p.get("upstream") == "refs/heads/" + branch
                and p.get("remote") == remote.get("name"), "Incorrect project " + path)
        rev = p.get("revision")
        require(re.fullmatch(r"(?!0{64})[0-9a-f]{64}", rev or ""), path)
    return root


def validate(base, source_root, *, exporting=False):
    paths = check_paths(base)
    entries = manifest(base, exporting=exporting).findall("project")
    revisions = {}
    for p in entries:
        path, rev = p.get("path"), p.get("revision")
        folder = PROJECTS[path][0]
        repo = source_root / folder
        resolved = subprocess.check_output(["git", "-C", repo, "rev-parse", "--verify",
                                            rev + "^{commit}"], text=True).strip()
        require(resolved == rev, "Missing pinned commit " + path)
        revisions[folder] = rev
    check_pair(source_root, revisions["device"], revisions["kernel"])
    print(f"Validated {len(paths)} base paths, {len(entries)} local projects and {len(PLATFORM)} overrides")
    return entries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=HERE.parent)
    parser.add_argument("--base", type=Path, required=True, help="flattened LineageOS XML")
    parser.add_argument("--export", type=Path, help="new directory for the source archives")
    args = parser.parse_args()
    base = args.base
    entries = validate(ET.parse(base).getroot(), args.source_root, exporting=bool(args.export))
    if args.export:
        require(not args.export.exists(), "Choose an unused export directory")
        with tempfile.TemporaryDirectory(dir=args.export.parent) as tmp:
            dest = Path(tmp)
            files = []
            for project in entries:
                path = project.get("path")
                folder = PROJECTS[path][0]
                target = dest / (folder + ".tar.gz")
                subprocess.run(["git", "-C", args.source_root / folder, "archive", "--format=tar.gz",
                                "--prefix=" + path + "/", "--output=" + str(target.resolve()),
                                project.get("revision")], check=True)
                files.append(target)
            for f in (base, HERE / "J706F.xml"):
                target = dest / f.name
                require(not target.exists() and target.name != "SHA256SUMS", "Filename collision")
                target.write_bytes(f.read_bytes())
                files.append(target)
            with (dest / "SHA256SUMS").open("w") as out:
                for f in files:
                    with f.open("rb") as stream:
                        out.write(hashlib.file_digest(stream, "sha256").hexdigest() + "  " + f.name + "\n")
            dest.rename(args.export)


if __name__ == "__main__":
    main()
