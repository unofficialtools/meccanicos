#!/usr/bin/env bash
# mos-boot-fallback - at each start (modules/boot-fallback.nix): did systemd-boot
# skip the current version because it failed to start 3 times? Then the
# version running now becomes the current one again, and
# /var/lib/meccanicos/boot-skipped says which was skipped: "NUMBER STORE-PATH".
# The note goes away once a later version has started. Nothing is deleted:
# mos-rebuild builds the skipped version again, with 3 new tries.
set -euo pipefail

ROOT=${MECCANICOS_ROOT:-} # testing
PROFILES=$ROOT/nix/var/nix/profiles
NOTE=$ROOT/var/lib/meccanicos/boot-skipped

number() { # system-12-link -> 12
    local n=${1##*/}
    n=${n#system-}
    echo "${n%-link}"
}

[[ -L $PROFILES/system ]] || exit 0
current=$(number "$(readlink "$PROFILES/system")")
want=$(readlink -f "$PROFILES/system")
running=$(readlink -f "$ROOT/run/booted-system")

if [[ $want == "$running" ]]; then
    if [[ -r $NOTE ]]; then
        read -r skipped _ <"$NOTE" || true
        if ((current > ${skipped:-0})); then rm -f "$NOTE"; fi
    fi
    exit 0
fi

# Another version than the current one: picked in the boot menu, or no tries left?
gone=
for entry in "$ROOT"/boot/loader/entries/nixos-*+0*.conf; do
    [[ -e $entry ]] || continue
    if grep -qF "init=$want/init" "$entry"; then gone=1; fi
done
[[ $gone ]] || exit 0

back=0
for link in "$PROFILES"/system-*-link; do
    [[ $(readlink -f "$link") == "$running" ]] || continue
    n=$(number "$link")
    if ((n > back)); then back=$n; fi
done
mkdir -p "${NOTE%/*}"
echo "$current $want" >"$NOTE"
echo "System $current failed to start 3 times: skipped."
if ((back > 0)); then
    nix-env -p "$PROFILES/system" --switch-generation "$back"
fi
