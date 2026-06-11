"""
discover.py
-----------
One-time setup helper. Logs in using config.json, then:
  1. fetches the frameset/menu pages and collects every .asp link it finds
     (this is how it learns your firmware's real page names), and
  2. probes each candidate, reporting which ones contain a parseable
     label/value table.

  python discover.py

Copy the lines marked OK into the "pages" list of config.json. The one marked
"clients" (a wide table) should get  "type": "clients"  added.
"""

import json
import re
from pathlib import Path
from urllib.parse import urljoin, urlparse

import urllib3
from bs4 import BeautifulSoup

from router_client import RouterClient, RouterError

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# pages that usually hold the navigation / frames on these ONTs
CONTAINERS = ["/", "/index.asp", "/admin/index.asp", "/main.asp",
              "/left.html", "/menu.asp", "/top.asp", "/status_device_basic_info.asp"]

# This firmware draws its menu with JavaScript, so there are no static links to
# crawl. But it names status pages by a clear convention -- the confirmed one is
# status_device_basic_info.asp -- so we probe the likely siblings directly.
STATUS_GUESSES = [
    "/status_device_basic_info.asp",
    "/status_wan_basic_info.asp",
    "/status_pon_basic_info.asp",
    "/status_optical_basic_info.asp",
    "/status_gpon_basic_info.asp",
    "/status_user_basic_info.asp",
    "/status_voip_basic_info.asp",
    "/status_remote_basic_info.asp",
    "/status_remotemanage_basic_info.asp",
    "/status_lan_basic_info.asp",
    "/status_wlan_basic_info.asp",
    "/status_wlan5g_basic_info.asp",
    "/status_lan_dhcp_info.asp",
    "/status_dhcp_basic_info.asp",
    "/status_arp_info.asp",
]


def collect_links(client, base):
    """Gather candidate .asp paths from the menu/frame pages."""
    found = set()
    for path in CONTAINERS:
        try:
            html = client.fetch_page(path)
        except RouterError:
            continue
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup.find_all(["a", "frame", "iframe"]):
            href = tag.get("href") or tag.get("src")
            if not href:
                continue
            if ".asp" not in href.lower() and ".htm" not in href.lower():
                continue
            p = urlparse(urljoin(base + "/", href)).path
            if p and "login" not in p.lower() and "logout" not in p.lower():
                found.add(p)
    return sorted(found)


def main():
    cfg_path = Path(__file__).parent / "config.json"
    if not cfg_path.exists():
        print("config.json not found. Copy config.example.json first and add your password.")
        return

    cfg = json.loads(cfg_path.read_text())
    client = RouterClient(cfg)
    try:
        client.login()
    except RouterError as e:
        print(f"Login failed: {e}")
        return
    print("Login OK.\n")

    base = cfg["router_url"].rstrip("/")
    candidates = sorted(set(collect_links(client, base)) | set(STATUS_GUESSES))
    if not candidates:
        print("Couldn't read any menu links. Run:  python debug_fetch.py /")
        client.logout()
        return

    print(f"Probing {len(candidates)} pages found in the menu...\n")
    pages_for_config = []
    for path in candidates:
        try:
            html = client.fetch_page(path)
        except RouterError:
            print(f"  x    {path:42s}  (error)")
            continue
        pairs = client.parse_two_column_tables(html)
        clients = client.parse_client_table(html)
        if pairs:
            sample = next(iter(pairs.items()))[0]
            print(f"  OK   {path:42s}  ({len(pairs)} fields, e.g. {sample!r})")
            pages_for_config.append({"name": Path(path).stem, "path": path})
        elif clients:
            print(f"  OK   {path:42s}  (client table, {len(clients)} rows -> add \"type\":\"clients\")")
            pages_for_config.append({"name": "Clients", "path": path, "type": "clients"})
        else:
            print(f"  --   {path:42s}  (no readable table)")

    client.logout()

    if pages_for_config:
        print("\nSuggested \"pages\" block for config.json:\n")
        print(json.dumps({"pages": pages_for_config}, indent=2))
    else:
        print("\nLogged in fine, but no parseable pages found. Paste the menu list above to me.")


if __name__ == "__main__":
    main()
