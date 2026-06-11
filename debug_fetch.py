"""
debug_fetch.py
--------------
Diagnostic. Logs in with config.json, then fetches one or more paths and reports
what the router actually returned, so we can tell WHY discover.py found no tables.

  python debug_fetch.py                 # checks "/"
  python debug_fetch.py / /status.asp   # checks specific paths

For each path it:
  - saves the raw HTML to debug_<path>.html (so you can open it in a browser)
  - says whether it looks like the LOGIN page (means login failed) or a
    FRAMESET (means the real content lives at the frame paths it prints)
  - lists any frame/iframe sources and links that point at status pages

Paste the printed summary back and I'll set the exact paths + login for you.
"""

import json
import re
import sys
from pathlib import Path

import urllib3
from bs4 import BeautifulSoup

from router_client import RouterClient, RouterError

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def looks_like_login(html: str) -> bool:
    low = html.lower()
    has_pw = bool(re.search(r'type\s*=\s*["\']?password', low))
    mentions_login = "formlogin" in low or "loginusername" in low or ">login<" in low
    return has_pw or mentions_login


def summarize(path: str, html: str) -> None:
    safe = re.sub(r"[^a-zA-Z0-9]+", "_", path).strip("_") or "root"
    out = Path(f"debug_{safe}.html")
    out.write_text(html, encoding="utf-8", errors="replace")

    soup = BeautifulSoup(html, "html.parser")
    title = (soup.title.get_text(strip=True) if soup.title else "") or "(no title)"
    frames = [f.get("src") for f in soup.find_all(["frame", "iframe"]) if f.get("src")]
    links = sorted({
        a.get("href") for a in soup.find_all("a")
        if a.get("href") and (".asp" in a.get("href") or "status" in a.get("href").lower())
    })
    n_rows = sum(1 for tr in soup.find_all("tr") if len(tr.find_all(["td", "th"])) == 2)

    print(f"\n=== {path} ===")
    print(f"  saved raw HTML -> {out.name}   ({len(html)} bytes, title: {title!r})")
    print(f"  two-cell rows found: {n_rows}")

    if looks_like_login(html) and n_rows == 0:
        print("  >> Looks like the LOGIN page. Login probably failed —")
        print("     the login_path / field names in config.json need correcting.")
    if frames:
        print("  >> This is a FRAMESET. Real content lives at these frame paths:")
        for s in frames:
            print(f"       {s}")
        print("     Put the relevant ones into the \"pages\" list in config.json.")
    if links:
        print("  >> Links to status-like pages found on the page:")
        for s in links[:20]:
            print(f"       {s}")
    if not frames and not links and n_rows == 0 and not looks_like_login(html):
        print("  >> Unrecognized page. Open the saved file to see what came back.")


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
        print(f"Login step error: {e}")
        return

    paths = sys.argv[1:] or ["/"]
    for p in paths:
        try:
            html = client.fetch_page(p)
            summarize(p, html)
        except RouterError as e:
            print(f"\n=== {p} ===\n  fetch error: {e}")

    client.logout()
    print("\nDone. Paste this summary back, plus the login request details from")
    print("Chrome DevTools (Network tab) if it says login failed.")


if __name__ == "__main__":
    main()
