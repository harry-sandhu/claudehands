# Changelog

All notable changes to this project are documented in this file.

## [Unreleased]

### Fixed
- Linux: keyboard input (`type_text`, `key`, and the Page-Up/Page-Down
  scroll fallback) now goes through `ydotool` instead of `wtype`. Live
  testing found `wtype` delivers the wrong character to XWayland clients
  (confirmed against a Wine game and plain `xterm`: real focus confirmed
  via `hyprctl`, `wtype` exited 0, but the wrong/empty byte arrived) while
  working on native Wayland clients. `ydotool` was verified correct
  against both. `install.sh` and the README's dependency list no longer
  mention `wtype`; `wl-clipboard` (needed by `paste_text`) was added to
  both instead.

### Added
- Fuller desktop control on Linux/Hyprland: `switch_workspace`,
  `set_window_workspace`, `toggle_floating`, `move_window`,
  `resize_window`, `close_window`, and clipboard-based `paste_text`.
  All verified live against real windows, including the Lua-dispatch
  fallback this machine's Hyprland build needs for every one of the
  new window-management calls.
- `close_window`, `move_window`, `resize_window`, and `paste_text` on
  Windows too (untested on real Windows, like the rest of that backend).
- `CHANGELOG.md`.
- `CODEOWNERS`.
- `CONTRIBUTING.md`.
- MIT license.
- ShellCheck CI for `install.sh`, with a lint status badge in the README.
- Scroll support on Linux, via `wlrctl` where available, falling back to
  Page-Up/Page-Down keypresses otherwise. Verified against a real app.
- Windows backend (`pyautogui` + `pywin32`). Untested on real Windows.
- One-command installer script (`install.sh`) for Linux.
- Initial release: Wayland/Hyprland desktop-control MCP server, using
  `grim`/`slurp`, `ydotool`, `wtype`, and `hyprctl` to give Claude Code
  screenshot, window, mouse, and keyboard control on Linux/Wayland.
