# claudehands

A Wayland-native MCP server that gives Claude Code desktop control under
Hyprland (or any wlroots compositor). Anthropic's own "computer use" feature
is macOS-only and closed-source; this fills the same role on Linux/Wayland
using native tools instead of X11-only ones like `xdotool`/`scrot`.

## Tools it exposes

- `screenshot(region=False)` — capture the screen via `grim` (optionally a
  region picked interactively with `slurp`)
- `list_windows()` / `active_window()` / `focus_window(address)` — window
  introspection and focus via `hyprctl`
- `move_mouse(x, y)` / `click(button, double)` / `click_at(x, y, button, double)`
  — mouse control via `ydotool`
- `type_text(text)` / `key(combo)` — keyboard input via `wtype`

Not supported: mouse wheel scrolling. `ydotool` has no wheel/scroll command
in this version; there's no honest way to fake it, so it's left out rather
than shipped broken.

## Install (one command)

```bash
curl -fsSL https://raw.githubusercontent.com/harry-sandhu/claudehands/master/install.sh | bash
```

This clones the repo, installs missing dependencies (Arch/pacman only —
on other distros, install `grim slurp ydotool wtype hyprland uv` yourself
first), runs `uv sync`, sets up `ydotoold`, and registers the MCP server
with Claude Code at user scope.

Two things it genuinely cannot do for you, because Linux doesn't allow it:

1. It will ask for your **sudo password** once, to add you to the `input`
   group (needed so `ydotoold` can use `/dev/uinput`).
2. You must **log out and back in** afterward — group membership only
   applies to new login sessions, not the one that just ran the script.

After relogging in, verify input injection works:

```bash
ydotool mousemove -a 100 100   # cursor should jump; no error printed
```

Then open `/mcp` in Claude Code and confirm `claudehands` shows Connected.

### Manual install

If you'd rather see every step (or aren't on Arch), do it by hand:

```bash
git clone https://github.com/harry-sandhu/claudehands.git
cd claudehands
uv sync
sudo usermod -aG input $USER
systemctl --user enable --now ydotool.service
# log out and back in
claude mcp add claudehands --scope user -- uv --directory "$(pwd)" run claudehands
```

## Known limitations

- Tested only under Hyprland; other wlroots compositors should work for
  `grim`/`slurp` (standard `wlr-screencopy`/`wlr-layer-shell` protocols) and
  `wtype` (standard `virtual-keyboard` protocol). `ydotool` goes through
  `/dev/uinput` directly, so it's compositor-agnostic.
- No scroll-wheel tool (see above).
- `screenshot(region=True)` opens an interactive crosshair on the live
  display — not useful in a fully unattended loop, only when a human is at
  the keyboard to help pick the region.
