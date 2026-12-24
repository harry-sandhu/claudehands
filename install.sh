#!/usr/bin/env bash
# One-shot installer for claudehands.
#
#   curl -fsSL https://raw.githubusercontent.com/harry-sandhu/claudehands/master/install.sh | bash
#
# or, from a local clone:
#
#   ./install.sh
#
# What it can't automate (Linux's own rules, not this script's choice):
#   - sudo may prompt for your password, to install missing packages
#     and/or add you to the `input` group -- at most once in practice,
#     since this script asks upfront and sudo caches that for the rest
#     of the run, but it depends on your system's sudo timeout.
#   - after the `input` group change, you must log out and back in before
#     ydotool actually works (group membership only takes effect for new
#     login sessions).
set -euo pipefail

REPO_URL="https://github.com/harry-sandhu/claudehands.git"
INSTALL_DIR="${CLAUDEHANDS_DIR:-$HOME/.local/share/claudehands}"

log() { printf '\033[1;32m==>\033[0m %s\n' "$1"; }
warn() { printf '\033[1;33m==>\033[0m %s\n' "$1"; }
die() { printf '\033[1;31merror:\033[0m %s\n' "$1" >&2; exit 1; }

need() {
    command -v "$1" >/dev/null 2>&1
}

# --- 0. Prerequisites this script cannot install for you -------------------
need git || die "git is required but not found on PATH -- install it first, then re-run this script."

# --- 1. Dependency check -----------------------------------------------
missing=()
for bin in grim slurp ydotool hyprctl wl-copy uv; do
    need "$bin" || missing+=("$bin")
done

needs_group_change=false
if [[ " $(id -nG "$USER") " != *" input "* ]]; then
    needs_group_change=true
fi

# Ask for sudo once, upfront, if anything below will need it -- sudo caches
# the credential for the rest of this run (subject to your system's sudo
# timeout, typically several minutes), so in practice this means one
# password prompt even though two separate steps may use sudo.
if { [ "${#missing[@]}" -gt 0 ] && { need pacman || need apt-get || need dnf; }; } || $needs_group_change; then
    log "sudo password needed below (package install and/or group membership)"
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
                uv) pkgs+=("uv") ;;
                wl-copy) pkgs+=("wl-clipboard") ;;
                hyprctl) hypr_missing=true ;;
                *) pkgs+=("$m") ;;
            esac
        done
        if [ "${#pkgs[@]}" -gt 0 ]; then
            sudo apt-get update || die "apt-get update failed"
            sudo apt-get install -y "${pkgs[@]}" \
                || die "apt install failed; install manually: ${pkgs[*]} (uv may need https://astral.sh/uv/install.sh on older Debian/Ubuntu releases that don't package it yet)."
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
                uv) pkgs+=("uv") ;;
                wl-copy) pkgs+=("wl-clipboard") ;;
                hyprctl) hypr_missing=true ;;
                *) pkgs+=("$m") ;;
            esac
        done
        if [ "${#pkgs[@]}" -gt 0 ]; then
            sudo dnf install -y "${pkgs[@]}" \
                || die "dnf install failed; install manually: ${pkgs[*]} (uv may need https://astral.sh/uv/install.sh on older Fedora releases that don't package it yet)."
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

# --- 2. Clone or update the repo ---------------------------------------
if [ -d "$INSTALL_DIR/.git" ]; then
    log "Updating existing checkout at $INSTALL_DIR"
    git -C "$INSTALL_DIR" pull --ff-only
elif [ -e "$INSTALL_DIR" ]; then
    die "$INSTALL_DIR already exists and isn't a git checkout of claudehands -- move it aside, or set CLAUDEHANDS_DIR to install somewhere else."
else
    log "Cloning to $INSTALL_DIR"
    git clone "$REPO_URL" "$INSTALL_DIR"
fi

# --- 3. Python deps ------------------------------------------------------
log "Installing Python dependencies (uv sync)"
(cd "$INSTALL_DIR" && uv sync)

# --- 4. ydotoold permissions and service ---------------------------------
relogin_needed=false

if $needs_group_change; then
    log "Adding $USER to the 'input' group"
    sudo usermod -aG input "$USER"
    relogin_needed=true
else
    log "$USER already in 'input' group."
fi

if [ "$(systemctl --user is-enabled ydotool.service 2>/dev/null || true)" != "enabled" ]; then
    log "Enabling ydotool user service"
    systemctl --user enable --now ydotool.service \
        || die "couldn't enable ydotool.service -- if you installed ydotool from somewhere other than this script's packages, make sure its user service unit is installed, or enable it manually."
else
    log "ydotool.service already enabled."
fi

# --- 5. Self-test ---------------------------------------------------------
# Exercises the parts that work *before* the relogin below (screenshot via
# grim, window listing via hyprctl, and that the Python package itself
# imports and runs) -- this is a real, if partial, end-to-end check, unlike
# a bare `ydotool mousemove` which only proves /dev/uinput access and says
# nothing about grim/hyprctl/the Python package. Mouse/keyboard input isn't
# tested here since that needs the input-group relogin first.
log "Running a self-test (screenshot + window list -- no input/ydotool yet, that needs the relogin below)"
if (cd "$INSTALL_DIR" && uv run python3 -c "
from claudehands.backends import linux
import json

data = linux.screenshot()
assert len(data) > 100, f'screenshot came back suspiciously small ({len(data)} bytes)'

windows = json.loads(linux.list_windows())
assert isinstance(windows, list), 'list_windows() did not return a JSON list'

print(f'OK: screenshot {len(data)} bytes, {len(windows)} window(s) listed')
"); then
    log "Self-test passed: grim, hyprctl, and the Python package all work."
else
    warn "Self-test failed -- grim/slurp/hyprctl or the Python package aren't working yet."
    warn "Check that you're running this inside a Hyprland session, and that grim/hyprctl are actually on PATH."
fi

# --- 6. Register with Claude Code ----------------------------------------
if need claude; then
    log "Registering claudehands with Claude Code (user scope)"
    claude mcp remove claudehands --scope user >/dev/null 2>&1 || true
    claude mcp add claudehands --scope user -- uv --directory "$INSTALL_DIR" run claudehands
else
    warn "claude CLI not found on PATH; skipping MCP registration."
    warn "Once it's installed, run:"
    warn "  claude mcp add claudehands --scope user -- uv --directory $INSTALL_DIR run claudehands"
fi

echo
log "Done."
if $relogin_needed; then
    warn "Log out and back in now (group membership needs a fresh session)."
    warn "After relogging in, verify mouse/keyboard input works:"
    warn "  ydotool mousemove -a 100 100   # cursor should jump; no error printed"
    warn "Then open /mcp in Claude Code and enable claudehands."
else
    warn "Open /mcp in Claude Code and enable claudehands."
fi
