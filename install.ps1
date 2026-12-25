# One-shot installer for nimblehands, for Windows.
#
#   irm https://raw.githubusercontent.com/harry-sandhu/nimblehands/master/install.ps1 | iex
#
# or, from a local clone:
#
#   .\install.ps1
#
# Unlike the Linux installer, there's no sudo/admin step and no relogin:
# pyautogui/pywin32 don't need the special permissions ydotoold does on
# Linux. This has not been run on a real Windows machine (see the
# untested-software warning in README.md); if something here is wrong,
# please open an issue with the exact error.

$ErrorActionPreference = "Stop"

function Log($msg) { Write-Host "==> $msg" -ForegroundColor Green }
function Warn($msg) { Write-Host "==> $msg" -ForegroundColor Yellow }
function Die($msg) { Write-Host "error: $msg" -ForegroundColor Red; exit 1 }

function Have($cmd) {
    return [bool](Get-Command $cmd -ErrorAction SilentlyContinue)
}

$RepoUrl = "https://github.com/harry-sandhu/nimblehands.git"
$InstallDir = if ($env:NIMBLEHANDS_DIR) { $env:NIMBLEHANDS_DIR } else { Join-Path $env:USERPROFILE ".local\share\nimblehands" }

# --- 0. Prerequisites this script cannot install for you ---------------
if (-not (Have "git")) {
    Die "git is required but not found on PATH. Install it (https://git-scm.com/download/win or 'winget install --id Git.Git -e'), then re-run this script."
}

# --- 1. uv --------------------------------------------------------------
if (-not (Have "uv")) {
    Log "uv not found; installing via the official installer"
    try {
        Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    } catch {
        Die "uv install failed ($_); install it manually from https://docs.astral.sh/uv/getting-started/installation/ and re-run this script."
    }
    # The installer updates PATH for new shells, not this one; point at it directly.
    $uvBin = Join-Path $env:USERPROFILE ".local\bin"
    if (Test-Path $uvBin) { $env:Path = "$uvBin;$env:Path" }
    if (-not (Have "uv")) {
        Die "uv was installed but isn't on PATH in this shell; open a new terminal and re-run this script."
    }
} else {
    Log "uv already present."
}

# --- 2. Clone or update the repo ----------------------------------------
if (Test-Path (Join-Path $InstallDir ".git")) {
    Log "Updating existing checkout at $InstallDir"
    git -C $InstallDir pull --ff-only
    if ($LASTEXITCODE -ne 0) { Die "git pull failed in $InstallDir" }
} elseif (Test-Path $InstallDir) {
    Die "$InstallDir already exists and isn't a git checkout of nimblehands -- move it aside, or set `$env:NIMBLEHANDS_DIR to install somewhere else."
} else {
    Log "Cloning to $InstallDir"
    git clone $RepoUrl $InstallDir
    if ($LASTEXITCODE -ne 0) { Die "git clone failed" }
}

# --- 3. Python deps -------------------------------------------------------
Log "Installing Python dependencies (uv sync)"
Push-Location $InstallDir
try {
    uv sync
    if ($LASTEXITCODE -ne 0) { Die "uv sync failed" }
} finally {
    Pop-Location
}

# --- 4. Self-test ---------------------------------------------------------
Log "Running a self-test (window list + package import)"
Push-Location $InstallDir
try {
    uv run python -c @"
from nimblehands.backends import windows
import json

windows_list = json.loads(windows.list_windows())
assert isinstance(windows_list, list), 'list_windows() did not return a JSON list'
print(f'OK: {len(windows_list)} window(s) listed')
"@
    if ($LASTEXITCODE -eq 0) {
        Log "Self-test passed: pywin32/pyautogui and the Python package work."
    } else {
        Warn "Self-test failed -- pywin32/pyautogui or the Python package aren't working yet."
    }
} finally {
    Pop-Location
}

Warn "For a much more thorough check, run: uv run python scripts/windows_smoke_test.py"
Warn "(from $InstallDir) -- it drives a disposable Notepad window through every"
Warn "function in the Windows backend and prints a PASS/FAIL report. Please file"
Warn "the result as an issue using the 'Platform confirmation' template:"
Warn "https://github.com/harry-sandhu/nimblehands/issues/new/choose"

# --- 5. Register with Claude Code -----------------------------------------
if (Have "claude") {
    Log "Registering nimblehands with Claude Code (user scope)"
    claude mcp remove nimblehands --scope user 2>$null | Out-Null
    # The name up to 0.5.0; keeping both would give Claude two copies.
    claude mcp remove claudehands --scope user 2>$null | Out-Null
    claude mcp add nimblehands --scope user -- uv --directory $InstallDir run nimblehands
} else {
    Warn "claude CLI not found on PATH; skipping MCP registration."
    Warn "Once it's installed, run:"
    Warn "  claude mcp add nimblehands --scope user -- uv --directory $InstallDir run nimblehands"
}

Write-Host ""
Log "Done."
Warn "Open /mcp in Claude Code and enable nimblehands."
