#!/usr/bin/env bash
# mos-autorotate - turn portrait-native screens into landscape.
#
#   mos-autorotate          (runs by itself when X starts)
#   mos-autorotate --watch  (runs by itself at login, until logout)
#
# Turns natively portrait panels (taller than wide, as on many tablets and
# handhelds) 90° clockwise into landscape, and maps touchscreens and pens to
# the rotated screen. Mice and touchpads follow the rotation by themselves.
# Runs when X starts (greeter) and again at login; does nothing on screens
# that are already landscape or rotated, or when the installer's
# "Screen: Portrait" was chosen (ORIENTATION=portrait in /etc/meccanicos/settings).
#
# When no screen is on at all, it turns on the built-in one. A screen layout
# saved with another monitor plugged in can ask the built-in panel for a mode
# it cannot show, and the desktop then leaves it off at every login, with no
# screen left to fix it from. With --watch it keeps checking until logout
# (unplugging a monitor can do the same), and acts only when every screen
# stays off for two checks in a row, not in the moment between turning one
# off and another on.
set -uo pipefail
# The Nix package adds "set -e". Off: a screen that can't be changed must not
# end --watch, nor fail the login screen, which LightDM then doesn't start.
set +e

watch=false
case ${1-} in
    "") ;;
    --watch) watch=true ;;
    -h | --help | help) sed -n '/^# mos-autorotate - /,/^set -uo/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 0 ;;
    *) echo "mos-autorotate: unknown option $1 (mos-autorotate --help)" >&2; exit 2 ;;
esac

ROOT=${MECCANICOS_ROOT:-}     # testing
POLL=${MOS_AUTOROTATE_POLL:-3} # seconds between checks (--watch)
ORIENTATION=
# shellcheck disable=SC1091
[[ -r $ROOT/etc/meccanicos/settings ]] && . "$ROOT/etc/meccanicos/settings"

# "eDP-1 connected primary 800x1280+0+0 (normal left inverted right …) 155mm x 248mm"
# A screen that is on has a geometry after "connected"; one that is off has "(".
lit() { grep -qE '^\S+ connected (primary )?[0-9]+x[0-9]+\+' <<<"$1"; }

# Turn on the built-in panel (else the first connected screen) if none is on.
rescue() {
    local q out
    q=$(xrandr --query) || return
    lit "$q" && return
    out=$(awk '$2 == "connected" && $1 ~ /^(eDP|DSI|LVDS)/ { print $1; exit }' <<<"$q")
    [[ -n $out ]] || out=$(awk '$2 == "connected" { print $1; exit }' <<<"$q")
    [[ -n $out ]] || return
    echo "mos-autorotate: no screen was on: turning on $out" >&2
    xrandr --output "$out" --auto
}

rotate() {
    [[ $ORIENTATION == portrait ]] && return
    # An unrotated output has "(" right after its geometry; a rotated one has
    # "left"/"right"/"inverted" there.
    local rotated=() out target id info
    while read -r out _; do
        xrandr --output "$out" --rotate right && rotated+=("$out")
    done < <(xrandr --query | awk '
        / connected/ {
            for (i = 3; i <= NF; i++) if ($i ~ /^[0-9]+x[0-9]+\+/) break
            if (i > NF || $(i + 1) !~ /^\(/) next
            split($i, g, /[x+]/)
            if (g[2] + 0 > g[1] + 0) print $1
        }')
    ((${#rotated[@]})) || return 0

    # Touchscreens/pens report absolute positions, so they must be told about the
    # rotation. Map them to the built-in panel if it was rotated, else the first.
    target=${rotated[0]}
    for out in "${rotated[@]}"; do
        [[ $out == eDP* || $out == DSI* || $out == LVDS* ]] && target=$out && break
    done
    for id in $(xinput list --id-only 2>/dev/null); do
        info=$(xinput list --long "$id" 2>/dev/null) || continue
        grep -q 'slave  pointer' <<<"$info" || continue
        if grep -qi 'mode: direct' <<<"$info" || grep -qiE 'pen|stylus' <<<"${info%%$'\n'*}"; then
            xinput map-to-output "$id" "$target" || true
        fi
    done
}

rescue
rotate
$watch || exit 0

# Until logout (xrandr fails once X is gone). --current asks X what it has
# without probing the monitors again, so checking costs nothing.
dark=0
while q=$(xrandr --current 2>/dev/null); do
    if lit "$q"; then
        dark=0
    elif ((++dark >= 2)); then
        rescue
        rotate
        dark=0
    fi
    sleep "$POLL"
done
exit 0
