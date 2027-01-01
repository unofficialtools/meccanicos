#!/usr/bin/env bash
# Give a remote NixOS machine the MeccanicOS shell: the teal/sand/amber prompt,
# Atuin history, zoxide, fzf, eza/bat aliases, direnv, tmux "main" session,
# Jed as $EDITOR, mc and yazi in MeccanicOS colours, offline tldr.
# Terminal only: none of the desktop (Xfce, fonts, open/print, podman).
#
#   scripts/mos-remote-shell.sh root@HOST            # install and switch
#   scripts/mos-remote-shell.sh root@HOST --dry-run  # build only, don't switch
#   scripts/mos-remote-shell.sh root@HOST --remove   # take it out again
#
# It copies the module to /etc/nixos/meccanicos-shell.nix, adds it to the
# imports of /etc/nixos/configuration.nix (backed up first, once), and runs
# nixos-rebuild on the machine. Running it again updates the module.
set -euo pipefail

target=${1:?usage: $0 user@host [--dry-run|--remove]}
[[ $target != -* ]] || { echo "not a user@host: $target" >&2; exit 2; } # ssh would take it as an option
mode=${2:-switch}
case $mode in
  switch | --dry-run | --remove) ;;
  *) echo "unknown option: $mode" >&2; exit 2 ;;
esac

module=$(cat <<'NIX'
# MeccanicOS shell (terminal only), from MeccanicOS's modules/shell.nix.
# Installed by mos-remote-shell.sh; rerun it to update, --remove to undo.
{ lib, pkgs, ... }:
let
  style = {
    ink = "#121417"; base = "#1a1d21"; raised = "#24282d"; line = "#3a4048";
    text = "#e8e6e1"; dim = "#8b929a"; amber = "#f8a800";
  };
  toml = pkgs.formats.toml { };
  tldrPages = pkgs.fetchFromGitHub {
    owner = "tldr-pages";
    repo = "tldr";
    rev = "v2.3";
    hash = "sha256-uMQ9Bul2g86AEcFYmFD9sOnUJaz08fguy9HENnKLwik=";
  };
  tldrCache = pkgs.runCommand "tldr-cache" { } ''
    mkdir -p $out/tldr-pages
    cp -r ${tldrPages}/pages $out/tldr-pages/pages.en
  '';
  yaziWrapper = pkgs.writeShellScriptBin "yazi" ''
    if [ -z "''${YAZI_CONFIG_HOME:-}" ] && [ ! -d "''${XDG_CONFIG_HOME:-$HOME/.config}/yazi" ]; then
      export YAZI_CONFIG_HOME=/etc/xdg/yazi
    fi
    exec ${pkgs.yazi}/bin/yazi "$@"
  '';
  yaziTheme =
    theme:
    pkgs.runCommand "theme.toml" { nativeBuildInputs = [ pkgs.python3 ]; } ''
      cp ${theme} $out
      chmod +w $out
      python3 - ${pkgs.yazi-unwrapped.srcs.code_src}/yazi-config/preset/theme-dark.toml >>$out <<'EOF'
      import json, sys, tomllib
      icon = tomllib.load(open(sys.argv[1], "rb"))["icon"]
      print("\n[icon]")
      for key, rules in icon.items():
          items = ", ".join(
              "{ " + ", ".join(f"{k} = {json.dumps(v, ensure_ascii=False)}" for k, v in r.items() if k != "fg") + " }"
              for r in rules
          )
          print(f"{key} = [{items}]")
      EOF
    '';
  jedDefaults = pkgs.writeText "defaults.sl" ''
    _Jed_Default_Color_Scheme = "meccanicos";
    require ("keydefs");
    define keybindings_hook (emulation)
    {
       if (emulation != "emacs") return;
       foreach $1 ([Key_Del, "\e[3~"]) setkey ("delete_char_cmd", $1);
       foreach $1 ([Key_Home, "\e[H", "\eOH", "\e[1~"]) setkey ("beg_of_line", $1);
       foreach $1 ([Key_End, "\e[F", "\eOF", "\e[4~"]) setkey ("eol_cmd", $1);
    }
  '';
  jedColors = pkgs.writeText "meccanicos.sl" ''
    $1 = "color250"; $2 = "default";
    set_color("normal", $1, $2);
    set_color("status", "color250", "color235");
    set_color("region", "color254", "color238");
    set_color("message", "color245", $2);
    set_color("error", "color203", $2);
    set_color("cursor", "color235", "color254");
    set_color("cursorovr", "color235", "color214");
    set_color("linenum", "color242", $2);
    set_color("menu", $1, "color235");
    set_color("menu_char", "color214", "color235");
    set_color("menu_popup", $1, "color235");
    set_color("menu_shadow", "color233", $2);
    set_color("menu_selection", "color254", "color238");
    set_color("menu_selection_char", "color214", "color238");
    set_color("operator", $1, $2);
    set_color("delimiter", $1, $2);
    set_color("number", "color216", $2);
    set_color("comment", "color245", $2);
    set_color("string", "color114", $2);
    set_color("keyword", "color180", $2);
    set_color("keyword1", "color109", $2);
    set_color("keyword2", "color144", $2);
    set_color("keyword3", "color153", $2);
    set_color("keyword4", "color141", $2);
    set_color("keyword5", $1, $2);
    set_color("keyword6", $1, $2);
    set_color("keyword7", $1, $2);
    set_color("keyword8", $1, $2);
    set_color("keyword9", $1, $2);
    set_color("preprocess", "color170", $2);
    set_color("dollar", "color170", $2);
    set_color("...", "color203", $2);
    set_color("url", "color73", $2);
    set_color("trailing_whitespace", "color238", "color236");
    set_color("tab", "color239", $2);
    set_color("italic", "color245", $2);
    set_color("underline", "color114", $2);
    set_color("bold", "color254", $2);
    set_color("html", "color180", $2);
  '';
  mcSkin = pkgs.writeText "meccanicos256.ini" ''
    [skin]
        description = MeccanicOS (256 colours)
        256colors = true

    [Lines]
        horiz = ─
        vert = │
        lefttop = ┌
        righttop = ┐
        leftbottom = └
        rightbottom = ┘
        topmiddle = ┬
        bottommiddle = ┴
        leftmiddle = ├
        rightmiddle = ┤
        cross = ┼
        dhoriz = ─
        dvert = │
        dlefttop = ┌
        drighttop = ┐
        dleftbottom = └
        drightbottom = ┘
        dtopmiddle = ─
        dbottommiddle = ─
        dleftmiddle = ├
        drightmiddle = ┤

    [core]
        _default_ = color250;default
        selected = color254;color238;bold
        marked = color214;;bold
        markselect = color214;color238;bold
        gauge = color235;color214
        input = color254;color236
        inputmark = color235;color214
        inputunchanged = color245;color236
        commandlinemark = color235;color214
        reverse = color254;color238
        header = color254;;bold
        disabled = color242;color235

    [dialog]
        _default_ = color250;color235
        dhotnormal = color214
        dfocus = color235;color214;bold
        dhotfocus = color235;color214;bold
        dtitle = color254;;bold

    [error]
        _default_ = color254;color52
        errdfocus = color235;color214;bold
        errdhotnormal = color214;color52
        errdhotfocus = color235;color214;bold
        errdtitle = color254;;bold

    [filehighlight]
        directory = color254;;bold
        executable = color114
        symlink = color73
        hardlink =
        stalelink = color203
        device = color170
        special = color142
        core = color197
        temp = color242
        archive = color172
        doc = color153
        source = color109
        media = color141
        graph = color216
        database = color103

    [menu]
        _default_ = color250;color235
        menusel = color254;color238;bold
        menuhot = color214
        menuhotsel = color214;color238;bold
        menuinactive = color242

    [popupmenu]
        _default_ = color250;color235
        menusel = color254;color238;bold
        menutitle = color254;;bold

    [buttonbar]
        button = color250;color235
        hotkey = color214;default;bold

    [statusbar]
        _default_ = color250;color235

    [help]
        _default_ = color250;color235
        helpitalic = color245
        helpbold = color254;;bold
        helplink = color214
        helpslink = color235;color214;bold
        helptitle = color254;;bold

    [editor]
        _default_ = color250;default
        editbold = color254;;bold
        editmarked = color254;color238;bold
        editwhitespace = color238;color236
        editlinestate = color242;color235
        bookmark = ;color237
        bookmarkfound = ;color238;bold
        editrightmargin = ;color235;bold

    [viewer]
        _default_ = color250;default
        viewbold = color254;;bold
        viewunderline = ;;underline
        viewselected = color235;color214;bold

    [diffviewer]
        changedline = color231;color29
        changednew = color232;color78
        changed = color231;color39
        added = color232;color81
        removed = ;color234
        error = color231;color160

    [widget-common]
        sort-sign-up = ↑
        sort-sign-down = ↓

    [widget-panel]
        hiddenfiles-sign-show = •
        hiddenfiles-sign-hide = ○
        history-prev-item-sign = «
        history-next-item-sign = »
        history-show-list-sign = ^

    [widget-scollbar]
        first-vert-char = ↑
        last-vert-char = ↓
        first-horiz-char = «
        last-horiz-char = »
        current-char = ■
        background-char = ▒
  '';
in
{
  # mc: skin meccanicos256, F4 edits with $EDITOR (Jed). Jed: MeccanicOS colours,
  # Delete/Home/End bound.
  nixpkgs.overlays = [
    (final: prev: {
      mc = prev.mc.overrideAttrs (old: {
        postInstall = (old.postInstall or "") + ''
          cp ${mcSkin} $out/share/mc/skins/meccanicos256.ini
          cat > $out/etc/mc/mc.ini <<'EOF'
        [Midnight-Commander]
        skin=meccanicos256
        use_internal_edit=false
        EOF
        '';
      });
      jed = prev.jed.overrideAttrs (old: {
        postInstall = (old.postInstall or "") + ''
          cp ${jedColors} $out/share/jed/lib/colors/meccanicos.sl
          cp ${jedDefaults} $out/share/jed/lib/defaults.sl
        '';
      });
    })
  ];

  programs.git = {
    enable = true;
    config.core.editor = "jed";
  };

  users.defaultUserShell = pkgs.bashInteractive;
  environment.variables.NIX_SHELL_PRESERVE_PROMPT = "1";
  programs.bash = {
    completion.enable = true;
    # Teal bar: user@host #N (shell depth per tty), the directory in sand,
    # [git branch] in orange; then an orange "> " on its own line.
    promptInit = ''
      _meccanicos_tty=$(tty 2>/dev/null)
      if [ "''${MOS_SHELL_TTY:-}" = "$_meccanicos_tty" ]; then
        MOS_SHELL_DEPTH=$((''${MOS_SHELL_DEPTH:-0} + 1))
      else
        MOS_SHELL_DEPTH=1
      fi
      export MOS_SHELL_TTY=$_meccanicos_tty MOS_SHELL_DEPTH
      unset _meccanicos_tty
      PS1='\[\e[38;5;253;48;5;23m\] \u@\h #$MOS_SHELL_DEPTH \[\e[38;5;180m\]\w \[\e[38;5;214m\]$(b=$(git branch -q --show-current 2>/dev/null) && [ -n "$b" ] && printf "[%s] " "$b")\[\e[0m\]\n\[\e[38;5;214m\]>\[\e[0m\] '
    '';
    interactiveShellInit = lib.mkBefore ''
      HISTSIZE=50000
      HISTFILESIZE=50000
      HISTCONTROL=ignoreboth
      shopt -s histappend autocd

      source ${pkgs.fzf}/share/fzf/key-bindings.bash   # Ctrl-T files, Alt-C dirs
      export FZF_DEFAULT_COMMAND='fd --type f --hidden --exclude .git'
      export FZF_CTRL_T_COMMAND="$FZF_DEFAULT_COMMAND"
      export FZF_DEFAULT_OPTS='--height 40% --layout=reverse --border --color=bg+:${style.raised},fg+:${style.text},hl:${style.amber},hl+:${style.amber},info:${style.dim},prompt:${style.amber},pointer:${style.amber},marker:${style.amber},border:${style.line}'
      # y: yazi that leaves the shell in the folder you were in when you quit.
      y() {
        local tmp cwd
        tmp=$(mktemp -t yazi-cwd.XXXXXX)
        yazi "$@" --cwd-file="$tmp"
        IFS= read -r -d "" cwd < "$tmp"
        [[ -n $cwd && $cwd != "$PWD" ]] && builtin cd -- "$cwd"
        rm -f -- "$tmp"
      }
    '';
    shellAliases = {
      ls = "eza --group-directories-first";
      ll = "eza -l --git --group-directories-first";
      la = "eza -la --git --group-directories-first";
      lt = "eza --tree --level=2";
      cat = "bat --paging=never --style=plain";
      tldr = "tldr --quiet";
      trash = "trash-put";
    };
  };

  # Plain `tmux` attaches to the "main" session, creating it if needed.
  programs.tmux = {
    enable = true;
    extraConfig = ''
      set -g base-index 1
      setw -g pane-base-index 1
      bind | split-window -h
      bind - split-window -v
      bind h select-pane -L
      bind j select-pane -D
      bind k select-pane -U
      bind l select-pane -R
      bind r source-file /etc/tmux.conf \; source-file -q ~/.tmux.conf \; display-message "tmux config reloaded"
      set -g status-left '#S '
      set -g status-right '''
      source-file -q ~/.tmux.conf
    '';
  };
  environment.interactiveShellInit = ''
    tmux() {
      if [ "$#" -eq 0 ]; then command tmux new-session -A -s main
      else command tmux "$@"; fi
    }
  '';

  programs.direnv = {
    enable = true;
    silent = true;
  };
  programs.atuin = {
    enable = true;
    flags = [ "--disable-up-arrow" ];
    settings = {
      auto_sync = false;
      update_check = false;
      style = "compact";
      inline_height = 20;
      search_mode = "fuzzy";
      filter_mode_shell_up_key_binding = "session";
    };
  };
  programs.zoxide.enable = true;
  programs.zoxide.flags = [ ];

  # yazi: config in /etc/xdg/yazi until the user makes ~/.config/yazi.
  environment.etc."xdg/yazi/yazi.toml".source = toml.generate "yazi.toml" {
    mgr = {
      ratio = [ 2 3 5 ];
      sort_dir_first = true;
    };
  };
  environment.etc."xdg/yazi/theme.toml".source = yaziTheme (
    let
      c = style // {
        teal = "#5fafaf";
        green = "#87d787";
        red = "#ff5f5f";
        source = "#87afaf";
        media = "#af87ff";
        archive = "#d78700";
        image = "#ffaf87";
      };
      on = fg: bg: { inherit fg bg; };
      cursor = on c.text c.raised // { bold = true; };
      frame = {
        border.fg = c.line;
        title = { fg = c.text; bold = true; };
      };
    in
    toml.generate "theme.toml" {
      mgr = {
        cwd = { fg = c.text; bold = true; };
        find_keyword = { fg = c.amber; bold = true; };
        find_position = { fg = c.dim; bold = true; };
        marker_copied = on c.green c.green;
        marker_cut = on c.red c.red;
        marker_marked = on c.teal c.teal;
        marker_selected = on c.amber c.amber;
        count_copied = on c.ink c.green;
        count_cut = on c.ink c.red;
        count_selected = on c.ink c.amber;
        border_style.fg = c.line;
      };
      tabs = {
        active = on c.ink c.amber // { bold = true; };
        inactive = on c.dim c.raised;
      };
      mode = {
        normal_main = on c.ink c.amber // { bold = true; };
        normal_alt = on c.text c.raised;
        select_main = on c.ink c.text // { bold = true; };
        select_alt = on c.text c.raised;
        unset_main = on c.ink c.red // { bold = true; };
        unset_alt = on c.red c.raised;
      };
      indicator = { parent = cursor; current = cursor; };
      status = {
        perm_sep.fg = c.line;
        perm_type.fg = c.dim;
        perm_read.fg = c.text;
        perm_write.fg = c.amber;
        perm_exec.fg = c.green;
        progress_normal = on c.amber c.raised;
        progress_error = on c.red c.raised;
      };
      which = {
        mask.bg = c.base;
        cand.fg = c.amber;
        rest.fg = c.dim;
        desc.fg = c.text;
        separator_style.fg = c.line;
      };
      confirm = frame;
      spot = frame // { tbl_col.fg = c.dim; tbl_cell = cursor; };
      pick = frame // { active = { fg = c.amber; bold = true; }; };
      input = frame // { value.fg = c.text; selected = on c.ink c.amber; };
      cmp = frame // { active = cursor; };
      tasks = frame // { hovered = { fg = c.amber; bold = true; }; };
      help = {
        on.fg = c.amber;
        run.fg = c.text;
        hovered = cursor;
        footer = on c.text c.raised;
      };
      notify = {
        title_info.fg = c.green;
        title_warn.fg = c.amber;
        title_error.fg = c.red;
      };
      filetype.rules = [
        { url = "*/"; fg = c.text; bold = true; }
        { url = "*"; is = "orphan"; fg = c.red; }
        { url = "*"; is = "link"; fg = c.teal; }
        { url = "*"; is = "exec"; fg = c.green; }
        { mime = "image/*"; fg = c.image; }
        { mime = "{audio,video}/*"; fg = c.media; }
        { mime = "application/{zip,rar,7z*,tar,gzip,xz,zstd,bzip*,lzma,compress,archive,cpio,arj,xar,ms-cab*}"; fg = c.archive; }
        { url = "*.{c,h,cc,cpp,hpp,py,sh,rs,go,js,ts,java,lua,nix,pl,rb,el,sl}"; fg = c.source; }
        { mime = "vfs/{absent,stale}"; fg = c.dim; }
      ];
    }
  );
  environment.etc."xdg/yazi/keymap.toml".source = toml.generate "keymap.toml" {
    mgr.prepend_keymap = [
      { on = "<Enter>"; run = "plugin smart-enter"; desc = "Enter the folder, or open the file"; }
      { on = "<C-o>"; run = "plugin smart-enter"; desc = "Enter the folder, or open the file"; }
    ];
  };
  environment.etc."xdg/yazi/plugins/smart-enter.yazi".source = pkgs.yaziPlugins.smart-enter;

  environment.sessionVariables = {
    EDITOR = "jed";
    VISUAL = "jed";
    PAGER = "less";
    LESS = "-R --mouse";
    MANPAGER = "sh -c 'col -bx | bat -l man -p'";
    MANROFFOPT = "-c";
    BAT_THEME = "Nord";
    TEALDEER_CONFIG_DIR = "/etc/tealdeer";
  };
  environment.etc."tealdeer/config.toml".text = ''
    [directories]
    cache_dir = "${tldrCache}"
    [updates]
    auto_update = false
    [display]
    compact = false
    use_pager = false
  '';

  environment.systemPackages = with pkgs; [
    fzf eza bat fd ripgrep
    jed mc less vim
    yazi (lib.hiPrio yaziWrapper)
    tealdeer man-pages man-pages-posix
    git lazygit trash-cli
    btop ncdu duf jq file
  ];
  documentation.man.cache.enable = true;
}
NIX
)

# Runs on the remote machine as root: $1 = switch | --dry-run | --remove;
# the module is written from the heredoc spliced in at @MODULE@.
remote=$(cat <<'SH'
set -euo pipefail
mode=$1
cd /etc/nixos
[ -f configuration.nix ] || { echo "no /etc/nixos/configuration.nix" >&2; exit 1; }
[ -e flake.nix ] && echo "note: /etc/nixos/flake.nix exists; configuration.nix must be one of its modules" >&2
[ -f configuration.nix.pre-meccanicos ] || cp -p configuration.nix configuration.nix.pre-meccanicos
chmod u+w configuration.nix
if [ "$mode" = --remove ]; then
  sed -i '/\.\/meccanicos-shell\.nix/d' configuration.nix
  rm -f meccanicos-shell.nix
else
  cat > meccanicos-shell.nix <<'MECCANICOS_MODULE_EOF'
@MODULE@
MECCANICOS_MODULE_EOF
  if ! grep -q '\./meccanicos-shell\.nix' configuration.nix; then
    if grep -qE '^\s*imports\s*=\s*\[' configuration.nix; then
      sed -i -E '0,/^(\s*)imports\s*=\s*\[/s//&\n    .\/meccanicos-shell.nix # MeccanicOS shell (mos-remote-shell.sh)/' configuration.nix
    else
      echo "configuration.nix has no 'imports = [' line; add ./meccanicos-shell.nix to its imports by hand" >&2
      exit 1
    fi
  fi
fi
[ -e flake.nix ] && git -C /etc/nixos add meccanicos-shell.nix 2>/dev/null || true
if [ "$mode" = --dry-run ]; then
  nixos-rebuild build
  echo "built OK (not switched)"
else
  nixos-rebuild switch
  echo "done: log in again (or run 'exec bash -l') to get the new shell"
fi
SH
)

# (Spliced by hand, not ${remote/@MODULE@/$module}: there `&` would mean the match.)
# $mode expands here on purpose: it is one of switch, --dry-run, --remove (checked above).
# shellcheck disable=SC2029
{
  printf '%s' "${remote%%@MODULE@*}"
  printf '%s' "$module"
  printf '%s\n' "${remote#*@MODULE@}"
} | ssh -- "$target" "bash -s -- $mode" ||
  { echo "failed; /etc/nixos/configuration.nix.pre-meccanicos on $target is the original" >&2; exit 1; }
