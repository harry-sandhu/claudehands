# Status

Plain summary of what's actually proven to work, what's written but
unproven, and what's not built at all. Updated as of `v0.1.0`
(2026-12-24). See `CHANGELOG.md` for the detailed history and
`README.md`'s "Known limitations" for per-feature caveats.

## Works, verified against a real desktop

All of this has been run against a real Hyprland session on real
windows — not just written to spec:

- Screenshots (full screen, one window, interactive region select)
- Mouse: move, click (single/double/triple), drag, scroll (vertical +
  horizontal)
- Keyboard: type text, key combos, hold/release (`key_down`/`key_up`),
  paste via clipboard
- Window management: list, focus, close, move, resize, minimize,
  maximize, restore, tiled/floating toggle, workspace switching
- Clipboard read/write
- `find_elements()`: querying an app's accessibility tree (AT-SPI) and
  clicking an element found that way, by role/name, instead of
  guessing coordinates from a screenshot

Verification means: launching a real app, calling the tool, and
checking the actual on-screen result (a screenshot, a window's real
state via `hyprctl`, a dialog actually closing when its button is
clicked) — not just "the function returned without raising."

## Written, not yet verified

- **The entire Windows backend** (`pyautogui` + `pywin32`). It's
  written against those libraries' documented APIs and has unit tests
  (run in CI against the real packages, not just mocks), but nobody
  has run it against a real Windows desktop. `scripts/windows_smoke_test.py`
  exists specifically to get that first real run — see README for how
  to use it.
- **Compositors other than Hyprland.** `grim`/`slurp` use standard
  Wayland protocols and should work elsewhere; `ydotool` talks to the
  kernel directly and is compositor-agnostic. Neither has actually been
  tried on anything but Hyprland.
- **The Lua-dispatch fallback** for customized Hyprland builds (seen on
  one machine's "caelestia" dotfiles) — reverse-engineered from that one
  case, unconfirmed elsewhere.
- **Scroll unit scaling** without `wlrctl` installed, and Windows
  multi-monitor DPI coordinate handling — both best-effort, not
  independently confirmed.

## Not built yet

- **Accessibility/element-query on Windows.** `find_elements()` is
  Linux-only; a Windows equivalent would need UI Automation, which is
  its own separate effort, not an extension of the Linux one.
- **A Windows installer script.** Linux has one (`install.sh`);
  Windows setup is still manual steps in the README.
- **Nothing beyond this project's own repo has reviewed it** — no
  packaging on a distro's repos, no listing anywhere else. It's a
  standalone MCP server you point Claude Code at from source.

## The honest one-line version

If you're on Linux/Hyprland, this works and has been checked against
real windows. If you're on Windows, you'd be the first person to
actually run it — which is useful information either way, so please
report back.
