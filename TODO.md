# Roadmap

## Next
- [x] **"Post-quantum ready" on meccanicos.com** with release v2026-12-13 (sticker and card).
- [ ] **Test an organization install with Tang** on real hardware: v2026-12-13 passed the ISO
      build and the VM tests, but Tang + TPM (sss t=2) has not run outside a VM.
- [x] **Ventoy support:** vaults and the persistent home as files in `meccanicos/` on
      the Ventoy partition, mounted through a device-mapper view of the partition
      (no `VTOY_LINUX_REMOUNT`); `usb-vault stick`; VM test (`checks.ventoy`).

## Drivers: keeping up with EndeavourOS
`modules/drivers.nix` was mapped by hand from EndeavourOS's live-ISO package list
(`packages.x86_64`); nothing records which version, so drift goes unnoticed.
- [x] **Snapshot:** `modules/drivers/endeavouros.txt`, upstream's list at a pinned
      EndeavourOS commit (recorded in the file).
- [x] **Mapping:** `modules/drivers/map.toml`, every package either provided
      (`by = ["option:hardware.enableRedistributableFirmware"]`, `"package:…"`) or skipped
      with a reason (`skip = "not redistributable"`): 165 provided, 72 skipped.
- [x] **`./start drivers-check`** (`scripts/drivers-check.py`): the map covers the snapshot
      exactly, and every `by` holds on the evaluated live ISO (option set, package
      installed), so a nixpkgs update can't drop one silently; `--upstream` compares with
      EndeavourOS's newest list, `--update` moves the snapshot.
- [x] **Weekly GitHub Actions job** (`.github/workflows/drivers.yml`): one issue, labelled
      `drivers`, listing what needs a decision (later runs comment on it).
- [x] **At each NixOS release** (nixos-YY.05), by hand: the checklist in
      `modules/drivers/README.md` (NVIDIA branch and open-driver cut-off, legacy branches,
      firmware licences, renamed options).
- [ ] Not checked yet: kernel modules themselves (e.g. that the kernel still builds one a
      driver needs); only options and packages are.
- [ ] Later: `mos-hw-report` (lspci/lsusb, "firmware failed to load" lines; to the stick
      or an issue): what breaks on real machines; a `mos-fleet hardware` summary from the
      fleet's logs; the installer suggesting the matching `nixos-hardware` module (DMI
      vendor/model) in `local.nix`.

- [ ] **X server 26.1 arrives with nixos-27.05** (decided December 2026: no override
      before then): the checks in `modules/drivers/README.md`, "X server 26.1".

## Possible since NixOS 26.11
- [ ] **Automatic fallback after a bad upgrade:** systemd-boot's boot counting
      (`boot.loader.systemd-boot.bootCounting`): a version that fails to boot 3 times is
      skipped for the previous one. Needs a VM test with a broken version, and waiting at
      the disk password prompt must not use up attempts.
- [ ] **Simpler language settings:** `i18n.imperativeLocale` in place of the workaround in
      `modules/installed.nix` (it failed to evaluate in 26.05).

## Ideas
- [x] Installed systems follow the MeccanicOS repository's latest release: `mos-upgrade`
      (`/etc/nixos` keeps only your files; `lib.mkInstalled` in `flake.nix`)
- [ ] Optional btrfs with snapshots in the installer
- [ ] Secure Boot (lanzaboote), making TPM unlock stronger
- [ ] Localised installer texts
