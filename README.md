# Netlink Monitor — browser-engine version

A self-hosted dashboard for the Netlink XPON GPON ONT (`XPON+2GE+1POTS+2WIFI`).
It logs into the router, reads the live status pages, and shows them on one clean
screen: connection state, public IP, optical RX/TX power, GPON traffic, uptime,
and connected devices.

## Two engines

This router's firmware builds its status pages with JavaScript inside a frameset,
and a plain HTTP fetch often receives only the empty outer shell. There are two
backends in this repo:

- **`router_client.py`** — the original, lightweight `requests`-based reader.
  Fast, but on this firmware it can intermittently miss JS-rendered pages.
- **`router_client_browser.py`** — drives a real headless Chromium (via Playwright)
  that logs in, runs the page JavaScript, loads the frames, and reads the
  fully-rendered tables exactly as a browser sees them. **This is the reliable one
  for this firmware.**

`app.py` imports `router_client_browser`. To switch back to the light engine,
change that one import line to `from router_client import RouterClient, RouterError`.

## Setup (browser engine)

One-time:

```
pip install -r requirements.txt
pip install playwright
python -m playwright install chromium
```

(On Windows you can just run `setup-browser.bat`.)

Then copy `config.example.json` to `config.json`, set your router IP, admin
password, and the status page paths, and run:

```
python app.py
```

or on Windows, `run-dashboard-browser.bat`. Open http://127.0.0.1:5000
(or http://<this-PC-IP>:5000 from a phone on the same Wi-Fi).

## Notes

- This firmware allows only one admin session at a time. Keep the router's own
  web page logged out while the dashboard runs.
- Each refresh takes ~15–20 seconds because a browser renders the pages behind
  the scenes. That's expected.
- `config.json` holds your router password and is git-ignored — keep it that way.
- The dashboard only reads status pages; it never changes router settings.
