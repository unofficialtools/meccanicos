# Automatic fallback (installed systems): a new version that doesn't start is
# given up for the one before it, without anyone at the computer.
#
# systemd-boot counts the starts of each new version, down from 3, in the name
# of its boot menu entry (nixos-HASH+3.conf). A start that gets as far as
# mos-boot-check wants removes the counter: the version is good, for ever. At 0
# the entry is skipped, and the newest version that works starts instead.
#
#   mos-boot-check     has this start worked? (before boot-complete.target,
#                      which systemd-bless-boot waits for)
#   mos-boot-retry     a counted start that failed restarts by itself: in the
#                      boot stage (emergency mode), after it, or when the check
#                      fails. A kernel panic restarts too (panic=30).
#   mos-boot-fallback  after a fallback: makes the version that works the
#                      current one (as "Go back" in mos-updates does) and notes
#                      which was skipped, for mos-updates and the fleet's agent
#
# Waiting at the disk password prompt is one start, however long it takes.
# Turning the computer off there does use one up: a version whose keyboard
# driver is broken looks just the same.
# Off: meccanicos.bootFallback = false; in /etc/nixos/local.nix.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  tries = 3;
  # Set by systemd-boot when the entry it started has a counter.
  efivars = "/sys/firmware/efi/efivars";
  counted = "${efivars}/LoaderBootCountPath-4a67b082-0a4c-41cf-b6c7-440b29bb8c4f";
  desktop = config.services.xserver.enable;
in
{
  options.meccanicos.bootFallback = lib.mkOption {
    type = lib.types.bool;
    default = true;
    description = "Go back to the previous version by itself when a new one fails to start ${toString tries} times.";
  };

  config = lib.mkIf config.meccanicos.bootFallback {
    boot.loader.systemd-boot.bootCounting = {
      enable = true;
      inherit tries;
    };
    boot.kernelParams = [ "panic=30" ];

    # The login screen must stay up for 10 seconds, but only on a computer
    # where it did at its last start: one without a screen may never show it,
    # and that is not the new version's fault.
    systemd.services.mos-boot-check = {
      description = "Check that this version of the system works";
      requiredBy = [ "boot-complete.target" ];
      wantedBy = [ "multi-user.target" ]; # every start: remember whether the desktop works here
      # Not a default dependency: multi-user.target doesn't wait for it.
      unitConfig.DefaultDependencies = false;
      after = [ "basic.target" ];
      before = [
        "boot-complete.target"
        "shutdown.target"
      ];
      conflicts = [ "shutdown.target" ];
      onFailure = [ "mos-boot-retry.service" ];
      restartIfChanged = false;
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        TimeoutStartSec = "5min";
      };
      path = [
        pkgs.coreutils
        config.systemd.package
      ];
      script = lib.optionalString desktop ''
        worked=/var/lib/meccanicos/desktop-works
        mkdir -p /var/lib/meccanicos
        steady=0
        for _ in $(seq 120); do
          if systemctl -q is-active display-manager.service; then
            steady=$((steady + 1))
            if [ "$steady" -ge 10 ]; then
              touch "$worked"
              exit 0
            fi
          else
            steady=0
          fi
          sleep 1
        done
        if [ -e ${counted} ]; then
          [ -e "$worked" ] || exit 0
          echo "The login screen did not start, and it did with the version before."
          exit 1
        fi
        rm -f "$worked"
      '';
    };

    systemd.services.mos-boot-retry = {
      description = "Restart after a failed start of a new version";
      wantedBy = [ "emergency.target" ];
      before = [ "shutdown.target" ];
      conflicts = [ "shutdown.target" ];
      restartIfChanged = false;
      unitConfig = {
        DefaultDependencies = false;
        ConditionPathExists = counted;
      };
      serviceConfig.Type = "oneshot";
      path = [
        pkgs.coreutils
        config.systemd.package
      ];
      script = ''
        # Already good (then something else went wrong, later): leave it alone.
        ! systemctl -q is-active systemd-bless-boot.service || exit 0
        msg="This new version did not start properly: restarting in a minute (after ${toString tries} tries, the version before it starts)."
        echo "$msg" | tee /dev/console || true
        sleep 60
        systemctl reboot || systemctl --force reboot
      '';
    };

    # The same in the boot stage (the disk can't be unlocked or mounted, ...).
    boot.initrd.systemd.services.mos-boot-retry = {
      description = "Restart after a failed start of a new version";
      wantedBy = [ "emergency.target" ];
      unitConfig.DefaultDependencies = false;
      serviceConfig.Type = "oneshot";
      script = ''
        if [ ! -d ${efivars} ] || [ -z "$(ls -A ${efivars})" ]; then
          modprobe efivarfs || true
          mount -t efivarfs efivarfs ${efivars} || true
        fi
        [ -e ${counted} ] || exit 0
        echo "This new version did not start: restarting in a minute (after ${toString tries} tries, the version before it starts)." >/dev/console || true
        sleep 60
        systemctl --force reboot
      '';
    };

    systemd.services.mos-boot-fallback = {
      description = "After an automatic fallback, keep the version that works";
      wantedBy = [ "multi-user.target" ];
      before = [ "mos-fleet-agent.service" ];
      unitConfig.RequiresMountsFor = [
        "/boot"
        "/var/lib/meccanicos"
      ];
      restartIfChanged = false;
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
      };
      path = [
        pkgs.coreutils
        pkgs.gnugrep
        config.nix.package
      ];
      script = builtins.readFile ../scripts/mos-boot-fallback.sh;
    };
  };
}
