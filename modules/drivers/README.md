# Hardware support, in step with EndeavourOS

MeccanicOS's hardware support (`../drivers.nix`, and parts of `iso.nix` and
`desktop.nix`) started as a translation of the
[EndeavourOS](https://endeavouros.com) live ISO's package list. This folder
keeps that translation honest:

| File | What |
|---|---|
| `endeavouros.txt` | EndeavourOS's `packages.x86_64`, at the commit named in its header: the list we follow |
| `map.toml` | for every package there: what provides it here (`by`, checked), or why it isn't shipped (`skip`, with the reason) |
| `../../scripts/drivers-check.py` | the check (`./start drivers-check`) |

## The check

```sh
./start drivers-check              # the map covers the snapshot exactly; every `by` holds on the live ISO
./start drivers-check --upstream   # also: did EndeavourOS change its list since the snapshot?
./start drivers-check --update     # move the snapshot to EndeavourOS's newest list
```

A `by` entry is checked on the evaluated live ISO, so a nixpkgs update that
drops or renames something fails the check instead of going unnoticed:
`option:PATH` (set), `option:PATH~VALUE` (a list containing VALUE),
`package:NAME` (installed: system packages, firmware, graphics drivers,
fonts, udev rules, NetworkManager plugins).

**Every Monday**, GitHub Actions runs `--upstream`
(`.github/workflows/drivers.yml`). When something needs a decision it opens
one issue, labelled `drivers` (later runs comment on it), listing exactly
which packages.

## When EndeavourOS changes its list

1. `./start drivers-check --update`: the snapshot moves to the newest list,
   and the check names the packages added or removed.
2. For each one added, find what it is for. Hardware (a driver, firmware, a
   VM's guest tools)? Usually ship it: add it to `drivers.nix` (an option, or a
   package) and map it with `by`. Otherwise, map it to what already does the
   job here, or `skip` it with the reason.
3. Remove the entries of packages that left the list (and consider whether
   what provided them can go too).
4. `./start drivers-check` until it says *Nothing to do*; commit the
   snapshot, the map and `drivers.nix` together.

## At each NixOS release

When `flake.nix` moves to a new NixOS release (`nixos-YY.05`, `nixos-YY.11`), by hand, besides
`./start drivers-check`:

- **NVIDIA:** is `nvidiaPackages.stable` still the right branch? Does the
  open driver still start at Turing (device id `0x1e00`, in `mos-gpu-driver`,
  `drivers.nix`)? Did nixpkgs drop a legacy branch (older cards then run
  nouveau, which is fine, but say so in the release notes)?
- **Firmware:** did any firmware change licence (redistributable or not)?
  MeccanicOS ships only what can be shared (`enableRedistributableFirmware`,
  never `enableAllFirmware`).
- **The release notes' backward-incompatible changes** for `hardware.*`,
  `services.pipewire`, `networking.networkmanager`, `boot.initrd`: options
  renamed or moved show up as failing `by` entries here.
- **The VM tests** (`nix flake check`): the live ISO, the installer, Ventoy.

### X server 26.1 (expected with nixos-27.05)

X.Org Server 26.1.0 came out on 16 December 2026, the first major X server
release since 21.1 (2021). MeccanicOS runs XFCE on plain Xorg, so it gets the
new server when `flake.nix` moves to nixos-27.05. That was decided in
December 2026: no override before then. Background:

- **Where it was:** nixos-26.05 had 21.1.24 and unstable had 21.1.25. The update
  was nixpkgs PR #564859 (`xorg-server: 21.1.25 -> 26.1.0`, against `staging`,
  20,000+ rebuilds). Xwayland 26.1.0 was already in unstable, but MeccanicOS
  has no Wayland session.
- **Why not override it earlier:** an override in `flake.nix` would rebuild
  the X server and every X driver locally (no binary cache). It would also
  ship a combination nixpkgs hasn't tested. 26.1 also changes both driver
  ABIs (from the sources' `hw/xfree86/common/xf86Module.h`): video 25.2 → 28.0,
  input 24.4 → 26.0, extension 10.0 → 11.0. So every X driver needs a build for
  the new ABI: amdgpu, radeon, nouveau and fbdev (rebuilt by nixpkgs),
  libinput and vmmouse (input), and NVIDIA's proprietary `nvidia_drv.so`, first
  in `services.xserver.videoDrivers`, which only NVIDIA can update. Whether
  NVIDIA's branch supports ABI 28 was not known in December 2026. Users would
  see no change: 21.1.x still got security fixes.
- **What 26.1 changes that could matter:** byte-swapped clients and font-server
  connections are off by default (`os/utils.c`; `+byteswappedclients` and
  `+fontserverconnections` turn them back on), and the build is Meson only.
  MeccanicOS uses neither feature: no remote X, VNC, RDP or font server.
  Every flag NixOS passes to Xorg (`-config`, `-xkbdir`, `-logfile`,
  `-nolisten`, `-ardelay`, `-arinterval`, `-terminate`, ...) still exists, and
  so do the server modules the older drivers load (`int10`, `vgahw`,
  `fbdevhw`, `shadowfb`, `exa`). `xrandr`, `xinput` and `xdotool` (rotation,
  keyboard, screenshots, tutorial recorder) use the standard protocol and
  should not notice.
- **To check at the move to 27.05:** boot the ISO on an NVIDIA machine
  (proprietary and open kernel driver) and on an AMD or Intel one. Look in
  `/var/log/X.0.log` (where LightDM tells Xorg to log) for
  `module ABI major version` mismatches or `Failed to load module`, for
  each driver in `videoDrivers` and for libinput. Never paper over a mismatch
  with `-ignoreABI`. Try screen rotation (`mos-autorotate`), the emoji picker and screenshots.
  Run the VM tests.
