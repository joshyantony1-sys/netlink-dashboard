"""
app.py
------
Runs a small local web server that:
  - serves the dashboard at  http://127.0.0.1:5000/
  - serves live router data at  /api/status  (JSON)

Run it on a machine that's on the same network as the router.

  python app.py            # uses config.json
  DEMO=1 python app.py     # demo mode: serves sample data, no router needed

Demo mode is the fastest way to confirm the dashboard renders before you wire
in real credentials.
"""

import json
import os
import time
import urllib3
from pathlib import Path

from flask import Flask, jsonify, render_template

from router_client_browser import RouterClient, RouterError

# These ONTs often use self-signed certs; silence the noisy warning.
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

app = Flask(__name__)

CONFIG_PATH = Path(__file__).parent / "config.json"
DEMO = os.environ.get("DEMO") == "1"

# very small cache so the dashboard polling doesn't hammer the router
_cache = {"at": 0, "data": None}
CACHE_SECONDS = 5


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        raise RouterError(
            "config.json not found. Copy config.example.json to config.json and "
            "fill in your router's IP and password (or run with DEMO=1 to preview)."
        )
    return json.loads(CONFIG_PATH.read_text())


DEMO_DATA = {
    "ok": True,
    "demo": True,
    "sections": {
        "Device Info": {
            "Device model": "XPON+2GE+1POTS+2WIFI",
            "Device SN": "8C13E2-123458C13E206C00D",
            "Hardware Version": "V4.1",
            "Firmware Version": "V3.2.02-240423",
            "PON S/N": "GPON0006C00D",
        },
        "WAN Info": {
            "Connection Status": "Connected",
            "IP Address": "203.0.113.42",
            "Subnet Mask": "255.255.255.0",
            "Default Gateway": "203.0.113.1",
            "DNS": "1.1.1.1, 8.8.8.8",
            "Uptime": "6 days 02:14:37",
        },
        "Optical Info": {
            "RX Power": "-18.6 dBm",
            "TX Power": "2.3 dBm",
            "Temperature": "47.2 C",
            "Voltage": "3.28 V",
            "Bias Current": "9.1 mA",
        },
        "WLAN Info": {
            "SSID (2.4G)": "Netlink-Home",
            "SSID (5G)": "Netlink-Home-5G",
            "Channel (2.4G)": "Auto (6)",
            "Channel (5G)": "Auto (44)",
            "Security": "WPA2-PSK / WPA3",
        },
    },
    "clients": [
        {"Hostname": "joshs-laptop", "IP Address": "192.168.1.34", "MAC": "A4:83:E7:11:22:33", "Interface": "5G"},
        {"Hostname": "pixel-phone", "IP Address": "192.168.1.51", "MAC": "F0:2F:74:AA:BB:CC", "Interface": "2.4G"},
        {"Hostname": "solera-pi", "IP Address": "192.168.1.20", "MAC": "DC:A6:32:DE:AD:01", "Interface": "LAN1"},
        {"Hostname": "smart-tv", "IP Address": "192.168.1.77", "MAC": "8C:79:F5:99:88:77", "Interface": "5G"},
    ],
}


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/status")
def status():
    if DEMO:
        return jsonify(DEMO_DATA)

    now = time.time()
    if _cache["data"] and now - _cache["at"] < CACHE_SECONDS:
        return jsonify(_cache["data"])

    try:
        cfg = load_config()
        client = RouterClient(cfg)
        client.login()
        data = client.get_status()
        client.logout()
        _cache.update(at=now, data=data)
        return jsonify(data)
    except RouterError as e:
        return jsonify({"ok": False, "error": str(e)}), 502


if __name__ == "__main__":
    mode = "DEMO mode (sample data)" if DEMO else "LIVE mode - BROWSER engine (config.json)"
    print(f"\n  Netlink dashboard — {mode}")
    print("  Open http://127.0.0.1:5000  in your browser\n")
    app.run(host="0.0.0.0", port=5000, debug=False)
