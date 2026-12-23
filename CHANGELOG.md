# Changelog

All notable changes to this project are documented in this file.

## [Unreleased]

### Added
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
