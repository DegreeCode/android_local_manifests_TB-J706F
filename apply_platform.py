#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check or apply the local Git patches for the J706F manifest."""
import argparse
from dataclasses import dataclass
import hashlib
import json
import os
import stat
from pathlib import Path
import subprocess
import sys
import tempfile

from prepare import HERE, check_pair, manifest, require

KERNEL = "kernel/lenovo/sm6150"
DEVICE = "device/lenovo/J706F"
CONN = "packages/modules/Connectivity"
KIT = "scripts/tb-j706f/lineage24"


def git(repo, *args, env=None, data=None):
    return subprocess.run(["git", *args], cwd=repo, env=env, input=data,
                          stdout=subprocess.PIPE, check=True).stdout


@dataclass
class Change:
    repo: Path
    diff: bytes
    tree: str
    pending: dict

    def apply(self, *options):
        git(self.repo, "apply", "--whitespace=error-all", *options,
            *("--include=" + name for name in self.pending), data=self.diff)


def current(repo, name):
    path = repo / name
    require(repo in path.parents and path.resolve() == path, f"Unsupported path {name}")
    if not path.exists():
        return None
    require(path.is_file() and not path.stat().st_mode & 0o111, f"Unexpected mode for {name}")
    return git(repo, "hash-object", "--no-filters", "--", name).decode().strip()


def plan(repo, patches, base="HEAD"):
    """Use an isolated index to compute exact expected blobs without staging anything."""
    with tempfile.TemporaryDirectory() as tmp:
        objects = git(repo, "rev-parse", "--path-format=absolute", "--git-path", "objects")
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"),
                   GIT_OBJECT_DIRECTORY=tmp, GIT_ALTERNATE_OBJECT_DIRECTORIES=objects.decode().strip())
        git(repo, "read-tree", base, env=env)
        git(repo, "apply", "--cached", "--whitespace=error-all", *patches, env=env)
        tree = git(repo, "write-tree", env=env).decode().strip()
        diff = git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--no-color",
                   "--full-index", "--binary", "--unified=3",
                   "--src-prefix=a/", "--dst-prefix=b/", base, tree, env=env)
        records = git(repo, "diff", "--raw", "--no-abbrev", "--no-renames", base, tree, env=env)
    require(diff and records, f"Empty patch for {repo.name}")
    pending = {}
    for record in records.decode().splitlines():
        fields, name = record.split("\t")
        old_mode, mode, before, after, status = fields.split()
        require(status in ("A", "M") and mode == "100644" and old_mode in (":000000", ":100644"),
                f"Unsupported path {name}")
        before = None if status == "A" else before
        actual = current(repo, name)
        require(actual in (before, after), f"Unexpected local changes in {name}")
        if actual == before:
            pending[name] = (before, after)
    if repo.name == "Connectivity":
        require(len(pending) in (0, len(records.splitlines())), "Partial Connectivity patch state")
    change = Change(repo, diff, tree, pending)
    if pending:
        change.apply("--check")
    return change


def apply_all(changes, verify):
    # Record every preimage before git apply can write its first file. A failed
    # multi-file apply may have changed only a subset of the project.
    saved = []
    try:
        for change in changes:
            for name, (before, after) in change.pending.items():
                path = change.repo / name
                require(current(change.repo, name) == before, f"Changed after preflight: {name}")
                mode = stat.S_IMODE(path.stat().st_mode) if before else None
                saved.append((change.repo, name, before, after, mode))
            if change.pending:
                change.apply()
        verify()
    except BaseException:
        failed = []
        for repo, name, before, after, mode in reversed(saved):
            path = repo / name
            try:
                actual = current(repo, name)
                if actual == before:
                    continue
                # Leave concurrent edits alone, even if that prevents a full rollback.
                require(actual in (None, after), "file changed during rollback")
                if before is None:
                    path.unlink()
                else:
                    path.write_bytes(git(repo, "cat-file", "blob", before))
                    path.chmod(mode)
            except (OSError, subprocess.CalledProcessError, SystemExit):
                failed.append(name)
        require(not failed, "Inspect incomplete rollback in " + ", ".join(failed))
        raise


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, default=Path.cwd(), help="Android source root")
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="apply pending changes after preflight")
    mode.add_argument("--bundle", type=Path, help="write standalone patches into a new directory")
    args = cli.parse_args()
    root = args.root.resolve()
    xml = manifest()
    pins = {p.get("path"): p.get("revision") for p in xml if p.get("path")}
    for path, revision in pins.items():
        repo = root / path
        require(git(repo, "rev-parse", "--show-toplevel").decode().strip() == str(repo)
                and git(repo, "rev-parse", "HEAD").decode().strip() == revision,
                f"Expected pinned checkout for {path}")

    kernel, device = root / KERNEL, root / DEVICE
    kit = kernel / KIT
    check_pair(root, pins[DEVICE], pins[KERNEL], device=DEVICE, kernel=KERNEL)
    git(kernel, "diff", "--quiet", "HEAD", "--", KIT)
    board = (device / "BoardConfig.mk").read_text().splitlines()
    selection = "TARGET_KERNEL_SOURCE := " + KERNEL
    hook = "include $(TARGET_KERNEL_SOURCE)/" + KIT + "/BoardConfigBpf.mk"
    require(board.count(selection) == board.count(hook) == 1 and board.index(selection) < board.index(hook),
            "Missing or misplaced kernel selection or BPF configuration")
    git(device, "diff", "--quiet", "HEAD", "--", "configs/kernel/BoardConfigKernel.mk")
    patches = {
        "art": [kit / "art/j706f-uffd-move.patch"],
        "packages/modules/Bluetooth": [HERE / "patches/bluetooth.patch"],
        CONN: [kit / "connectivity/j706f-loader.patch", kit / "objects/j706f-objects.patch"],
        "system/zygote": [HERE / "patches/zygote.patch"],
        "hardware/qcom-caf/sm8150/audio": [HERE / "patches/audio.patch"],
        "hardware/qcom-caf/sm8150/display": [HERE / "patches/display.patch"],
        "hardware/qcom-caf/bootctrl": [HERE / "patches/bootctrl.patch"],
        "bootable/recovery": [HERE / "patches/recovery.patch"],
        "frameworks/av": [HERE / "patches/dms_foundation.patch"],
        "frameworks/base": [
            HERE / "patches/settingslib.patch",
            HERE / "patches/brightness.patch",
            HERE / "patches/short_buffer_waits.patch",
            HERE / "patches/scroll_tail.patch",
            HERE / "patches/adb_discovery.patch",
            HERE / "patches/notifications.patch",
            HERE / "patches/volume_haptics.patch",
            HERE / "patches/statusbar_tint.patch",
            HERE / "patches/volume_steps.patch",
        ],
        "packages/apps/Launcher3": [HERE / "patches/launcher_haptics.patch"],
        "packages/apps/Settings": [
            HERE / "patches/revanta_settings.patch",
            HERE / "patches/network_refresh.patch",
        ],
        "hardware/interfaces": [HERE / "patches/sensors.patch", HERE / "patches/axes.patch"],
        "hardware/lineage/interfaces": [HERE / "patches/interaction_placement.patch"],
        "vendor/qcom/opensource/healthd-ext": [HERE / "patches/gauge.patch"],
    }
    changes = {name: plan(root / name, files) for name, files in patches.items()}
    require(bool(changes["art"].pending) == bool(changes[CONN].pending),
            "Partial ART/Connectivity integration")
    subprocess.run([sys.executable, "-B", kit / "platform/check_source.py",
                    "--sources", root / "system/bpf", "--properties", device], check=True)
    if changes[CONN].pending:
        subprocess.run([sys.executable, "-B", kit / "objects/qa/check_sources.py", root / CONN], check=True)

    def verify_loader():
        if args.apply:
            for name, change in changes.items():
                if change.pending:
                    updated = plan(change.repo, patches[name])
                    require(not updated.pending and updated.tree == change.tree,
                            f"Unexpected patch result for {name}")
        subprocess.run([sys.executable, "-B", kit / "connectivity/verify-loader.py",
                        root / CONN, kit / "objects/qa/check_elf.py"], check=True)

    for path, change in changes.items():
        print(f"{path}: {len(change.pending)} pending")
    if args.apply:
        apply_all(changes.values(), verify_loader)
    elif not changes[CONN].pending:
        verify_loader()
    if args.bundle:
        args.bundle.mkdir()
        records = {}
        for path, change in changes.items():
            name = change.repo.name + ".patch"
            (args.bundle / name).write_bytes(change.diff)
            records[path] = dict(base=pins[path], tree=change.tree, patch=name,
                                 sha256=hashlib.sha256(change.diff).hexdigest())
        (args.bundle / "series.json").write_text(json.dumps(records, indent=2) + "\n")
        for name in ("LICENSE", "NOTICE"):
            (args.bundle / name).write_bytes((HERE / name).read_bytes())


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        sys.exit(f"Platform check failed: {error}")
