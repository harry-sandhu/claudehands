"""Windows backend smoke test for claudehands.

backends/windows.py has never been run on a real Windows machine -- it was
written against pyautogui/pywin32's documented APIs and only checked by
CI's windows-latest runner, which has no real interactive desktop (no real
foreground window, no real clipboard owner), so it can't catch a wrong
on-screen result. This script drives a disposable Notepad window through
every function in that file on an actual desktop and prints a PASS/FAIL
report, which is exactly the "real Windows testing" this project has never
had.

Usage:
    uv run python scripts/windows_smoke_test.py

Run it on an actual Windows machine, logged in with a real desktop session
(not a headless/CI box, not an RDP session that's disconnected -- those
don't have a real foreground window to steal focus from). Needs Python
3.12+ and `uv` -- see README.md's Windows install section.

When it's done: paste its full output, plus the two saved screenshot
files, into a new issue using the "Platform confirmation" template --
https://github.com/harry-sandhu/claudehands/issues/new/choose -- whether
everything passed or something broke. Either result is useful; right now
nobody outside the original dev's Linux machine has ever run this code.
"""

import json
import subprocess
import sys
import time

if sys.platform != "win32":
    sys.exit("This script only runs on Windows (sys.platform == 'win32').")

import win32gui

from claudehands.backends import windows as backend

results: list[tuple[str, bool, str]] = []


def check(name, fn):
    try:
        value = fn()
        results.append((name, True, repr(value)))
        print(f"[PASS] {name}: {value!r}")
        return value
    except Exception as e:  # noqa: BLE001 -- intentionally broad: this is a report, not a test assertion
        results.append((name, False, repr(e)))
        print(f"[FAIL] {name}: {e!r}")
        return None


def find_window(title_substr, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        for w in json.loads(backend.list_windows()):
            if title_substr.lower() in w["title"].lower():
                return w
        time.sleep(0.2)
    return None


print("=== claudehands Windows backend smoke test ===\n")

print("Opening Notepad as a disposable test window...")
subprocess.Popen(["notepad.exe"])
win = find_window("Notepad")
if win is None:
    sys.exit("Notepad window never appeared in list_windows() -- aborting.")
address = win["address"]
print(f"Found Notepad at {address}: {win}\n")

check("list_windows (contains Notepad)", lambda: bool(win))
check("active_window (after launch)", lambda: json.loads(backend.active_window()))
check("focus_window", lambda: backend.focus_window(address))

check("move_window(100, 100)", lambda: backend.move_window(address, 100, 100))
check("resize_window(600, 400)", lambda: backend.resize_window(address, 600, 400))
after = find_window("Notepad")
print(f"Window rect after move/resize: at={after['at']} size={after['size']}\n")

check("get_mouse_position (before move)", lambda: backend.get_mouse_position())
backend.move_mouse(300, 300)
time.sleep(0.1)
pos = check("get_mouse_position (after move_mouse(300, 300))", lambda: backend.get_mouse_position())
if pos and tuple(pos) != (300, 300):
    print(f"  NOTE: landed at {pos}, not exactly (300, 300) -- worth reporting if off by more than a couple pixels.")

print("\nClicking inside Notepad's text area, then typing...")
backend.move_mouse(200, 150)
check("click", lambda: backend.click())
time.sleep(0.2)

test_string = "claudehands windows smoke test 12345"
check("type_text", lambda: backend.type_text(test_string))
time.sleep(0.2)

print("Selecting all + copying to verify the typed text actually landed...")
backend.press_combo(["ctrl"], "a")
backend.press_combo(["ctrl"], "c")
time.sleep(0.2)
copied = check("get_clipboard (after ctrl+a, ctrl+c)", lambda: backend.get_clipboard())
if copied is not None:
    print("  MATCH: type_text round-tripped correctly." if test_string in copied
          else f"  MISMATCH: expected {test_string!r} in clipboard, got {copied!r}")

print("\nTesting paste_text (overwrites the clipboard, pastes into Notepad)...")
check("paste_text", lambda: backend.paste_text(" PASTED-OK"))
time.sleep(0.2)
backend.press_combo(["ctrl"], "a")
backend.press_combo(["ctrl"], "c")
pasted = check("get_clipboard (after paste_text + reselect)", lambda: backend.get_clipboard())
if pasted is not None:
    print("  MATCH: paste_text landed correctly." if "PASTED-OK" in pasted
          else f"  MISMATCH: expected 'PASTED-OK' in clipboard, got {pasted!r}")

print("\nDrag test: dragging left-to-right over the text to select part of it...")
backend.move_mouse(150, 150)
check("drag(150, 150, 350, 150)", lambda: backend.drag(150, 150, 350, 150))

print("\nScroll test (visual-only -- check the window screenshot below)...")
check("scroll(-3)", lambda: backend.scroll(-3))

print("\nTaking a screenshot of just this window...")
img = check("screenshot(window=address)", lambda: backend.screenshot(window=address))
if img:
    with open("claudehands_window_screenshot.png", "wb") as f:
        f.write(img)
    print(f"  Saved claudehands_window_screenshot.png ({len(img)} bytes) -- open it and "
          "confirm it actually shows Notepad with the typed/pasted text, not black/garbled.")

print("\nFull-screen screenshot...")
full = check("screenshot() (full screen)", lambda: backend.screenshot())
if full:
    with open("claudehands_fullscreen_screenshot.png", "wb") as f:
        f.write(full)
    print(f"  Saved claudehands_fullscreen_screenshot.png ({len(full)} bytes).")

print("\nAccessibility test: find_elements() on the Notepad window...")
elements = check("find_elements (no filter)", lambda: json.loads(backend.find_elements(address)))
if elements:
    print(f"  Found {len(elements)} UI Automation element(s). First few: {elements[:3]}")
edit_elements = check(
    "find_elements (role='edit')", lambda: json.loads(backend.find_elements(address, role="edit"))
)
if edit_elements:
    print(f"  Found {len(edit_elements)} element(s) with role containing 'edit' -- Notepad's text area should be one.")

print("\nWindow-state test: minimize -> restore -> maximize -> restore...")
hwnd = backend._hwnd(address)
check("minimize_window", lambda: backend.minimize_window(address))
time.sleep(0.3)
print(f"  IsIconic after minimize: {win32gui.IsIconic(hwnd)} (expect truthy)")
check("restore_window (after minimize)", lambda: backend.restore_window(address))
time.sleep(0.3)
print(f"  IsIconic after restore: {win32gui.IsIconic(hwnd)} (expect 0)")
check("maximize_window", lambda: backend.maximize_window(address))
time.sleep(0.3)
print(f"  IsZoomed after maximize: {win32gui.IsZoomed(hwnd)} (expect truthy)")
check("restore_window (after maximize)", lambda: backend.restore_window(address))
time.sleep(0.3)
print(f"  IsZoomed after restore: {win32gui.IsZoomed(hwnd)} (expect 0)")

print("\n=== Summary ===")
passed = sum(1 for _, ok, _ in results if ok)
print(f"{passed}/{len(results)} checks returned without raising.\n")
print("""\
This only confirms nothing *crashed* -- it doesn't catch a call that
silently did the wrong thing. Please also:
  1. Open claudehands_window_screenshot.png and confirm it actually shows
     the typed/pasted text and looks like Notepad, not garbled or blank.
  2. Confirm visually that Notepad actually minimized/maximized/restored
     at each step, if you were watching the screen.
  3. Paste this whole output, plus the two screenshots, into a new issue
     using the "Platform confirmation" template:
     https://github.com/harry-sandhu/claudehands/issues/new/choose

Notepad is still open with test text in it -- close it yourself (choose
"Don't Save") when you're done; this script doesn't try to close it,
since that would need to handle Notepad's unsaved-changes dialog.
""")
