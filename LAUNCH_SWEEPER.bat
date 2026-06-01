@echo off
REM ============================================================
REM  MANY_SEARCH Sweeper - double-click launcher
REM  Double-click THIS file. (Do not double-click the .ps1 -
REM  Windows opens .ps1 files in Notepad instead of running them.)
REM ============================================================
setlocal enabledelayedexpansion
cd /d "%~dp0"
title MANY_SEARCH Sweeper

REM --- Pick a Python: prefer the project venv, then py launcher, then PATH ---
set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY (
  where py >nul 2>&1 && set "PY=py -3"
)
if not defined PY (
  where python >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo.
  echo  [X] Could not find Python. Install Python 3 from https://python.org
  echo      ^(check "Add Python to PATH"^), then double-click this file again.
  echo.
  pause
  exit /b 1
)

REM --- Make sure 'requests' is available (quietly install if missing) ---
%PY% -c "import requests" 1>nul 2>nul
if errorlevel 1 (
  echo  Installing required package 'requests' ...
  %PY% -m pip install requests --quiet
)

echo.
echo  Launching MANY_SEARCH Sweeper with: %PY%
echo  ^(This console stays open only if there is an error.^)
echo.
%PY% "sweeper_gui.py"

if errorlevel 1 (
  echo.
  echo  ============================================================
  echo  The sweeper exited with an ERROR. The message is shown above.
  echo  Copy it and send it over so it can be fixed.
  echo  ============================================================
  echo.
  pause
)
endlocal
