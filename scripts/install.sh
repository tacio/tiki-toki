#!/usr/bin/env bash
# Install Tiki-Toki for this user. Without arguments, only shows what it would do.
#   scripts/install.sh            preview
#   scripts/install.sh --apply    install (or upgrade) and start the service
#   scripts/install.sh --uninstall
# HOTKEY='<Primary><Alt>t' scripts/install.sh --apply   chooses another hotkey for the palette.
# HOTKEY2 is a second key for the same palette, for keyboards without a right Win
# key (most laptops); HOTKEY2= skips it. They are the only hotkeys: everything else
# is in the palette. An upgrade moves the palette off Ctrl+Alt+Space (the earlier
# default) and removes the older `tt interrupt` and `tt panel` hotkeys.
set -euo pipefail

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
MODE=preview
case "${1:-}" in
    "") ;;
    --apply) MODE=apply ;;
    --uninstall) MODE=uninstall ;;
    *) echo "usage: $0 [--apply | --uninstall]" >&2; exit 2 ;;
esac

CONFIG_HOME=${XDG_CONFIG_HOME:-$HOME/.config}
DATA_HOME=${XDG_DATA_HOME:-$HOME/.local/share}
BIN_HOME=$HOME/.local/bin
SYSTEMD_HOME=$CONFIG_HOME/systemd/user
AUTOSTART=$CONFIG_HOME/autostart/tiki-toki.desktop
UNIT=$SYSTEMD_HOME/tiki-toki.service
VENV=$DATA_HOME/tiki-toki/venv
CONFIG=$CONFIG_HOME/tiki-toki/config
# The right Win key on its own: on Linux Mint, mintmenu grabs the left one (Super_L),
# so Super+key combos never arrive, but it leaves Super_R alone.
HOTKEY=${HOTKEY:-Super_R}
# The same palette from a laptop keyboard, which has no right Win key.
HOTKEY2=${HOTKEY2-<Primary><Alt>z}
# The default of earlier versions; an upgrade rebinds a palette slot still on it.
OLD_HOTKEY="<Primary><Alt>space"
# Hotkeys of earlier versions, now actions in the palette (I, and More → P).
RETIRED="interrupt panel"
KEYS=/org/mate/desktop/keybindings
STAMP=$(date +%Y%m%d-%H%M%S)

have_dconf() { command -v dconf >/dev/null 2>&1; }

# The custom keybinding slots that run `tt COMMAND`, one "SLOT 'BINDING'" per line.
our_bindings() {
    have_dconf || return 0
    local slot action="$BIN_HOME/tt $1"
    for slot in $(dconf list "$KEYS/" 2>/dev/null); do
        if [[ "$(dconf read "$KEYS/${slot}action" 2>/dev/null)" == "'$action'" ]]; then
            echo "${slot%/} $(dconf read "$KEYS/${slot}binding" 2>/dev/null)"
        fi
    done
}

# The first custom keybinding slot that runs `tt COMMAND`, if any.
our_slot() {
    local slot binding
    while read -r slot binding; do
        echo "$slot"
        return 0
    done < <(our_bindings "$1")
}

free_slot() {
    local n=0
    while dconf list "$KEYS/" 2>/dev/null | grep -qx "custom$n/"; do n=$((n + 1)); done
    echo "custom$n"
}

hotkey_taken() {
    dconf dump /org/mate/ 2>/dev/null | grep -qF "'$1'" && return 0
    # Super+Space is often the keyboard-layout switch (grp:win_space_toggle).
    [[ "$1" == "<Mod4>space" ]] && setxkbmap -query 2>/dev/null | grep -q win_space_toggle
}

# hotkey_state COMMAND KEY [main]: what binding KEY to `tt COMMAND` takes, as one of
#   set SLOT BINDING   a slot already runs it on KEY; for the main hotkey, also on any
#                      key you chose before, other than HOTKEY2
#   move SLOT          the main hotkey is still on OLD_HOTKEY, and moves to KEY
#   taken              KEY is bound to something else
#   new                KEY goes in a free slot
hotkey_state() {
    local slot binding
    while read -r slot binding; do
        if [[ "$binding" == "'$2'" ]]; then
            echo "set $slot $binding"
            return 0
        fi
    done < <(our_bindings "$1")
    if [[ "${3:-}" == main ]]; then
        while read -r slot binding; do
            [[ -n "$HOTKEY2" && "$binding" == "'$HOTKEY2'" ]] && continue
            if [[ "$binding" == "'$OLD_HOTKEY'" ]] && ! hotkey_taken "$2"; then
                echo "move $slot"
            else
                echo "set $slot $binding"
            fi
            return 0
        done < <(our_bindings "$1")
    fi
    if hotkey_taken "$2"; then echo taken; else echo new; fi
}

# preview_hotkey COMMAND KEY [main]
preview_hotkey() {
    [[ -n "$2" ]] || return 0
    if ! have_dconf; then
        echo "  Hotkey:    dconf not found; bind '$BIN_HOME/tt $1' to a key yourself"
        return 0
    fi
    local state slot binding
    read -r state slot binding < <(hotkey_state "$1" "$2" "${3:-}")
    case "$state" in
        set) echo "  Hotkey:    $KEYS/$slot already runs tt $1 ($binding)" ;;
        move) echo "  Hotkey:    $KEYS/$slot runs tt $1 on $OLD_HOTKEY; moved to $2" ;;
        taken) echo "  Hotkey:    $2 is already in use; not bound" ;;
        new) echo "  Hotkey:    $2 → tt $1, in a free slot of $KEYS" ;;
    esac
}

# bind_hotkey COMMAND KEY NAME VARIABLE [main]
bind_hotkey() {
    [[ -n "$2" ]] || return 0
    local state slot binding
    read -r state slot binding < <(hotkey_state "$1" "$2" "${5:-}")
    case "$state" in
        set)
            echo "Hotkey already set: $binding runs tt $1" ;;
        move)
            dconf write "$KEYS/$slot/binding" "'$2'"
            echo "Hotkey: moved tt $1 from $OLD_HOTKEY to $2 ($KEYS/$slot)" ;;
        taken)
            echo "Hotkey $2 is already in use; set $4=… and re-run, or bind '$BIN_HOME/tt $1' yourself" ;;
        new)
            slot=$(free_slot)
            dconf write "$KEYS/$slot/name" "'$3'"
            dconf write "$KEYS/$slot/action" "'$BIN_HOME/tt $1'"
            dconf write "$KEYS/$slot/binding" "'$2'"
            echo "Hotkey: $2 runs tt $1 ($KEYS/$slot)" ;;
    esac
}

# Removes every slot that runs `tt COMMAND`.
unbind_hotkey() {
    local slot binding
    while read -r slot binding; do
        dconf reset -f "$KEYS/$slot/"
        echo "Removed the tt $1 hotkey $binding ($KEYS/$slot)${2:-}"
    done < <(our_bindings "$1")
}

preview() {
    echo "Tiki-Toki installation preview"
    echo "  Program:   $VENV (sees the system PyGObject), linked as $BIN_HOME/tt"
    echo "  Service:   $UNIT"
    echo "  Autostart: $AUTOSTART (starts the service at login with your display)"
    echo "  Config:    $CONFIG (kept if present; defaults go to config.example)"
    echo "  Data:      $DATA_HOME/tiki-toki (created on first run, never replaced)"
    preview_hotkey prompt "$HOTKEY" main
    preview_hotkey prompt "$HOTKEY2"
    local command slot
    for command in $RETIRED; do
        slot=$(our_slot "$command")
        if [[ -n "$slot" ]]; then
            echo "  Retired:   $KEYS/$slot runs tt $command; removed (it is in the palette now)"
        fi
    done
    echo
    echo "Dry run only. Re-run with --apply to install, or --uninstall to remove."
}

backup_if_changed() {
    local source=$1 destination=$2
    if [[ -e "$destination" ]] && ! cmp -s "$source" "$destination"; then
        mv -- "$destination" "$destination.tt-backup-$STAMP"
        echo "  kept your previous $destination as .tt-backup-$STAMP"
    fi
}

apply() {
    command -v uv >/dev/null || { echo "uv is required (https://docs.astral.sh/uv/)" >&2; exit 1; }
    /usr/bin/python3 -c 'import gi; gi.require_version("Gtk", "3.0")' 2>/dev/null || {
        echo "python3-gi with GTK 3 is required: sudo apt install python3-gi gir1.2-gtk-3.0" >&2
        exit 1
    }
    mkdir -p -- "$BIN_HOME" "$SYSTEMD_HOME" "$(dirname -- "$AUTOSTART")" "$(dirname -- "$CONFIG")"
    mkdir -p -m 700 -- "$DATA_HOME/tiki-toki"

    echo "Installing the program…"
    uv venv --quiet --allow-existing --system-site-packages --python /usr/bin/python3 "$VENV"
    uv pip install --quiet --python "$VENV/bin/python" --reinstall "$ROOT"
    if [[ -e "$BIN_HOME/tt" && ! -L "$BIN_HOME/tt" ]]; then
        mv -- "$BIN_HOME/tt" "$BIN_HOME/tt.tt-backup-$STAMP"
    fi
    ln -sfn -- "$VENV/bin/tt" "$BIN_HOME/tt"

    backup_if_changed "$ROOT/packaging/tiki-toki.service" "$UNIT"
    install -m 644 -- "$ROOT/packaging/tiki-toki.service" "$UNIT"
    backup_if_changed "$ROOT/packaging/tiki-toki-autostart.desktop" "$AUTOSTART"
    install -m 644 -- "$ROOT/packaging/tiki-toki-autostart.desktop" "$AUTOSTART"

    if [[ -e "$CONFIG" ]]; then
        "$VENV/bin/tt" config | tail -n +2 > "$CONFIG.example"
    else
        "$VENV/bin/tt" config | tail -n +2 > "$CONFIG"
    fi

    if have_dconf; then
        bind_hotkey prompt "$HOTKEY" "Tiki-Toki" HOTKEY main
        bind_hotkey prompt "$HOTKEY2" "Tiki-Toki (laptop)" HOTKEY2
        local command
        for command in $RETIRED; do
            unbind_hotkey "$command" " (it is in the palette now)"
        done
    fi

    systemctl --user daemon-reload
    if [[ -n "${DISPLAY:-}" ]]; then
        systemctl --user import-environment DISPLAY XAUTHORITY
        systemctl --user restart tiki-toki.service
        echo "Started: systemctl --user status tiki-toki"
    else
        echo "It starts at your next graphical login."
    fi
    echo "Installed. \`tt doctor\` checks the pieces; your record lives in $DATA_HOME/tiki-toki."
}

uninstall() {
    systemctl --user stop tiki-toki.service 2>/dev/null || true
    rm -f -- "$UNIT" "$AUTOSTART"
    systemctl --user daemon-reload 2>/dev/null || true
    if [[ -L "$BIN_HOME/tt" && "$(readlink -- "$BIN_HOME/tt")" == "$VENV/bin/tt" ]]; then
        rm -f -- "$BIN_HOME/tt"
    fi
    rm -rf -- "$VENV"
    unbind_hotkey prompt
    local command
    for command in $RETIRED; do
        unbind_hotkey "$command"
    done
    echo "Uninstalled. Your record ($DATA_HOME/tiki-toki) and config ($CONFIG) were kept."
}

case "$MODE" in
    preview) preview ;;
    apply) apply ;;
    uninstall) uninstall ;;
esac
