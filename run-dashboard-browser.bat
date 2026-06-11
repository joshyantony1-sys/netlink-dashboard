@echo off
REM ============================================================
REM  Run the browser-powered Netlink dashboard.
REM  This uses router_client_browser.py (drives headless Chrome)
REM  instead of the old requests-based router_client.py.
REM ============================================================
cd /d "C:\Users\Incredible\Downloads\Home Router\files\netlink-dashboard\netlink-dashboard"
echo.
echo Starting Netlink dashboard (browser mode)...
echo Open http://127.0.0.1:5000  on this PC,
echo or http://192.168.1.116:5000  from a phone on the same Wi-Fi.
echo.
python app.py
pause
