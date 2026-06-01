$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

# Prefer the project venv; fall back to the py launcher, then python on PATH.
$py = $null
if (Test-Path ".\.venv\Scripts\python.exe") { $py = ".\.venv\Scripts\python.exe" }
elseif (Get-Command py -ErrorAction SilentlyContinue)      { $py = "py" }
elseif (Get-Command python -ErrorAction SilentlyContinue)  { $py = "python" }

if (-not $py) {
    Write-Host "Python not found. Install Python 3 from https://python.org" -ForegroundColor Red
    Read-Host "Press Enter to close"
    exit 1
}

# Ensure 'requests' is available.
& $py -c "import requests" 2>$null
if ($LASTEXITCODE -ne 0) { & $py -m pip install requests --quiet }

& $py ".\sweeper_gui.py"
if ($LASTEXITCODE -ne 0) { Read-Host "Sweeper exited with an error (see above). Press Enter to close" }
