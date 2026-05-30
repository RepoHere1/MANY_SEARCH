$root = "C:\Users\Taylor\Searches\MANY_SEARCH"
New-Item -ItemType Directory -Path $root -Force | Out-Null
Set-Location $root

if (-not (Test-Path ".venv")) {
    py -3 -m venv .venv
}

& ".\.venv\Scripts\python.exe" -m pip install --upgrade pip
& ".\.venv\Scripts\python.exe" -m pip install requests

Write-Host "Installed into $root"
