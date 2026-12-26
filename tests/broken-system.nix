# A copy of an installed system that never gets past the boot stage (the install
# test's bad upgrade): rd.systemd.unit=emergency.target on its kernel command line.
# Built inside the VM, offline, from what that system has.
{ system }:
let
  path = builtins.storePath system;
in
derivation {
  name = "nixos-system-broken";
  system = builtins.currentSystem;
  builder = "${path}/sw/bin/bash";
  PATH = "${path}/sw/bin";
  args = [
    "-c"
    ''
      set -e
      cp -a ${path} $out
      chmod -R u+w $out
      cd $out
      # Its own path, in the text files (a program's strings can't change length).
      grep -rlIF ${path} . | while read -r f; do sed -i "s|${path}|$out|g" "$f"; done
      sed -i 's|"kernelParams": *\[|&"rd.systemd.unit=emergency.target",|' boot.json
      # Real systems don't have the test VM's instant crash when the boot stage fails.
      sed -i 's|"boot.panic_on_fail",||' boot.json
      if grep -q panic_on_fail boot.json; then exit 1; fi
      grep -q "init.*$out/init" boot.json
      grep -q rd.systemd.unit boot.json
    ''
  ];
}
