#!/usr/bin/env bash
# mirror-isos.sh - keep the newest releases' ISOs, each as one file, on
# DigitalOcean Spaces: a convenience for people who download in a browser.
#
#   ./start mirror              (the release workflow runs it too)
#
# GitHub limits release files to 2 GB, so releases hold the ISO in parts; those
# stay what mos-usb and get-iso use. This copies the newest KEEP (3) releases'
# ISOs, joined and checked against each release's SHA256SUMS, writes index.html
# (the page the web site links to) and removes older ISOs. Run again, it only
# uploads what is missing.
#
# Credentials: rclone's RCLONE_CONFIG_SPACES_* variables, from the environment
# (GitHub's secrets) or from ~/.config/meccanicos/spaces.env. Never in this repository.
set -euo pipefail

REPO=${GH_REPO:-unofficialtools/meccanicos}
KEEP=${KEEP:-3}
BUCKET=stored-media DIR=meccanicos-isos
URL=https://$BUCKET.sfo3.digitaloceanspaces.com/$DIR
DEST=spaces:$BUCKET/$DIR
ENV_FILE=${XDG_CONFIG_HOME:-$HOME/.config}/meccanicos/spaces.env

if [[ -z ${RCLONE_CONFIG_SPACES_SECRET_ACCESS_KEY:-} && -r $ENV_FILE ]]; then
    set -a
    # shellcheck disable=SC1090 # the user's own file
    . "$ENV_FILE"
    set +a
fi
[[ -n ${RCLONE_CONFIG_SPACES_SECRET_ACCESS_KEY:-} ]] ||
    { echo "mirror-isos: no credentials (set RCLONE_CONFIG_SPACES_* or write $ENV_FILE)" >&2; exit 1; }
export RCLONE_CONFIG_SPACES_TYPE=s3 RCLONE_CONFIG_SPACES_PROVIDER=DigitalOcean \
    RCLONE_CONFIG_SPACES_ENDPOINT=sfo3.digitaloceanspaces.com RCLONE_CONFIG_SPACES_NO_CHECK_BUCKET=true

work=$(mktemp -d "${TMPDIR:-/var/tmp}/mirror-isos.XXXXXX")
trap 'rm -rf "$work"' EXIT

mapfile -t tags < <(gh api "repos/$REPO/releases" --paginate \
    --jq '.[] | select(.draft or .prerelease | not) | .tag_name' | grep '^v' | sort -rV | head -n "$KEEP")
((${#tags[@]})) || { echo "mirror-isos: no releases found" >&2; exit 1; }

there=$(rclone lsf --files-only --format ps --separator ' ' "$DEST" 2>/dev/null || true)
keep=() rows=""
for tag in "${tags[@]}"; do
    rm -rf "${work:?}/rel" && mkdir "$work/rel"
    gh release download "$tag" -R "$REPO" -D "$work/rel" -p SHA256SUMS
    read -r sum iso < <(awk '$2 ~ /^meccanicos-[A-Za-z0-9._-]+\.iso$/ { print $1, $2; exit }' "$work/rel/SHA256SUMS") ||
        { echo "mirror-isos: $tag lists no ISO" >&2; exit 1; }
    keep+=("$iso")
    size=$(gh api "repos/$REPO/releases/tags/$tag" --jq "[.assets[] | select(.name | startswith(\"$iso.part\")) | .size] | add")
    if grep -qxF "$iso $size" <<<"$there"; then
        echo "$tag: $iso is there already"
    else
        echo "$tag: copying $iso"
        gh release download "$tag" -R "$REPO" -D "$work/rel" -p "$iso.part*"
        for part in "$work/rel/$iso".part*; do # one at a time: half the disk space
            cat "$part" >>"$work/rel/$iso"
            rm "$part"
        done
        echo "$sum  $work/rel/$iso" | sha256sum -c --quiet
        rclone copyto "$work/rel/$iso" "$DEST/$iso" --s3-acl public-read \
            --s3-chunk-size 64M --s3-upload-concurrency 6 --stats 60s --stats-one-line --stats-log-level NOTICE
    fi
    rows+="<li><a href=\"$iso\"><b>$tag</b> &middot; $(numfmt --to=si --suffix=B "$size")</a><br><code>$sum</code></li>"$'\n'
done

cat >"$work/index.html" <<HTML
<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Download MeccanicOS</title>
<style>
body { margin: 0 auto; max-width: 760px; padding: 48px 16px; background: #000; color: #e4e4e4; font: 16px/1.6 Inter, system-ui, sans-serif; }
a { color: #ffaf00; } li { margin: 0 0 20px; } code { color: #9aa3a5; font-size: 12.5px; overflow-wrap: anywhere; }
</style></head><body>
<h1>Download MeccanicOS</h1>
<p>The newest releases, each as one ISO file (64-bit Intel/AMD computers), newest first. Under each: its SHA-256.</p>
<ul>
$rows</ul>
<p>Next: <a href="https://github.com/unofficialtools/meccanicos#2-write-it-to-a-usb-stick">write it to a USB stick</a>,
or let <a href="https://meccanicos.com/#usb">mos-usb</a> download it and make the USB drive for you.</p>
<p>Check a download against the <a href="https://github.com/$REPO/releases">SHA256SUMS of its release on GitHub</a>.</p>
</body></html>
HTML
rclone copyto "$work/index.html" "$DEST/index.html" --s3-acl public-read \
    --header-upload "Content-Type: text/html; charset=utf-8" --header-upload "Cache-Control: max-age=300"

# Older ISOs go last, once the page no longer links to them. Only our own names.
rclone lsf --files-only "$DEST" | while read -r f; do
    [[ $f == meccanicos-v*.iso ]] || continue
    printf '%s\n' "${keep[@]}" | grep -qxF "$f" && continue
    echo "removing the older $f"
    rclone deletefile "$DEST/$f"
done
echo "Done: $URL/index.html"
