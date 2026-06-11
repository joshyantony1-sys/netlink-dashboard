"""
router_client.py
----------------
Talks to a Netlink / generic GPON ONT web admin interface.

The admin pages on these devices are simple HTML: each status screen is a table
of `label -> value` rows (e.g. "Firmware Version | V3.2.02-240423"). So instead
of hardcoding field names for one firmware, this client logs in once, fetches the
pages you list in config.json, and parses every two-column table row it finds into
a dict. That makes it portable across the many near-identical GPON firmwares.

If anything here doesn't match your router, see the README section
"Finding your router's login + pages" — you capture the real request once with
your browser's DevTools and drop the details into config.json.
"""

from __future__ import annotations

import base64
import re
import requests
from bs4 import BeautifulSoup


class RouterError(Exception):
    """Raised when the router can't be reached or login fails."""


class RouterClient:
    def __init__(self, config: dict):
        self.cfg = config
        self.base = config["router_url"].rstrip("/")
        self.auth = config.get("auth", {})
        self.timeout = config.get("timeout_seconds", 8)
        self.session = requests.Session()
        # Many of these ONTs use self-signed certs or plain http; don't choke on TLS.
        self.session.verify = False
        self._logged_in = False

    # --- connection / auth -------------------------------------------------

    def _url(self, path: str) -> str:
        if path.startswith("http"):
            return path
        return f"{self.base}/{path.lstrip('/')}"

    def login(self) -> None:
        """Authenticate using whichever method is set in config: form | basic | none."""
        method = self.auth.get("method", "form").lower()
        user = self.auth.get("username", "")
        pw = self.auth.get("password", "")

        try:
            if method == "none":
                self._logged_in = True
                return

            if method == "basic":
                self.session.auth = (user, pw)
                # Probe a page to confirm the credentials are accepted.
                probe = self.cfg["pages"][0]["path"] if self.cfg.get("pages") else "/"
                r = self.session.get(self._url(probe), timeout=self.timeout)
                if r.status_code == 401:
                    raise RouterError("Router rejected the username/password (HTTP 401).")
                self._logged_in = True
                return

            # method == "form"  (the common case)
            login_path = self.auth.get("login_path", "/boaform/admin/formLogin")
            ufield = self.auth.get("username_field", "username")
            pfield = self.auth.get("password_field", "psd")

            pw_to_send = base64.b64encode(pw.encode()).decode() if self.auth.get("base64_password") else pw

            payload: dict[str, str] = {}

            # Many of these (Boa-based) firmwares protect login with a per-load CSRF
            # token and a verification code embedded in the login page. If a
            # login_page_path is configured, fetch it first (in this same session)
            # and scrape those hidden fields so we submit exactly what the browser
            # would. The cookie set on this GET is what binds the token to us.
            login_page_path = self.auth.get("login_page_path")
            if login_page_path:
                try:
                    gp = self.session.get(self._url(login_page_path), timeout=self.timeout)
                    page_html = gp.text
                except requests.exceptions.RequestException as e:
                    raise RouterError(f"Couldn't load the login page {login_page_path}: {e}")

                # carry over every hidden input (csrftoken, sec_lang, loginSelinit, ismobile, ...)
                soup = BeautifulSoup(page_html, "html.parser")
                for inp in soup.find_all("input"):
                    name = inp.get("name")
                    itype = (inp.get("type") or "text").lower()
                    if name and itype not in ("button", "submit", "reset", "image"):
                        payload[name] = inp.get("value", "") or ""

                # the verification "captcha" is baked into the page's JS, e.g.
                #   getElementById('check_code').value='y6jec';
                vfield = self.auth.get("verification_field", "verification_code")
                if vfield:
                    m = re.search(
                        r"""value\s*=\s*['"]([A-Za-z0-9]{3,12})['"]""",
                        re.search(r"CreateCode\s*\([^)]*\)\s*\{(.*?)\}", page_html, re.S).group(1)
                    ) if re.search(r"CreateCode\s*\([^)]*\)\s*\{(.*?)\}", page_html, re.S) else None
                    if m:
                        payload[vfield] = m.group(1)

            # username/password go in last so they always win
            payload[ufield] = user
            payload[pfield] = pw_to_send
            # the visible fields the page's JS copies from (mirror the browser submit)
            payload["username1"] = user
            payload["psd1"] = pw_to_send
            payload["sec_lang"] = payload.get("sec_lang", "0") or "0"
            payload.update(self.auth.get("extra_fields", {}))

            r = self.session.post(
                self._url(login_path),
                data=payload,
                timeout=self.timeout,
                allow_redirects=True,
            )
            if r.status_code >= 400:
                raise RouterError(
                    f"Login POST to {login_path} returned HTTP {r.status_code}. "
                    "Double-check login_path and the field names in config.json."
                )
            # Heuristic: if we got bounced straight back to a login page, the
            # credentials or token didn't take.
            if "formlogin" in r.text.lower() and re.search(r'type\s*=\s*["\']?password', r.text.lower()):
                raise RouterError(
                    "Login was rejected (the router returned the login page again). "
                    "Check the password, and that login_page_path is correct so the "
                    "CSRF token and verification code can be read."
                )
            self._logged_in = True

        except requests.exceptions.ConnectTimeout:
            raise RouterError(f"Timed out reaching {self.base}. Is the router IP correct and on this network?")
        except requests.exceptions.ConnectionError:
            raise RouterError(f"Couldn't connect to {self.base}. Check the IP and that you're on the LAN.")

    def logout(self) -> None:
        path = self.auth.get("logout_path")
        if path and self._logged_in:
            try:
                self.session.get(self._url(path), timeout=self.timeout)
            except requests.exceptions.RequestException:
                pass

    # --- fetching / parsing ------------------------------------------------

    def fetch_page(self, path: str) -> str:
        if not self._logged_in:
            self.login()
        try:
            r = self.session.get(self._url(path), timeout=self.timeout)
        except requests.exceptions.RequestException as e:
            raise RouterError(f"Failed to fetch {path}: {e}")
        if r.status_code >= 400:
            raise RouterError(f"Page {path} returned HTTP {r.status_code}.")
        return r.text

    @staticmethod
    def parse_two_column_tables(html: str) -> dict:
        """
        Pull every `label -> value` pair out of all tables on the page.
        Rows with exactly two cells become one key/value entry; the label is
        cleaned up (trailing colons removed, whitespace collapsed).
        """
        soup = BeautifulSoup(html, "html.parser")
        data: dict[str, str] = {}
        for row in soup.find_all("tr"):
            cells = row.find_all(["td", "th"])
            if len(cells) != 2:
                continue
            label = " ".join(cells[0].get_text(" ", strip=True).split()).rstrip(":")
            value = " ".join(cells[1].get_text(" ", strip=True).split())
            if label and value and len(label) < 60:
                data[label] = value
        return data

    @staticmethod
    def parse_client_table(html: str) -> list[dict]:
        """
        Best-effort parse of a wider table (3+ columns) into a list of rows using
        the header row as keys. Used for things like the DHCP client list.
        """
        soup = BeautifulSoup(html, "html.parser")
        rows: list[dict] = []
        for table in soup.find_all("table"):
            trs = table.find_all("tr")
            if len(trs) < 2:
                continue
            headers = [c.get_text(" ", strip=True) for c in trs[0].find_all(["td", "th"])]
            if len(headers) < 3:
                continue
            for tr in trs[1:]:
                cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
                if len(cells) == len(headers) and any(cells):
                    rows.append(dict(zip(headers, cells)))
            if rows:
                break  # take the first table that looks like a client list
        return rows

    @staticmethod
    def _wide_tables(soup):
        """Return [(headers, [row dicts])] for every table with 3+ columns."""
        out = []
        for table in soup.find_all("table"):
            trs = table.find_all("tr")
            if len(trs) < 2:
                continue
            headers = [c.get_text(" ", strip=True) for c in trs[0].find_all(["td", "th"])]
            if len(headers) < 3:
                continue
            rows = []
            for tr in trs[1:]:
                cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
                if len(cells) == len(headers) and any(cells):
                    rows.append(dict(zip(headers, cells)))
            if rows:
                out.append((headers, rows))
        return out

    @staticmethod
    def _parse_wan_js(html: str) -> dict:
        """
        On this firmware the WAN table is empty in the HTML and filled by JS from
        an array of `new it("key", value)` pairs, one block per interface. Parse
        that array directly and summarise the INTERNET interface.
        """
        # each interface is one it_nr(...) block; pull the it("k", v) pairs inside
        blocks = re.findall(r"it_nr\((.*?)\)\);", html, re.S)
        if not blocks:
            return {}
        interfaces = []
        for block in blocks:
            pairs = re.findall(r"""it\(\s*["']([^"']+)["']\s*,\s*([^)]*?)\)""", block)
            d = {}
            for k, raw in pairs:
                v = raw.strip().strip('"').strip("'").strip()
                d[k] = v
            if d:
                interfaces.append(d)
        if not interfaces:
            return {}

        # prefer the internet/PPPoE interface; fall back to the first
        chosen = next((d for d in interfaces
                       if "INTERNET" in d.get("servName", "").upper()
                       or d.get("protocol", "").upper() == "PPPOE"), interfaces[0])

        summary: dict[str, str] = {}
        st = chosen.get("strStatus", "")
        if st:
            summary["Connection Status"] = "Connected" if st.lower() == "up" else st
        if chosen.get("protocol"):
            summary["Protocol"] = chosen["protocol"]
        if chosen.get("ipAddr"):
            summary["IP Address"] = chosen["ipAddr"]
        if chosen.get("netmask"):
            summary["Subnet Mask"] = chosen["netmask"]
        if chosen.get("gateway"):
            summary["Default Gateway"] = chosen["gateway"]
        dns = ", ".join(x for x in [chosen.get("dns1"), chosen.get("dns2")] if x)
        if dns:
            summary["DNS"] = dns
        if chosen.get("MacAddr"):
            summary["MAC Address"] = chosen["MacAddr"]
        return summary

    @classmethod
    def parse_wan(cls, html: str) -> dict:
        """
        Pull the internet interface's key facts into clean label->value fields the
        Connection card can use: status, IP, gateway, DNS. Handles both the JS-
        populated variant (data in a `new it(...)` array) and a plain wide table.
        """
        js = cls._parse_wan_js(html)
        if js:
            return js

        soup = BeautifulSoup(html, "html.parser")
        tables = cls._wide_tables(soup)

        def pick_internet(rows):
            for r in rows:
                first = next(iter(r.values()), "")
                if "INTERNET" in first.upper():
                    return r
            return rows[0] if rows else {}

        def get(d, *needles):
            for n in needles:
                for k, v in d.items():
                    if n in k.lower():
                        return v
            return None

        status_row, net_row = {}, {}
        for headers, rows in tables:
            hset = " ".join(headers).lower()
            if "ip address" in hset and "gateway" not in hset:
                status_row = pick_internet(rows)
            elif "gateway" in hset or "dns" in hset:
                net_row = pick_internet(rows)

        summary: dict[str, str] = {}
        state = get(status_row, "state")
        if state:
            summary["Connection Status"] = "Connected" if state.strip().lower() == "up" else state
        for label, needles in [("Protocol", ["protocol"]), ("IP Address", ["ip address"]),
                               ("Subnet Mask", ["subnet"]), ("MAC Address", ["mac"])]:
            v = get(status_row, *needles)
            if v:
                summary[label] = v
        gw = get(net_row, "default gateway", "gateway")
        if gw:
            summary["Default Gateway"] = gw
        dns = ", ".join(x for x in [get(net_row, "primarydns", "primary dns"),
                                    get(net_row, "secondarydns", "secondary dns")] if x)
        if dns:
            summary["DNS"] = dns

        # if we couldn't recognise the layout, fall back to two-column parsing
        return summary or cls.parse_two_column_tables(html)

    # --- high level --------------------------------------------------------

    @staticmethod
    def _js_records(html: str) -> list[dict]:
        """
        Generic reader for this firmware's pattern of building tables from a JS
        array of `new it("key", value)` pairs (one record per push/it_nr block).
        Returns a list of {key: value} dicts.
        """
        records = []
        blocks = re.findall(r"it_nr\((.*?)\)\);", html, re.S)
        for block in blocks:
            pairs = re.findall(r"""it\(\s*["']([^"']+)["']\s*,\s*([^)]*?)\)""", block)
            d = {k: v.strip().strip('"').strip("'").strip() for k, v in pairs}
            if d:
                records.append(d)
        return records

    @classmethod
    def parse_gpon(cls, html: str) -> dict:
        """Optical / GPON page: pull RX/TX power, temperature, voltage, bias."""
        recs = cls._js_records(html)
        out: dict[str, str] = {}

        def find(rec, *needles):
            for n in needles:
                for k, v in rec.items():
                    if n in k.lower():
                        return v
            return None

        if recs:
            r = recs[0]
            mapping = [
                ("RX Power", ["rxpower", "rx_power", "rx power", "rxpwr", "recvpower", "optical rx", "rxoptical"]),
                ("TX Power", ["txpower", "tx_power", "tx power", "txpwr", "transpower", "optical tx", "txoptical"]),
                ("Temperature", ["temper", "temp"]),
                ("Voltage", ["voltage", "volt"]),
                ("Bias Current", ["bias"]),
                ("PON State", ["ponstate", "linkstate", "los", "state", "status"]),
            ]
            used_keys = set()
            for label, needles in mapping:
                for n in needles:
                    hit = next((k for k in r if n in k.lower() and k not in used_keys), None)
                    if hit and r[hit] not in (None, ""):
                        out[label] = r[hit]
                        used_keys.add(hit)
                        break
            # surface any remaining raw fields under their own names so unfamiliar
            # firmware key naming is never silently dropped
            for k, v in r.items():
                if k not in used_keys and v not in (None, "") and k.lower() not in ("servname", "encaps", "servtype"):
                    out.setdefault(k, v)
        # fall back to plain tables if the JS pattern wasn't found
        return out or cls.parse_two_column_tables(html)

    @classmethod
    def parse_uptime(cls, html: str) -> str | None:
        """PPPoE Uptime page: return the uptime string for the internet interface."""
        recs = cls._js_records(html)
        for r in recs:
            name = r.get("servName", "")
            if "INTERNET" in name.upper() or "uptime" in " ".join(r.keys()).lower():
                for k, v in r.items():
                    if "uptime" in k.lower() or "time" in k.lower():
                        return v
        if recs:
            for k, v in recs[0].items():
                if "time" in k.lower():
                    return v
        # last resort: a 2-column "Uptime" row, or an HH:MM:SS in a wide table
        kv = cls.parse_two_column_tables(html)
        for k, v in kv.items():
            if "uptime" in k.lower():
                return v
        m = re.search(r"\b(\d{1,4}:\d{2}:\d{2})\b", html)
        return m.group(1) if m else None

    def get_status(self) -> dict:
        """Fetch and parse every page in config; return a dict keyed by page name."""
        result: dict[str, object] = {"ok": True, "sections": {}, "clients": []}
        for page in self.cfg.get("pages", []):
            name = page["name"]
            try:
                html = self.fetch_page(page["path"])
                ptype = page.get("type")
                if ptype == "clients":
                    result["clients"] = self.parse_client_table(html)
                elif ptype == "wan":
                    result["sections"][name] = self.parse_wan(html)
                elif ptype == "gpon":
                    result["sections"][name] = self.parse_gpon(html)
                elif ptype == "uptime":
                    up = self.parse_uptime(html)
                    result["sections"][name] = {"Uptime": up} if up else {"_error": "no uptime found"}
                else:
                    result["sections"][name] = self.parse_two_column_tables(html)
            except RouterError as e:
                result["sections"][name] = {"_error": str(e)}
        return result
