# Status

Plain summary of what's actually proven to work, what's written but
unproven, and what's not built at all. Updated as of `v0.1.0`
(2026-12-24). See `CHANGELOG.md` for the detailed history and
`README.md`'s "Known limitations" for per-feature caveats.

## Works, verified against a real desktop

All of this has been run against a real Hyprland session on real
windows, not just written to spec:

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

Verification means launching a real app, calling the tool, and
checking the actual on-screen result (a screenshot, a window's real
state via `hyprctl`, a dialog actually closing when its button is
clicked), not just "the function returned without raising."

## Written, not yet verified

- **The entire Windows backend** (`pyautogui` + `pywin32` + `uiautomation`
  for `find_elements()`), and its installer (`install.ps1`). All written
  against documented APIs and have CI coverage (the backend's unit tests
  run against the real packages, not just mocks; the installer's script
  is only syntax-checked by CI, never actually run), but nobody has run
  any of it against a real Windows desktop. `scripts/windows_smoke_test.py`
  exercises `find_elements()` too now; see README for how to use it.
- **Compositors other than Hyprland.** `grim`/`slurp` use standard
  Wayland protocols and should work elsewhere; `ydotool` talks to the
  kernel directly and is compositor-agnostic. Neither has actually been
  tried on anything but Hyprland.
- **The Lua-dispatch fallback** for customized Hyprland builds (seen on
  one machine's "caelestia" dotfiles). Reverse-engineered from that one
  case, unconfirmed elsewhere.
- **Scroll unit scaling** without `wlrctl` installed, and Windows
  multi-monitor DPI coordinate handling. Both best-effort, not
  independently confirmed.
- **The udev uaccess rule** `install.sh` now installs to try to skip the
  `ydotoold` relogin step. The logic that detects which case you're in
  (grant worked vs. still needs a relogin) has been exercised on a
  machine where `/dev/uinput` was already accessible from prior setup,
  not on a genuinely fresh machine where the rule has to grant access for
  the first time. The underlying mechanism (`systemd-logind` + udev's
  `uaccess` tag) is a documented, real pattern (used by `xremap`,
  `BRLTTY`), not invented here, but this project's own install script
  applying it hasn't been confirmed end-to-end on a clean system yet.

## Packaged, not yet published

- **PyPI packaging** (classifiers, project URLs, a `publish.yml` workflow
  using PyPI trusted publishing). The wheel/sdist build and install both
  verified locally. Not live yet: PyPI trusted publishing needs a
  one-time step only the project owner can do (claiming the `claudehands`
  name on pypi.org and adding this repo/workflow as a trusted publisher).
  Until that happens, `pip install claudehands` / `uvx claudehands` don't
  work -- install from source as described above.

## Not built yet

- **Nothing beyond this project's own repo has reviewed it.** No
  packaging on a distro's repos, no listing anywhere else. It's a
  standalone MCP server you point Claude Code at from source.

## The honest one-line version

If you're on Linux/Hyprland, this works and has been checked against
real windows. If you're on Windows, you'd be the first person to
actually run it, which is useful information either way, so please
report back.
