@echo off
REM Commit the MANY_SEARCH changes and push to GitHub (RepoHere1/MANY_SEARCH).
REM Run this on Windows (double-click) where the files are whole.
setlocal
cd /d "%~dp0"
echo Staging changes...
git add -A
echo.
git commit -m "Sweeper: split RPC (collect-only) vs search APIs (used); encoding-targeted search-API discovery; 20-at-a-time rotation; robust launcher"
echo.
echo Pushing to origin main...
git push origin main
echo.
if errorlevel 1 (
  echo Push failed - if it asks for credentials, use your GitHub token as the password.
) else (
  echo Done.
)
pause
endlocal
