#!/usr/bin/env python3
"""Validate the local manifest and export committed sources without touching worktrees."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
PROJECTS = {
    "device/lenovo/J706F": ("device", "android_device_lenovo_TB-J706F", "next"),
    "kernel/lenovo/sm6150": ("kernel", "android_kernel_lenovo_TB-J706F", "next"),
}
PLATFORM = {"art", "packages/modules/Connectivity", "system/bpf"}
BASE_PATHS = PLATFORM | {"vendor/lineage", "tools/extract-utils",
                         "device/qcom/sepolicy_vndr/legacy-um", "hardware/qcom-caf/bootctrl"}
BASE_PATHS.update("hardware/qcom-caf/sm8150/" + n for n in ("audio", "display", "media"))


def require(test, message):
    if not test:
        raise SystemExit(message)


def check_pair(source_root, device_revision, kernel_revision):
    """Read both sides from Git objects, just as the export does."""
    def read(folder, revision, path):
        return subprocess.check_output(["git", "-C", source_root / folder,
                                        "show", revision + ":" + path])

    spec = json.loads(read("device", device_revision, "tools/d5/s630601.json"))
    require(spec.get("revision") == kernel_revision, "Device and kernel revisions do not match")
    row = read("kernel", kernel_revision, "scripts/tb-j706f/row.py")
    require(spec.get("row_py") == hashlib.sha256(row).hexdigest(),
            "ROW device tree builder differs from the device pin")


def check_platform(base, local, pins):
    """Resolve each local revision override against a unique base checkout."""
    overrides = local.findall("extend-project")
    require(set(pins) == PLATFORM and len(overrides) == len(PLATFORM)
            and {p.get("path") for p in overrides} == PLATFORM, "Unexpected platform overrides")
    for entry in overrides:
        path = entry.get("path")
        matches = [p for p in base.findall("project") if p.get("path", p.get("name")) == path]
        require(len(matches) == 1 and matches[0].get("name") == entry.get("name"),
                "Wrong base project for " + path)
        revision = pins[path]
        require(len(revision) == 40 and all(c in "0123456789abcdef" for c in revision)
                and entry.get("revision") == revision
                and entry.get("upstream") == "refs/heads/lineage-24.0",
                "Platform pin mismatch for " + path)


def validate(base, source_root):
    root = ET.parse(HERE / "J706F.xml").getroot()
    remote = root.find("remote")
    require(root.tag == "manifest" and remote is not None and
            remote.get("fetch") == "https://github.com/DegreeCode/", "Unexpected remote")
    require(not base.findall("include"), "Use a flattened repo manifest")
    paths = {p.get("path", p.get("name")) for p in base.findall("project")}
    require(BASE_PATHS <= paths, f"Missing base projects {sorted(BASE_PATHS - paths)}")
    require(not paths.intersection(set(PROJECTS) | {"vendor/lenovo/J706F"}), "Checkout path collision")
    require(remote.get("name") not in {r.get("name") for r in base.findall("remote")}, "Remote collision")
    entries = root.findall("project")
    require(len(entries) == len(PROJECTS) and {p.get("path") for p in entries} == PROJECTS.keys(),
            "Unexpected project list")
    revisions = {}
    for p in entries:
        path = p.get("path")
        folder, name, branch = PROJECTS[path]
        require(p.get("name") == name and p.get("upstream") == "refs/heads/" + branch
                and p.get("remote") == remote.get("name"), "Incorrect project " + path)
        rev = p.get("revision")
        repo = source_root / folder
        require(rev and len(rev) == 64 and all(c in "0123456789abcdef" for c in rev), path)
        resolved = subprocess.check_output(["git", "-C", repo, "rev-parse", "--verify",
                                            rev + "^{commit}"], text=True).strip()
        require(resolved == rev, "Missing pinned commit " + path)
        revisions[folder] = rev
    check_pair(source_root, revisions["device"], revisions["kernel"])
    pins = subprocess.check_output(["git", "-C", source_root / "device", "show",
                                    revisions["device"] + ":tools/d5/platform-revisions.json"])
    check_platform(base, root, json.loads(pins))
    print(f"Validated {len(paths)} base paths, {len(entries)} local projects and {len(PLATFORM)} overrides")
    return entries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=HERE.parent)
    parser.add_argument("--base", type=Path, help="flattened LineageOS XML")
    parser.add_argument("--export", type=Path, help="new directory for the private source archives")
    args = parser.parse_args()
    base = args.base or args.source_root / "work/d5/standalone.xml"
    entries = validate(ET.parse(base).getroot(), args.source_root)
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
