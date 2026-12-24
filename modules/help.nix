# help: the README as an offline manual, the same version as the system that
# carries it. "Help" in the command bar and `mos help [TOPIC]` open it
# (scripts/mos/main.py); over SSH `mos help` shows the README in the terminal.
# Built from the repo's own files, so it never drifts from them. The web page
# (www/) is not on the ISO, nor does it affect it, except the pictures the
# README shows, copied next to the manual; the tutorial video is on the
# desktop (tutorial.nix).
{
  lib,
  pkgs,
  distro,
  ...
}:
let
  dir = "share/${distro.id}/help";
  blob = "${distro.repo}/blob/main";
  readme = ../README.md;
  # Every www/ picture the README shows (<img src="www/...">), from this
  # repository: the manual then needs no network, and shows this version's.
  pictures = lib.unique (
    lib.concatMap (m: if builtins.isList m then m else [ ]) (
      builtins.split ''src="(www/[^"]+)"'' (builtins.readFile readme)
    )
  );
  copyPictures = lib.concatMapStrings (p: ''
    install -D -m 644 ${../. + "/${p}"} $out/${dir}/${p}
  '') pictures;
  help =
    pkgs.runCommand "${distro.id}-help"
      {
        nativeBuildInputs = [ pkgs.pandoc ];
      }
      ''
        mkdir -p $out/${dir}
        # The README's links that only work on GitHub (other files of the repo,
        # its Releases page) become full addresses. Its pictures stay www/...,
        # copied here below; the live CI badge (a picture from GitHub) is left out.
        sed -E \
          -e '/<img src="https:\/\/github\.com\/[^"]*\/badge\.svg/d' \
          -e 's#\]\(\.\./\.\./([^)]*)\)#](${distro.repo}/\1)#g' \
          -e 's#\]\(((modules|scripts|tests|branding|tools)/[^)#]*|LICENSE|CONTRIBUTING\.md|TODO\.md|flake\.nix|packages\.nix)\)#](${blob}/\1)#g' \
          ${readme} >README.md
        ${copyPictures}
        cp README.md $out/${dir}/README.md
        pandoc --from gfm --to html5 --standalone \
          --metadata pagetitle="${distro.name} manual" \
          --css manual.css \
          README.md -o $out/${dir}/manual.html
        cp ${./help-manual.css} $out/${dir}/manual.css
        # Nothing in the manual may load from the network.
        if grep -E 'src="https?://' $out/${dir}/manual.html; then
          echo "manual.html loads the above from the network" >&2
          exit 1
        fi
      '';
  launcher = pkgs.makeDesktopItem {
    name = "${distro.id}-help";
    desktopName = "Help (${distro.name})";
    comment = "The ${distro.name} manual, offline";
    icon = "help-browser";
    exec = "mos help";
    categories = [ "Utility" ];
  };
in
{
  environment.systemPackages = [
    help
    launcher
  ];
  # /run/current-system/sw/share/<id> (also tutorial.nix): where `mos help` looks.
  environment.pathsToLink = [ "/share/${distro.id}" ];
}
