# Release criteria

v0.3.0 is a development snapshot. The preview supports CLI routing and native read-only Docker listings. It requires existing runtimes. Production approval is pending.

For each release candidate, record the commit, date, hardware, macOS, Blood, Apple Container, OrbStack, Docker and Compose versions. Attach redacted logs to the release review. Use only dedicated test contexts and non-sensitive images.

- [ ] Require green Linux and arm64 macOS CI on the release commit. Review compiler and dependency checksums before updates.
- [ ] Run scripts/live.sh for both engines on macOS 26 or newer and repeat with cold and cached images. Verify startup, child exit, exec, logs, storage across restart and cleanup.
- [ ] Test a trusted multi-service Compose project on OrbStack. Verify service discovery, bind mounts, published ports and teardown. Check the default Docker context before and after.
- [ ] Interrupt foreground work and stop each backend during requests. Verify nonzero exits, no unexpected fallback and documented manual recovery. Check for orphaned containers after sleep and resume.
- [ ] Test simultaneous commands with distinct names, duplicate names, offline pulls and low disk space. Verify no unrelated container changes. Record latency, steady-state memory and leftover resources after repeated runs.
- [ ] Review command boundaries, trusted PATH, context configuration and sensitive inspect/log output. Keep runtime configuration and credentials out of release archives.
- [ ] Verify clean install and rollback on a second Mac. For binary distribution, sign, notarize and verify checksums on a fresh machine. Keep the previous verified release available. Rolling back the CLI does not revert runtime state.

Report defects with redacted diagnostics. Never post secrets or unfiltered inspect output. No production support or performance guarantees are made for this snapshot.
