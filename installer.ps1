param(
    [string]$Root = "C:\Users\Taylor\Searches\MANY_SEARCH",
    [switch]$Launch
)

$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Path $Root -Force | Out-Null
Set-Location $Root

if (-not (Test-Path ".venv")) {
    py -3 -m venv .venv
}

& ".\.venv\Scripts\python.exe" -m pip install --upgrade pip
& ".\.venv\Scripts\python.exe" -m pip install requests

if ($Launch) {
    & ".\.venv\Scripts\python.exe" ".\sweeper_gui.py"
}
