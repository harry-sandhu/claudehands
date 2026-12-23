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
#   - sudo will prompt for your password once, to add you to the `input` group.
#   - after that, you must log out and back in before ydotool actually works
#     (group membership only takes effect for new login sessions).
set -euo pipefail

REPO_URL="https://github.com/harry-sandhu/claudehands.git"
INSTALL_DIR="${CLAUDEHANDS_DIR:-$HOME/.local/share/claudehands}"

log() { printf '\033[1;32m==>\033[0m %s\n' "$1"; }
warn() { printf '\033[1;33m==>\033[0m %s\n' "$1"; }
die() { printf '\033[1;31merror:\033[0m %s\n' "$1" >&2; exit 1; }

need() {
    command -v "$1" >/dev/null 2>&1
}

# --- 1. Dependency check -----------------------------------------------
missing=()
for bin in grim slurp ydotool hyprctl wl-copy uv; do
    need "$bin" || missing+=("$bin")
done

if [ "${#missing[@]}" -gt 0 ]; then
    log "Missing: ${missing[*]}"
    if need pacman; then
        log "Installing via pacman (sudo needed)..."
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
    else
        die "Install these manually, then re-run: ${missing[*]} (this script only auto-installs on Arch/pacman)"
    fi
else
    log "All required tools already present."
fi

# --- 2. Clone or update the repo ---------------------------------------
if [ -d "$INSTALL_DIR/.git" ]; then
    log "Updating existing checkout at $INSTALL_DIR"
    git -C "$INSTALL_DIR" pull --ff-only
else
    log "Cloning to $INSTALL_DIR"
    git clone "$REPO_URL" "$INSTALL_DIR"
fi

# --- 3. Python deps ------------------------------------------------------
log "Installing Python dependencies (uv sync)"
(cd "$INSTALL_DIR" && uv sync)

# --- 4. ydotoold permissions and service ---------------------------------
relogin_needed=false

if [[ " $(id -nG "$USER") " != *" input "* ]]; then
    log "Adding $USER to the 'input' group (sudo password required)"
    sudo usermod -aG input "$USER"
    relogin_needed=true
else
    log "$USER already in 'input' group."
fi

if [ "$(systemctl --user is-enabled ydotool.service 2>/dev/null || true)" != "enabled" ]; then
    log "Enabling ydotool user service"
    systemctl --user enable --now ydotool.service
else
    log "ydotool.service already enabled."
fi

# --- 5. Register with Claude Code ----------------------------------------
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
    warn "Log out and back in now (group membership needs a fresh session), then open /mcp in Claude Code and enable claudehands."
else
    warn "Open /mcp in Claude Code and enable claudehands."
fi
