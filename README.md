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

## One-time system setup

Input injection goes through `ydotoold`, which needs access to
`/dev/uinput`. This requires sudo and a relogin — run it yourself:

```bash
sudo usermod -aG input $USER
systemctl --user enable --now ydotool.service
# log out and back in (group membership doesn't apply to the running session)
```

Verify:

```bash
ydotool mousemove -a 100 100   # cursor should jump; no error printed
```

## Install

```bash
cd claudehands
uv sync
```

## Register with Claude Code

```bash
claude mcp add claudehands -- uv --directory /home/primordic/projects/skills/claudehands run claudehands
```

Then enable it for a session with `/mcp`.

## Known limitations

- Tested only under Hyprland; other wlroots compositors should work for
  `grim`/`slurp` (standard `wlr-screencopy`/`wlr-layer-shell` protocols) and
  `wtype` (standard `virtual-keyboard` protocol). `ydotool` goes through
  `/dev/uinput` directly, so it's compositor-agnostic.
- No scroll-wheel tool (see above).
- `screenshot(region=True)` opens an interactive crosshair on the live
  display — not useful in a fully unattended loop, only when a human is at
  the keyboard to help pick the region.
