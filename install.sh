#!/usr/bin/env bash
# One-shot installer for nimblehands.
#
#   curl -fsSL https://raw.githubusercontent.com/harry-sandhu/nimblehands/master/install.sh | bash
#
# or, from a local clone:
#
#   ./install.sh
#
# What it can't always automate (Linux's own rules, not this script's choice):
#   - sudo may prompt for your password, to install missing packages,
#     add you to the `input` group, and/or install a udev rule -- at most
#     once in practice, since this script asks upfront and sudo caches
#     that for the rest of the run, but it depends on your system's sudo
#     timeout.
#   - ydotool needs /dev/uinput access. This script installs a udev rule
#     (TAG+="uaccess") that usually grants the current session access
#     immediately, without logging out -- but that depends on your
#     systemd version and whether the uinput kernel module was already
#     loaded, so it isn't guaranteed. If it doesn't take, this script
#     tells you so at the end, and a relogin (which always works, since
#     group membership applies to new login sessions unconditionally)
#     is the fallback.
set -euo pipefail

REPO_URL="https://github.com/harry-sandhu/nimblehands.git"
INSTALL_DIR="${NIMBLEHANDS_DIR:-$HOME/.local/share/nimblehands}"

log() { printf '\033[1;32m==>\033[0m %s\n' "$1"; }
warn() { printf '\033[1;33m==>\033[0m %s\n' "$1"; }
die() { printf '\033[1;31merror:\033[0m %s\n' "$1" >&2; exit 1; }

need() {
    command -v "$1" >/dev/null 2>&1
}

uinput_accessible() {
    [ -e /dev/uinput ] && [ -r /dev/uinput ] && [ -w /dev/uinput ]
}

# --- 0. Prerequisites this script cannot install for you -------------------
need git || die "git is required but not found on PATH -- install it first, then re-run this script."

# --- 1. Dependency check -----------------------------------------------
# What's needed depends on the compositor, picked the same way
# backends/linux.py picks its backend. Hyprland is the fallback.
desktop=hyprland
if [ -z "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]; then
    if [ -n "${SWAYSOCK:-}" ]; then
        desktop=sway
    elif [[ "${XDG_CURRENT_DESKTOP:-}" == *[Kk][Dd][Ee]* ]]; then
        desktop=kde
    elif [[ "${XDG_CURRENT_DESKTOP:-}" == *GNOME* ]]; then
        die "GNOME is not supported: this works on Hyprland, Sway and KDE."
    fi
fi
case "$desktop" in
    hyprland) required=(grim slurp ydotool hyprctl wl-copy uv) ;;
    sway) required=(grim slurp ydotool wl-copy uv) ;;
    kde) required=(spectacle slurp ydotool wl-copy uv) ;; # grim can't capture KWin
esac
log "Setting up for: $desktop"

missing=()
for bin in "${required[@]}"; do
    need "$bin" || missing+=("$bin")
done

needs_group_change=false
if [[ " $(id -nG "$USER") " != *" input "* ]]; then
    needs_group_change=true
fi

needs_udev_fix=false
if ! uinput_accessible; then
    needs_udev_fix=true
fi

# Ask for sudo once, upfront, if anything below will need it -- sudo caches
# the credential for the rest of this run (subject to your system's sudo
# timeout, typically several minutes), so in practice this means one
# password prompt even though several separate steps may use sudo.
if { [ "${#missing[@]}" -gt 0 ] && { need pacman || need apt-get || need dnf; }; } || $needs_group_change || $needs_udev_fix; then
    log "sudo password needed below (package install, uinput access, and/or group membership)"
    sudo -v || die "sudo authentication failed"
fi

if [ "${#missing[@]}" -gt 0 ]; then
    log "Missing: ${missing[*]}"
    if need pacman; then
        log "Installing via pacman"
        pkgs=()
        for m in "${missing[@]}"; do
            case "$m" in
                uv) pkgs+=("uv") ;;
                wl-copy) pkgs+=("wl-clipboard") ;;
                hyprctl) pkgs+=("hyprland") ;;
                *) pkgs+=("$m") ;;
            esac
        done
        sudo pacman -S --needed --noconfirm "${pkgs[@]}" || die "pacman install failed; install manually: ${missing[*]}"
    elif need apt-get; then
        log "Installing via apt"
        pkgs=()
        hypr_missing=false
        for m in "${missing[@]}"; do
            case "$m" in
                uv) ;; # installed below: many releases don't package it
                wl-copy) pkgs+=("wl-clipboard") ;;
                hyprctl) hypr_missing=true ;;
                spectacle) pkgs+=("kde-spectacle") ;;
                *) pkgs+=("$m") ;;
            esac
        done
        if [ "${#pkgs[@]}" -gt 0 ]; then
            sudo apt-get update || die "apt-get update failed"
            sudo apt-get install -y "${pkgs[@]}" \
                || die "apt install failed; install manually: ${pkgs[*]}"
        fi
        if $hypr_missing; then
            die "hyprctl not found, meaning Hyprland itself isn't installed -- Debian/Ubuntu don't reliably package it, so install it yourself (https://wiki.hyprland.org/Getting-Started/Installation/) and re-run this script."
        fi
    elif need dnf; then
        log "Installing via dnf"
        pkgs=()
        hypr_missing=false
        for m in "${missing[@]}"; do
            case "$m" in
                uv) ;; # installed below: older releases don't package it
                wl-copy) pkgs+=("wl-clipboard") ;;
                hyprctl) hypr_missing=true ;;
                *) pkgs+=("$m") ;;
            esac
        done
        if [ "${#pkgs[@]}" -gt 0 ]; then
            sudo dnf install -y "${pkgs[@]}" \
                || die "dnf install failed; install manually: ${pkgs[*]}"
        fi
        if $hypr_missing; then
            die "hyprctl not found, meaning Hyprland itself isn't installed -- install it yourself (https://wiki.hyprland.org/Getting-Started/Installation/ or 'sudo dnf install hyprland' on recent Fedora) and re-run this script."
        fi
    else
        die "Install these manually, then re-run: ${missing[*]} (this script auto-installs on Arch/pacman, Debian/Ubuntu/apt, and Fedora/dnf; your package manager wasn't detected)."
    fi
else
    log "All required tools already present."
fi

# apt and dnf may not have uv at all. Try the package, then uv's own installer
# (the same one install.ps1 uses on Windows).
if ! need uv; then
    if need dnf; then
        sudo dnf install -y uv || true
    fi
    if ! need uv; then
        need curl || die "uv is missing and so is curl -- install uv (https://docs.astral.sh/uv/) and re-run this script."
        log "Installing uv with its official installer"
        curl -LsSf https://astral.sh/uv/install.sh | sh || die "installing uv failed; see https://docs.astral.sh/uv/"
        export PATH="$HOME/.local/bin:$PATH"
        need uv || die "uv was installed but isn't on PATH; open a new terminal and re-run this script."
    fi
fi

# --- 2. /dev/uinput access, without necessarily requiring a relogin --------
# The traditional fix for ydotool needing /dev/uinput (add the user to the
# `input` group, then log out and back in) always works but is needless
# friction in the common case: systemd-logind can grant the *active*
# session an ACL on a device immediately via udev's "uaccess" tag, without
# waiting for a fresh login. This installs that rule in addition to (not
# instead of) the input-group membership below -- uaccess is tied to the
# logind session, while group membership is the durable fallback that also
# covers non-interactive cases (a system service, an SSH-launched process)
# that uaccess doesn't reach. Not guaranteed on every systemd version/
# timing (the uinput kernel module can load lazily, racing the rule), so
# this is checked for real afterward rather than assumed to have worked.
if $needs_udev_fix; then
    udev_rule_file="/etc/udev/rules.d/99-nimblehands-uinput.rules"
    udev_rule_content='KERNEL=="uinput", GROUP="input", MODE="0660", TAG+="uaccess"'
    if [ "$(sudo cat "$udev_rule_file" 2>/dev/null || true)" != "$udev_rule_content" ]; then
        log "Installing a udev rule for /dev/uinput access"
        echo "$udev_rule_content" | sudo tee "$udev_rule_file" >/dev/null
        sudo udevadm control --reload-rules
    fi
    sudo modprobe uinput 2>/dev/null || true
    sudo udevadm trigger --name-match=uinput 2>/dev/null || true
fi

# --- 3. Clone or update the repo ---------------------------------------
if [ -d "$INSTALL_DIR/.git" ]; then
    log "Updating existing checkout at $INSTALL_DIR"
    git -C "$INSTALL_DIR" pull --ff-only
elif [ -e "$INSTALL_DIR" ]; then
    die "$INSTALL_DIR already exists and isn't a git checkout of nimblehands -- move it aside, or set NIMBLEHANDS_DIR to install somewhere else."
else
    log "Cloning to $INSTALL_DIR"
    git clone "$REPO_URL" "$INSTALL_DIR"
fi

# --- 4. Python deps ------------------------------------------------------
log "Installing Python dependencies (uv sync)"
(cd "$INSTALL_DIR" && uv sync)

# --- 5. ydotoold permissions and service ---------------------------------
if $needs_group_change; then
    log "Adding $USER to the 'input' group"
    sudo usermod -aG input "$USER"
else
    log "$USER already in 'input' group."
fi

# The udev uaccess rule from step 2 may have already made /dev/uinput
# usable in this very session -- check for real instead of assuming a
# relogin is needed just because the group changed.
if uinput_accessible; then
    relogin_needed=false
    log "/dev/uinput is accessible in this session -- no relogin needed."
else
    relogin_needed=true
fi

# Some distros (Fedora) ship ydotool only as a root system service. Add the
# user service Arch ships, so the socket belongs to you.
if ! systemctl --user cat ydotool.service >/dev/null 2>&1; then
    ydotoold_path="$(command -v ydotoold)" || die "ydotoold not found; this ydotool package may be too old."
    unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
    log "No ydotool user service found; writing $unit_dir/ydotool.service"
    mkdir -p "$unit_dir"
    printf '[Unit]\nDescription=ydotoold\n\n[Service]\nExecStart=%s\nRestart=always\n\n[Install]\nWantedBy=default.target\n' \
        "$ydotoold_path" >"$unit_dir/ydotool.service"
    systemctl --user daemon-reload
fi

if [ "$(systemctl --user is-enabled ydotool.service 2>/dev/null || true)" != "enabled" ]; then
    log "Enabling ydotool user service"
    systemctl --user enable --now ydotool.service \
        || die "couldn't enable ydotool.service -- if you installed ydotool from somewhere other than this script's packages, make sure its user service unit is installed, or enable it manually."
else
    log "ydotool.service already enabled."
fi

# --- 6. Self-test ---------------------------------------------------------
# Exercises screenshots, window listing, and that the Python package itself
# imports and runs -- this is a real, if partial, end-to-end check, unlike a
# bare `ydotool mousemove` which only proves /dev/uinput access and says
# nothing about any of those. Mouse/keyboard input isn't tested
# here, since whether it works yet depends on the relogin check below.
log "Running a self-test (screenshot + window list; mouse/keyboard input isn't covered here)"
if (cd "$INSTALL_DIR" && uv run python3 -c "
from nimblehands.backends import linux
import json

data = linux.screenshot()
assert len(data) > 100, f'screenshot came back suspiciously small ({len(data)} bytes)'

windows = json.loads(linux.list_windows())
assert isinstance(windows, list), 'list_windows() did not return a JSON list'

print(f'OK: screenshot {len(data)} bytes, {len(windows)} window(s) listed')
"); then
    log "Self-test passed: screenshots, window listing, and the Python package all work."
else
    warn "Self-test failed -- the screenshot or window tools, or the Python package, aren't working yet."
    warn "Check that you're running this from inside a Hyprland, Sway, or KDE session (not SSH or a bare console)."
fi

# --- 7. Register with Claude Code ----------------------------------------
if need claude; then
    log "Registering nimblehands with Claude Code (user scope)"
    claude mcp remove nimblehands --scope user >/dev/null 2>&1 || true
    # The name up to 0.5.0; keeping both would give Claude two copies.
    claude mcp remove claudehands --scope user >/dev/null 2>&1 || true
    claude mcp add nimblehands --scope user -- "$(command -v uv)" --directory "$INSTALL_DIR" run nimblehands
else
    warn "claude CLI not found on PATH; skipping MCP registration."
    warn "Once it's installed, run:"
    warn "  claude mcp add nimblehands --scope user -- uv --directory $INSTALL_DIR run nimblehands"
fi

echo
log "Done."
if $relogin_needed; then
    warn "Log out and back in now (group membership needs a fresh session)."
    warn "After relogging in, verify mouse/keyboard input works:"
    warn "  ydotool mousemove -a 100 100   # cursor should jump; no error printed"
    warn "Then open /mcp in Claude Code and enable nimblehands."
else
    warn "Open /mcp in Claude Code and enable nimblehands."
fi
