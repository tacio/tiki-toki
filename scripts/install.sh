#!/usr/bin/env bash
# Install Tiki-Toki for this user. Without arguments, only shows what it would do.
#   scripts/install.sh            preview
#   scripts/install.sh --apply    install (or upgrade) and start the service
#   scripts/install.sh --uninstall
# HOTKEY='<Primary><Alt>t' scripts/install.sh --apply   chooses another hotkey.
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
# Ctrl+Alt+Space: on Linux Mint, mintmenu grabs Super, so Super+key combos never arrive.
HOTKEY=${HOTKEY:-<Primary><Alt>space}
ACTION="$BIN_HOME/tt prompt"
KEYS=/org/mate/desktop/keybindings
STAMP=$(date +%Y%m%d-%H%M%S)

have_dconf() { command -v dconf >/dev/null 2>&1; }

# The custom keybinding slot that already runs `tt prompt`, if any.
our_slot() {
    have_dconf || return 0
    local slot
    for slot in $(dconf list "$KEYS/" 2>/dev/null); do
        if [[ "$(dconf read "$KEYS/${slot}action" 2>/dev/null)" == "'$ACTION'" ]]; then
            echo "${slot%/}"
            return 0
        fi
    done
}

free_slot() {
    local n=0
    while dconf list "$KEYS/" 2>/dev/null | grep -qx "custom$n/"; do n=$((n + 1)); done
    echo "custom$n"
}

hotkey_taken() {
    dconf dump /org/mate/ 2>/dev/null | grep -qF "'$HOTKEY'" && return 0
    # Super+Space is often the keyboard-layout switch (grp:win_space_toggle).
    [[ "$HOTKEY" == "<Mod4>space" ]] && setxkbmap -query 2>/dev/null | grep -q win_space_toggle
}

preview() {
    echo "Tiki-Toki installation preview"
    echo "  Program:   $VENV (sees the system PyGObject), linked as $BIN_HOME/tt"
    echo "  Service:   $UNIT"
    echo "  Autostart: $AUTOSTART (starts the service at login with your display)"
    echo "  Config:    $CONFIG (kept if present; defaults go to config.example)"
    echo "  Data:      $DATA_HOME/tiki-toki (created on first run, never replaced)"
    local slot
    slot=$(our_slot)
    if [[ -n "$slot" ]]; then
        echo "  Hotkey:    $KEYS/$slot already runs tt prompt ($(dconf read "$KEYS/$slot/binding"))"
    elif have_dconf; then
        echo "  Hotkey:    $HOTKEY → tt prompt, in $KEYS/$(free_slot)"
    else
        echo "  Hotkey:    dconf not found; bind '$ACTION' to a key yourself"
    fi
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
        local slot
        slot=$(our_slot)
        if [[ -n "$slot" ]]; then
            echo "Hotkey already set: $(dconf read "$KEYS/$slot/binding") runs tt prompt"
        elif hotkey_taken; then
            echo "Hotkey $HOTKEY is already in use; set HOTKEY=… and re-run, or bind '$ACTION' yourself"
        else
            slot=$(free_slot)
            dconf write "$KEYS/$slot/name" "'Tiki-Toki'"
            dconf write "$KEYS/$slot/action" "'$ACTION'"
            dconf write "$KEYS/$slot/binding" "'$HOTKEY'"
            echo "Hotkey: $HOTKEY runs tt prompt ($KEYS/$slot)"
        fi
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
    local slot
    slot=$(our_slot)
    if [[ -n "$slot" ]]; then
        dconf reset -f "$KEYS/$slot/"
        echo "Removed the hotkey ($KEYS/$slot)"
    fi
    echo "Uninstalled. Your record ($DATA_HOME/tiki-toki) and config ($CONFIG) were kept."
}

case "$MODE" in
    preview) preview ;;
    apply) apply ;;
    uninstall) uninstall ;;
esac
