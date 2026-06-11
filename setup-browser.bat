@echo off
REM ============================================================
REM  ONE-TIME SETUP for the browser-powered dashboard
REM  Installs Playwright and its Chromium browser.
REM  You only need to run this ONCE.
REM ============================================================
cd /d "%~dp0"
echo.
echo Installing Playwright (this downloads a small browser engine)...
echo.
pip install playwright
echo.
echo Downloading the Chromium browser Playwright will drive...
echo.
python -m playwright install chromium
echo.
echo ============================================================
echo  Setup complete. You can now run:  run-dashboard-browser.bat
echo ============================================================
echo.
pause
