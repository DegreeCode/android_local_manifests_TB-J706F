## What changed?

<!-- Explain the sync or patch issue. List old and new revisions and link companion changes. -->

## Checks

<!-- Mark completed checks and include the result or reason for skipping. -->

- [ ] Verified the device and kernel commits are available and compatible with the selected platform revisions
- [ ] Ran `python3 -B -m unittest discover` from the manifest repository
- [ ] Checked `prepare.py` with the base manifest and ran the `apply_platform.py` preflight in the synced tree
- [ ] Removed personal paths, credentials and proprietary files
