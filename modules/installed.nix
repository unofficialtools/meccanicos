# MeccanicOS installed on a disk by `mos-install`.
#
# This configuration is prebuilt into the ISO so installation needs no
# network. Everything the installer asks (language, time zone, keyboard,
# Wi-Fi, user, orientation) is applied as runtime state, and also written to
# /etc/nixos/local.nix so future `nixos-rebuild` runs bake it in.
{
  config,
  lib,
  pkgs,
  distro,
  meccanicosRoot,
  ...
}:
let
  # Applies the keyboard layout and screen orientation chosen at install time
  # (stored in /etc/meccanicos/settings) to the running X server.
  displaySetup = pkgs.writeShellScript "mos-display-setup" ''
    export PATH=${
      lib.makeBinPath [
        pkgs.setxkbmap
        pkgs.xrandr
        pkgs.gawk
        pkgs.coreutils
      ]
    }
    XKB_LAYOUT=us XKB_VARIANT= ORIENTATION=landscape
    [ -r /etc/meccanicos/settings ] && . /etc/meccanicos/settings
    setxkbmap -layout "$XKB_LAYOUT" ''${XKB_VARIANT:+-variant "$XKB_VARIANT"} || true
    if [ "$ORIENTATION" = portrait ]; then
      for o in $(xrandr --listmonitors | awk 'NR>1 {print $NF}'); do
        xrandr --output "$o" --rotate left || true
      done
    fi
  '';
  # The lid settings that would hibernate, made to suspend (mos-swapfile).
  lidSuspends =
    let
      login = config.services.logind.settings.Login;
      keys = lib.filter (k: (login.${k} or "") == "hibernate") [
        "HandleLidSwitch"
        "HandleLidSwitchExternalPower"
      ];
    in
    lib.optionalString (keys != [ ]) ''
      mkdir -p /run/systemd/logind.conf.d
      printf '%s\n' '[Login]' ${lib.concatMapStringsSep " " (k: "'${k}=suspend'") keys} \
        > /run/systemd/logind.conf.d/50-mos-no-hibernate.conf
      echo "Closing the lid suspends instead of hibernating"
    '';
  # powerSource 1 (on AC) or 0 (on battery): sets the power profile when
  # that differs from the last time (remembered in /run until the next start).
  powerSource = pkgs.writeShellScript "mos-power-source" ''
    last=/run/mos-power-source
    [ -r $last ] && read -r was <$last && [ "$was" = "$1" ] && exit 0
    if [ "$1" = 1 ]; then profile=balanced; else profile=power-saver; fi
    ${pkgs.power-profiles-daemon}/bin/powerprofilesctl set $profile && echo "$1" >$last
  '';
  # Written by `mos-unlock remote` into /etc/nixos (flake.nix: mkInstalled's root).
  remoteUnlockKeys = meccanicosRoot + "/remote-unlock-keys";
  # Post-quantum hybrid key exchanges, most preferred first (OpenSSH 9.9+ / 9.0+).
  pqKex = [
    "mlkem768x25519-sha256"
    "sntrup761x25519-sha512"
    "sntrup761x25519-sha512@openssh.com"
  ];

  # mos-upgrade (also mos-update): the newest MeccanicOS release (or main, an
  # earlier release, a commit: --to) and NixOS packages, as one rebuild. Also run weekly by mos-auto-upgrade (--auto).
  mos-upgrade = pkgs.writeShellApplication {
    name = "mos-upgrade";
    runtimeInputs = [
      config.nix.package
      config.system.build.nixos-rebuild
      pkgs.jq
      pkgs.coreutils
      pkgs.gnused
      pkgs.gnugrep
      pkgs.gawk
      pkgs.git # git ls-remote: the release names
      pkgs.util-linux # flock: one update at a time
      pkgs.systemd # systemctl: is SSH in use (meccanicos.toml's ssh)
    ];
    text = ''
      export MECCANICOS_NAME=${lib.escapeShellArg distro.name}
    '' + builtins.readFile ../scripts/mos-upgrade.sh;
  };
in
{
  options.meccanicos.autoUpgrade = lib.mkOption {
    type = lib.types.bool;
    default = true;
    description = "Weekly background update, applied at the next boot.";
  };
  # Unlock the encrypted disk over SSH while the machine boots (wired network).
  # On by itself once `mos-unlock remote` has saved the allowed SSH keys
  # in /etc/nixos/remote-unlock-keys.
  options.meccanicos.remoteUnlock = lib.mkOption {
    type = lib.types.bool;
    default = builtins.pathExists remoteUnlockKeys;
    description = "Unlock the disk at boot over SSH (port 2222, wired network). See mos-unlock remote.";
  };
  # A wired network (DHCP) in the boot stage: remote unlock over SSH, and
  # a managed machine unlocking with a Tang server (managed.nix).
  options.meccanicos.initrdNetwork = lib.mkOption {
    type = lib.types.bool;
    default = config.meccanicos.remoteUnlock;
    internal = true;
    description = "Bring up the wired network (DHCP) while the machine boots, before the disk is unlocked.";
  };
  # SSH (the server, remote unlock at boot, a fleet server) agrees keys only with a
  # post-quantum hybrid exchange: a session recorded today can't be decrypted later with a
  # quantum computer. Clients older than OpenSSH 9.0 (2022) can't connect: off for them
  # (mos-config set security.ssh_pq_only off). README, "Post-quantum ready".
  options.meccanicos.sshPostQuantumOnly = lib.mkOption {
    type = lib.types.bool;
    default = true;
    description = "SSH servers accept only post-quantum key exchanges (ML-KEM or NTRU Prime hybrids).";
  };
  options.meccanicos.hibernate = lib.mkOption {
    type = lib.types.bool;
    default = true;
    description = "Hibernate (suspend to disk) into a RAM-sized swap file on the encrypted root.";
  };

  config = {
  # ---- Disk layout created by the installer (GPT partition labels) --------
  #   MOS_EFI   1 GiB FAT32  -> /boot
  #   MOS_CRYPT rest  LUKS2  -> /dev/mapper/cryptroot (ext4) -> /
  boot.initrd.luks.devices.cryptroot = {
    device = "/dev/disk/by-partlabel/MOS_CRYPT";
    allowDiscards = true;
  };
  fileSystems."/" = {
    device = "/dev/mapper/cryptroot";
    fsType = "ext4";
    options = [ "noatime" ];
  };
  fileSystems."/boot" = {
    device = "/dev/disk/by-partlabel/MOS_EFI";
    fsType = "vfat";
    options = [
      "umask=0077"
      "nofail"
    ];
  };
  zramSwap.enable = true; # compressed RAM swap, no swap partition needed

  # ---- Hibernation ----------------------------------------------------------
  # A swap file as large as the RAM, inside the encrypted root, so the
  # hibernation image is encrypted too. Made at boot (the installed system is
  # prebuilt, so its size can't be known in advance) and remade when the RAM
  # changes; skipped when the disk would be left with less than 10 GiB free.
  # Hibernation is only ever explicit (Log Out dialog, systemctl hibernate);
  # resuming needs the disk password, like any start.
  # zram stays the everyday swap (priority 5); the file has priority 0.
  # Resume needs no kernel parameters: systemd stores the file's location in
  # the HibernateLocation EFI variable, and the initrd resumes from it right
  # after the disk is unlocked.
  # Without the file (too little disk space), a lid set to hibernate
  # (mos-config power.lid) suspends instead: logind reads that override from
  # /run when it starts, hence before it.
  systemd.services.mos-swapfile = lib.mkIf config.meccanicos.hibernate {
    description = "Swap file for hibernation";
    wantedBy = [ "multi-user.target" ];
    after = [ "local-fs.target" ];
    before = [ "systemd-logind.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
    path = with pkgs; [
      util-linux
      coreutils
      gawk
    ];
    script = ''
      file=/var/lib/swap/hibernate
      gib=$((1024 * 1024 * 1024))
      ram=$(awk '/^MemTotal:/ {print $2 * 1024}' /proc/meminfo)
      size=$(((ram + gib - 1) / gib * gib)) # rounded up to whole GiB
      mkdir -p -m 700 /var/lib/swap
      if [ "$(stat -c %s "$file" 2>/dev/null)" != "$size" ]; then
        swapoff "$file" 2>/dev/null || true
        rm -f "$file" "$file.tmp"
        free=$(df -B1 --output=avail /var/lib/swap | tail -n1)
        if [ "$free" -lt $((size + 10 * gib)) ]; then
          echo "Not enough free disk space for a $((size / gib)) GiB swap file: hibernation is off"
          ${lidSuspends}
          exit 0
        fi
        fallocate -l "$size" "$file.tmp"
        chmod 600 "$file.tmp"
        mkswap -q "$file.tmp"
        mv "$file.tmp" "$file"
        echo "Created a $((size / gib)) GiB swap file for hibernation"
      fi
      grep -q "^$file " /proc/swaps || swapon -p 0 "$file"
    '';
  };
  services.fstrim.enable = true;

  # ---- Boot ---------------------------------------------------------------
  boot.loader.systemd-boot = {
    enable = true;
    configurationLimit = 10;
    editor = false; # no editing kernel cmdline at boot (security)
  };
  boot.loader.efi.canTouchEfiVariables = true;
  boot.plymouth.enable = true; # graphical LUKS passphrase prompt
  boot.kernelPackages = pkgs.linuxPackages; # LTS, same as the ISO (see iso.nix)

  # ---- Identity / locale (runtime-adjustable) ----------------------------
  networking.hostName = lib.mkDefault distro.hostName;
  # The running name follows networking.hostName. NixOS only writes
  # /etc/hostname, so without this a rebuild that renames the computer would
  # take effect at the next start. The script holds the name, so a rename
  # restarts it. Until a rebuild names it (local.nix or mos-config), the
  # prebuilt system uses the name picked in the installer
  # (/etc/meccanicos/hostname), in /etc/hostname too: systemd-hostnamed puts
  # that one back whenever asked to set a name (NetworkManager does, at start).
  # Each start (and the rebuild) links /etc/hostname to the system's again.
  # NixOS points hostnamed at /etc/static/hostname (the system's, always):
  # /etc/hostname is that same file, except while the installer's name holds.
  systemd.services.systemd-hostnamed.environment.SYSTEMD_ETC_HOSTNAME = lib.mkForce "/etc/hostname";
  systemd.services.mos-hostname =
    let
      name = lib.escapeShellArg config.networking.hostName;
    in
    {
      description = "Set the computer name";
      wantedBy = [ "sysinit.target" ];
      before = [
        "network-pre.target"
        "NetworkManager.service"
        "avahi-daemon.service"
        "systemd-hostnamed.service"
      ];
      wants = [ "network-pre.target" ];
      unitConfig.DefaultDependencies = false;
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
      };
      path = [
        pkgs.coreutils
        pkgs.hostname
      ];
      script = ''
        want=${name}
        if [ -e /etc/meccanicos/hostname ]; then
          picked=$(tr -d '[:space:]' < /etc/meccanicos/hostname)
          if [ -n "$picked" ] && [ ${name} = ${lib.escapeShellArg distro.hostName} ]; then
            want=$picked
            rm -f /etc/hostname
            echo "$want" > /etc/hostname
          else
            rm -f /etc/meccanicos/hostname # a rebuild names it now
          fi
        fi
        [ "$(hostname)" = "$want" ] || hostname "$want"
      '';
    };
  networking.networkmanager.enable = true;
  time.timeZone = lib.mkDefault null; # /etc/localtime written by the installer
  # Every language the installer offers (scripts/mos-install.py) works
  # without rebuilding; "all" would add ~0.2 GB of locales nobody can pick.
  i18n.supportedLocales = [
    "C.UTF-8/UTF-8"
    "be_BY.UTF-8/UTF-8"
    "bg_BG.UTF-8/UTF-8"
    "cs_CZ.UTF-8/UTF-8"
    "da_DK.UTF-8/UTF-8"
    "de_AT.UTF-8/UTF-8"
    "de_CH.UTF-8/UTF-8"
    "de_DE.UTF-8/UTF-8"
    "el_GR.UTF-8/UTF-8"
    "en_AU.UTF-8/UTF-8"
    "en_CA.UTF-8/UTF-8"
    "en_GB.UTF-8/UTF-8"
    "en_IE.UTF-8/UTF-8"
    "en_NZ.UTF-8/UTF-8"
    "en_SG.UTF-8/UTF-8"
    "en_US.UTF-8/UTF-8"
    "en_ZA.UTF-8/UTF-8"
    "es_AR.UTF-8/UTF-8"
    "es_ES.UTF-8/UTF-8"
    "es_MX.UTF-8/UTF-8"
    "et_EE.UTF-8/UTF-8"
    "fi_FI.UTF-8/UTF-8"
    "fr_BE.UTF-8/UTF-8"
    "fr_CA.UTF-8/UTF-8"
    "fr_FR.UTF-8/UTF-8"
    "he_IL.UTF-8/UTF-8"
    "hr_HR.UTF-8/UTF-8"
    "hu_HU.UTF-8/UTF-8"
    "is_IS.UTF-8/UTF-8"
    "it_IT.UTF-8/UTF-8"
    "ja_JP.UTF-8/UTF-8"
    "kk_KZ.UTF-8/UTF-8"
    "ko_KR.UTF-8/UTF-8"
    "lt_LT.UTF-8/UTF-8"
    "lv_LV.UTF-8/UTF-8"
    "mk_MK.UTF-8/UTF-8"
    "mt_MT.UTF-8/UTF-8"
    "nb_NO.UTF-8/UTF-8"
    "nl_NL.UTF-8/UTF-8"
    "pl_PL.UTF-8/UTF-8"
    "pt_BR.UTF-8/UTF-8"
    "pt_PT.UTF-8/UTF-8"
    "ro_RO.UTF-8/UTF-8"
    "ru_RU.UTF-8/UTF-8"
    "sk_SK.UTF-8/UTF-8"
    "sl_SI.UTF-8/UTF-8"
    "sr_RS/UTF-8" # glibc's name for sr_RS.UTF-8
    "sv_SE.UTF-8/UTF-8"
    "tr_TR.UTF-8/UTF-8"
    "uk_UA.UTF-8/UTF-8"
    "zh_CN.UTF-8/UTF-8"
    "zh_TW.UTF-8/UTF-8"
  ];
  # /etc/locale.conf and /etc/vconsole.conf are plain files written by the
  # installer, changed with localectl (mos-config's date and number formats) or
  # an editor.
  i18n.imperativeLocale = true;
  # Every shell takes LANG/LC_* from /etc/locale.conf, also those that start
  # without a login session (su, sudo -i).
  environment.extraInit = ''
    if [ -r /etc/locale.conf ]; then set -a; . /etc/locale.conf; set +a; fi
  '';
  services.xserver.displayManager.setupCommands = "${displaySetup}"; # greeter
  environment.etc."xdg/autostart/mos-display-setup.desktop".text = ''
    [Desktop Entry]
    Type=Application
    Name=Keyboard and screen setup
    NoDisplay=true
    Exec=${displaySetup}
  '';

  # ---- Users & security ---------------------------------------------------
  users.mutableUsers = true; # installer creates the user; passwords stay local
  users.users.root.hashedPassword = "!"; # no root login; use sudo
  security.sudo.wheelNeedsPassword = lib.mkDefault false; # passwordless sudo for wheel (local.nix may say true)
  # Off unless asked for: mos-config set security.ssh on (meccanicos.toml).
  services.openssh = {
    enable = lib.mkDefault false;
    openFirewall = true;
    settings = {
      # Keys only (~/.ssh/authorized_keys): no passwords, no keyboard-
      # interactive prompts, no root login.
      AuthenticationMethods = "publickey";
      PubkeyAuthentication = true;
      PasswordAuthentication = false;
      KbdInteractiveAuthentication = false;
      PermitEmptyPasswords = false;
      PermitRootLogin = "no";
      KexAlgorithms = lib.mkIf config.meccanicos.sshPostQuantumOnly pqKex;
    };
  };

  # ---- Updating the installed system --------------------------------------
  # /etc/nixos holds your own files and a flake.nix taking the rest from the
  # MeccanicOS repository's latest release (flake.nix: mkInstalled).
  environment.systemPackages = [
    (pkgs.writeShellApplication {
      name = "mos-unlock";
      runtimeInputs = [
        pkgs.systemd
        pkgs.openssh
        pkgs.coreutils
        pkgs.gnugrep
        pkgs.hostname
        pkgs.util-linux # findmnt, lsblk: the disk under /
        pkgs.gawk
        config.system.build.nixos-rebuild
      ];
      text = builtins.readFile ../scripts/mos-unlock.sh;
    })
    mos-upgrade
    # The old name: the same command.
    (pkgs.writeShellScriptBin "mos-update" ''exec ${mos-upgrade}/bin/mos-upgrade "$@"'')
    (pkgs.writeShellScriptBin "mos-rebuild" ''
      # Apply changes made in /etc/nixos (local.nix, meccanicos.toml, …)
      case "''${1-}" in
        -h | --help)
          echo "mos-rebuild - apply the changes made in /etc/nixos (local.nix, meccanicos.toml, ...)"
          echo
          echo "  mos-rebuild [NIXOS-REBUILD OPTIONS]   sudo nixos-rebuild switch --flake /etc/nixos#installed ..."
          exit 0 ;;
      esac
      exec sudo nixos-rebuild switch --flake /etc/nixos#installed "$@"
    '')
  ];

  # ---- Disk unlock with TPM / FIDO2 key (mos-unlock) --------------------
  # Enrolled tokens are used automatically at boot; the password always works.
  boot.initrd.systemd.tpm2.enable = true;
  boot.initrd.systemd.fido2.enable = true;
  security.tpm2.enable = true;

  # ---- Remote unlock over SSH (mos-unlock remote) -------------------------
  # The boot stage that asks for the disk password also gets a wired network
  # (DHCP) and an SSH server on port 2222: `ssh -p 2222 root@<machine>` goes
  # straight to the password prompt. Keys: /etc/nixos/remote-unlock-keys plus
  # every user's keys in local.nix. Its host key lives outside the store, in
  # /etc/secrets/initrd (made by mos-unlock remote).
  boot.initrd.systemd.network = lib.mkIf config.meccanicos.initrdNetwork {
    enable = true;
    networks."10-wired" = {
      matchConfig.Type = "ether";
      networkConfig.DHCP = "yes";
    };
  };
  boot.initrd.network.ssh = lib.mkIf config.meccanicos.remoteUnlock {
    enable = true;
    port = 2222;
    hostKeys = [ "/etc/secrets/initrd/ssh_host_ed25519_key" ];
    authorizedKeys = lib.concatMap (u: u.openssh.authorizedKeys.keys) (
      lib.filter (u: u.isNormalUser) (lib.attrValues config.users.users)
    );
    authorizedKeyFiles = lib.optional (builtins.pathExists remoteUnlockKeys) remoteUnlockKeys;
    extraConfig = lib.optionalString config.meccanicos.sshPostQuantumOnly ''
      KexAlgorithms ${lib.concatStringsSep "," pqKex}
    '';
  };
  boot.initrd.systemd.users.root.shell = lib.mkIf config.meccanicos.remoteUnlock "/bin/systemd-tty-ask-password-agent";
  # Wired network cards (and USB adapters) common on PCs, laptops and VMs
  # (VirtualBox: e1000, VMware: vmxnet3, Hyper-V: hv_netvsc).
  boot.initrd.availableKernelModules = lib.mkIf config.meccanicos.initrdNetwork [
    "e1000"
    "e1000e"
    "igb"
    "igc"
    "ixgbe"
    "i40e"
    "r8169"
    "tg3"
    "bnx2"
    "bnxt_en"
    "atlantic"
    "alx"
    "virtio_net"
    "vmxnet3"
    "hv_netvsc"
    "r8152"
    "ax88179_178a"
    "asix"
    "cdc_ether"
    "cdc_ncm"
  ];

  # ---- Crash dumps: keep only the newest ------------------------------------
  # Whenever a new dump lands, delete the older ones. (systemd also expires
  # dumps after two weeks.)
  systemd.paths.mos-coredump-cleanup = {
    wantedBy = [ "paths.target" ];
    pathConfig.PathChanged = "/var/lib/systemd/coredump";
  };
  systemd.services.mos-coredump-cleanup = {
    description = "Keep only the newest crash dump";
    serviceConfig.Type = "oneshot";
    path = [
      pkgs.coreutils
      pkgs.findutils
    ];
    script = ''
      cd /var/lib/systemd/coredump 2>/dev/null || exit 0
      ls -1t -- core.* 2>/dev/null | tail -n +2 | xargs -r rm -f --
    '';
  };

  # ---- Automatic updates ----------------------------------------------------
  # Weekly: the newest MeccanicOS release and NixOS packages (mos-upgrade
  # --auto), built for the next boot: nothing changes under your feet. A
  # notification asks you to restart.
  # Turn off in /etc/nixos/local.nix with:  meccanicos.autoUpgrade = false;
  systemd.services.mos-auto-upgrade = lib.mkIf config.meccanicos.autoUpgrade {
    description = "Update MeccanicOS (applied at next boot)";
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ];
    unitConfig.ConditionACPower = true; # not on battery
    serviceConfig = {
      Type = "oneshot";
      Nice = 15;
      IOSchedulingClass = "idle";
      ExecStart = "${mos-upgrade}/bin/mos-upgrade --auto";
    };
  };
  systemd.timers.mos-auto-upgrade = lib.mkIf config.meccanicos.autoUpgrade {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "weekly";
      Persistent = true;
      RandomizedDelaySec = "6h";
    };
  };
  # Tell the logged-in user when a newer system is waiting for a restart.
  systemd.user.services.mos-update-notice = {
    description = "Tell the user an update is ready";
    serviceConfig.Type = "oneshot";
    path = [
      pkgs.libnotify
      pkgs.coreutils
    ];
    script = ''
      seen="''${XDG_CACHE_HOME:-$HOME/.cache}/meccanicos/update-notified"
      mkdir -p "''${seen%/*}"
      # A version that didn't start (boot-fallback.nix): say so, once.
      skipped=$(cat /var/lib/meccanicos/boot-skipped 2>/dev/null || true)
      if [ -n "$skipped" ]; then
        [ "$(cat "$seen-skipped" 2>/dev/null)" = "$skipped" ] ||
          notify-send -i dialog-warning -t 0 "UPDATE // DID NOT START" \
            "The newest version failed to start 3 times. This is the one before it, and it works. Details: Updates."
        echo "$skipped" > "$seen-skipped"
      fi
      next=$(readlink -f /nix/var/nix/profiles/system)
      now=$(readlink -f /run/current-system)
      [ "$next" != "$now" ] || exit 0
      [ "$(cat "$seen" 2>/dev/null)" = "$next" ] && exit 0
      notify-send -i system-software-update -t 0 "UPDATE // READY" \
        "Restart the computer to finish updating ${distro.name}."
      echo "$next" > "$seen"
    '';
  };
  systemd.user.timers.mos-update-notice = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnStartupSec = "2min";
      OnUnitActiveSec = "1h";
    };
  };

  # ---- Laptops ----------------------------------------------------------------
  # Closing the lid suspends, on battery and on AC (never hibernates). With an
  # external screen connected (or a dock), it does nothing: work goes on there.
  # Only logind acts on the lid: XFCE's power manager leaves it alone
  # (modules/keyboard.nix).
  services.logind.settings.Login = {
    HandleLidSwitch = "suspend";
    HandleLidSwitchExternalPower = "suspend";
    HandleLidSwitchDocked = "ignore"; # logind: "docked" = a dock or a second screen
  };
  services.thermald.enable = pkgs.stdenv.hostPlatform.isx86; # Intel thermal management (idles on AMD)
  # Power-saver profile on battery, balanced on AC. Only when the power
  # source changes: some laptops repeat the charger's event while nothing
  # changed, which would undo a profile picked by hand.
  services.udev.extraRules = ''
    SUBSYSTEM=="power_supply", ATTR{type}=="Mains", ATTR{online}=="0", RUN+="${powerSource} 0"
    SUBSYSTEM=="power_supply", ATTR{type}=="Mains", ATTR{online}=="1", RUN+="${powerSource} 1"
  '';

  # ---- Nix ----------------------------------------------------------------
  nix.settings = {
    experimental-features = [
      "nix-command"
      "flakes"
    ];
    # A trusted user can become root through the Nix daemon: wheel only where its sudo
    # asks no password anyway, or that password would protect nothing.
    trusted-users = lib.optional (!config.security.sudo.wheelNeedsPassword) "@wheel";
  };
  # Identical files in the store become one (hard links), weekly, instead of
  # after every build (auto-optimise-store), which slowed each update down.
  nix.optimise = {
    automatic = true;
    dates = [ "weekly" ];
  };
  # /tmp and builds (mos-update, nixos-rebuild) on the disk, never in RAM: a
  # system rebuild can need several GB. (The live USB keeps them in RAM.)
  boot.tmp.useTmpfs = false;
  nix.settings.build-dir = "/nix/var/nix/builds";
  nix.gc = {
    automatic = true;
    dates = "weekly";
    options = "--delete-older-than 30d";
  };
  nixpkgs.config.allowUnfree = true; # this computer's own rebuilds; what ships: redistributable.nix
  documentation.nixos.enable = true;

  # VM guest helpers (harmless on real hardware).
  services.spice-vdagentd.enable = true;
  services.qemuGuest.enable = true;

  # ZFS is on the ISO only: here it would hold back kernel updates. In local.nix:
  # boot.supportedFilesystems.zfs = true; and a networking.hostId of its own.
  boot.supportedFilesystems.zfs = lib.mkDefault false;

  # The NixOS release this computer was installed with, never the one it runs:
  # services key their data migrations on it. mos-install writes it into
  # local.nix. Older installs have no such line there; they were all made
  # with 26.05, so that stays their value. The prebuilt system (no local.nix)
  # takes this release, as the installer writes.
  system.stateVersion = lib.mkDefault (
    if builtins.pathExists (meccanicosRoot + "/local.nix") then "26.05" else config.system.nixos.release
  );
  };
}
