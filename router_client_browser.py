"""
router_client_browser.py
------------------------
A browser-driven replacement for router_client.py.

Why this exists
===============
The Netlink/GPON ONT firmware builds its status pages with JavaScript inside a
frameset. A plain `requests` fetch often receives only the outer frameset shell
(no data) or a JS template the data hasn't been poured into yet. A real browser,
however, logs in, runs the page's JavaScript, loads the inner frames, and ends up
with the same fully-rendered tables a human sees.

This client uses Playwright (a headless Chromium) to *be* that browser:
  1. open the login page, type the username/password + the on-page verification
     code, submit, and let the firmware set its session cookie,
  2. for each configured page, navigate to it, wait for the content to render
     (including inside frames), and read the visible tables,
  3. hand back the same {sections, clients} shape app.py already expects, so the
     dashboard and /api/status don't change at all.

It exposes the SAME public surface as the old client:
    RouterClient(config).get_status()  -> dict
    RouterError
so app.py can import either one.

Requirements (installed once on the PC):
    pip install playwright
    python -m playwright install chromium
"""

from __future__ import annotations

import re
import time
from typing import Any

try:
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
except Exception as _e:  # pragma: no cover - import guard for a friendly message
    sync_playwright = None
    PWTimeout = Exception
    _IMPORT_ERROR = _e
else:
    _IMPORT_ERROR = None


class RouterError(Exception):
    """Raised when the router can't be reached or login fails."""


# ---- small parsing helpers (work on rendered HTML, not raw fetch) -----------

def _clean(s: str) -> str:
    return " ".join((s or "").split()).strip()


def _round_measure(value: str) -> str:
    """'-24.089354  dBm' -> '-24.1 dBm';  '3.244800 V' -> '3.2 V'."""
    m = re.match(r"\s*(-?\d+(?:\.\d+)?)\s*(.*)$", value or "")
    if not m:
        return value
    num = round(float(m.group(1)), 1)
    unit = m.group(2).strip()
    num_str = f"{num:.1f}".rstrip("0").rstrip(".") if "." in f"{num}" else f"{num}"
    return f"{num_str} {unit}".strip()


class RouterClient:
    """Browser-driven client. Same interface as the requests-based one."""

    def __init__(self, config: dict):
        self.cfg = config
        self.base = config["router_url"].rstrip("/")
        self.auth = config.get("auth", {})
        self.timeout = int(config.get("timeout_seconds", 12)) * 1000  # ms for PW
        self.headless = config.get("headless", True)

    # --- compatibility no-ops ---------------------------------------------
    # The old requests-based client exposed login()/logout(); this client does
    # both inside get_status() (the browser opens, logs in, reads, and closes in
    # one pass), so these exist only so app.py can keep calling them unchanged.
    def login(self) -> None:
        return None

    def logout(self) -> None:
        return None

    # --- url helper --------------------------------------------------------
    def _url(self, path: str) -> str:
        if path.startswith("http"):
            return path
        return f"{self.base}/{path.lstrip('/')}"

    # --- public entry point ------------------------------------------------
    def get_status(self) -> dict:
        if sync_playwright is None:
            raise RouterError(
                "Playwright isn't installed. Run:  pip install playwright   then  "
                "python -m playwright install chromium"
            )

        result: dict[str, Any] = {"ok": True, "sections": {}, "clients": []}
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=self.headless)
                context = browser.new_context(ignore_https_errors=True)
                page = context.new_page()
                page.set_default_timeout(self.timeout)

                self._login(page)

                for spec in self.cfg.get("pages", []):
                    name = spec["name"]
                    ptype = spec.get("type", "")
                    try:
                        self._goto(page, spec["path"])
                        if ptype == "clients":
                            rows = self._read_client_rows(page)
                            if rows:
                                result["clients"] = rows
                            else:
                                # don't blank the dashboard; just skip silently
                                pass
                        elif ptype == "gpon":
                            optical, traffic = self._read_gpon(page)
                            if optical:
                                result["sections"]["Optical Info"] = optical
                            if traffic:
                                result["sections"]["GPON Traffic"] = traffic
                        elif ptype == "uptime":
                            up = self._read_uptime(page)
                            result["sections"][name] = (
                                {"Uptime": up} if up else {"_error": "no uptime found"}
                            )
                        elif ptype == "wan":
                            result["sections"][name] = self._read_wan(page)
                        else:
                            result["sections"][name] = self._read_kv(page)
                    except PWTimeout:
                        result["sections"][name] = {"_error": "page timed out"}
                    except Exception as e:  # keep going; report per-card
                        result["sections"][name] = {"_error": str(e)[:160]}

                context.close()
                browser.close()
        except RouterError:
            raise
        except Exception as e:
            raise RouterError(f"Browser session failed: {e}")

        return result

    # --- login -------------------------------------------------------------
    def _login(self, page) -> None:
        user = self.auth.get("username", "admin")
        pw = self.auth.get("password", "")
        login_page = self.auth.get("login_page_path", "/admin/login.asp")

        try:
            page.goto(self._url(login_page), wait_until="domcontentloaded")
        except Exception as e:
            raise RouterError(
                f"Couldn't open the login page at {self._url(login_page)}: {e}. "
                "Check the router IP and that this PC is on the LAN."
            )

        # The firmware bakes a per-load verification code into a JS function like
        #   function CreateCode(){ ... obj.value='y6jec'; }
        # It may render into the verification input on load, or we set it ourselves.
        html = page.content()
        code = self._extract_code(html)

        # Fill the VISIBLE fields the page shows (username1 / psd1).
        self._fill_first(page, [
            "input[name='username1']", "#username1",
        ], user)
        self._fill_first(page, [
            "input[name='psd1']", "#psd1", "input[type='password']",
        ], pw)
        if code:
            self._fill_first(page, [
                "input[name='verification_code']", "#verification_code",
                "input[name='vcode']",
            ], code)

        # The firmware's on_submit() copies username1->username and psd1->psd at
        # click time. We don't want to depend on guessing the right button (the page
        # has several button-named inputs incl. a Create_Code refresh), so we set the
        # HIDDEN username/psd fields ourselves first, then invoke the firmware's own
        # login routine by name. That populates the CSRF token exactly as a real click
        # would. A button click and a raw form submit are kept as fallbacks.
        try:
            page.evaluate(
                """(creds) => {
                    const set = (n, v) => {
                        const el = document.querySelector("input[name='"+n+"']");
                        if (el) el.value = v;
                    };
                    set('username', creds.u); set('psd', creds.p);
                    set('username1', creds.u); set('psd1', creds.p);
                    if (creds.c) set('verification_code', creds.c);
                }""",
                {"u": user, "p": pw, "c": code or ""},
            )
        except Exception:
            pass

        submitted = False
        try:
            ran = page.evaluate(
                """() => {
                    if (typeof on_submit === 'function') { on_submit(); return 'on_submit'; }
                    if (typeof doLogin === 'function') { doLogin(); return 'doLogin'; }
                    if (typeof login === 'function')   { login();   return 'login'; }
                    return '';
                }"""
            )
            submitted = bool(ran)
        except Exception:
            submitted = False

        if not submitted:
            # click a real login button as a fallback
            for sel in [
                "input[type='submit']", "button[type='submit']",
                "#loginbtn", "#btnLogin", "input[value='Login']",
                "input[name='button'][value*='ogin']",
                "button:has-text('Login')", "a:has-text('Login')",
            ]:
                try:
                    if page.locator(sel).count() > 0:
                        page.locator(sel).first.click()
                        submitted = True
                        break
                except Exception:
                    continue

        if not submitted:
            try:
                page.evaluate("() => { var f=document.forms[0]; if (f) f.submit(); }")
            except Exception:
                pass

        # Give the firmware a moment to set its session and redirect.
        try:
            page.wait_for_load_state("networkidle", timeout=self.timeout)
        except Exception:
            time.sleep(1.0)

        # Verify we're not still sitting on the login page.
        cur = (page.url or "").lower()
        body = ""
        try:
            body = (page.content() or "").lower()
        except Exception:
            pass
        if "login.asp" in cur or ("verification" in body and "csrftoken" in body and "logout" not in body):
            raise RouterError(
                "Login didn't take - the router stayed on the login page. "
                "Most often a wrong password, or the verification code field changed."
            )

    @staticmethod
    def _extract_code(html: str) -> str | None:
        """Pull the on-page verification code out of the login JS, if present."""
        # common pattern: ...value='y6jec'  inside a CreateCode()-style function
        for pat in [
            r"CreateCode[\s\S]{0,400}?value\s*=\s*['\"]([A-Za-z0-9]{3,8})['\"]",
            r"verification[_A-Za-z]*\s*=\s*['\"]([A-Za-z0-9]{3,8})['\"]",
            r"checkcode\s*=\s*['\"]([A-Za-z0-9]{3,8})['\"]",
        ]:
            m = re.search(pat, html, re.I)
            if m:
                return m.group(1)
        return None

    @staticmethod
    def _fill_first(page, selectors, value) -> bool:
        for sel in selectors:
            try:
                loc = page.locator(sel)
                if loc.count() > 0:
                    loc.first.fill(value)
                    return True
            except Exception:
                continue
        return False

    # --- navigation + frame-aware reading ---------------------------------
    def _goto(self, page, path: str) -> None:
        page.goto(self._url(path), wait_until="domcontentloaded")
        # let JS/frames populate; wait for a table to appear in page or any frame
        try:
            page.wait_for_load_state("networkidle", timeout=self.timeout)
        except Exception:
            pass
        # give late JS a beat
        time.sleep(0.4)

    @staticmethod
    def _all_frames(page):
        """Return the main page plus every child frame as readable contexts."""
        ctxs = [page]
        try:
            ctxs.extend([f for f in page.frames])
        except Exception:
            pass
        return ctxs

    def _read_wan(self, page) -> dict:
        """
        The WAN page is a WIDE table (Service Interface, VLAN, State, IP, ...),
        not the simple 2-cell layout. Read every wide (>=3 col) table across all
        frames, find the INTERNET interface row, and pull clean connection facts.
        """
        js = r"""
        () => {
          const out = [];
          const tables = Array.from(document.querySelectorAll('table'));
          for (const t of tables) {
            const trs = Array.from(t.querySelectorAll('tr'));
            if (trs.length < 2) continue;
            const head = Array.from(trs[0].querySelectorAll('td,th')).map(c=>c.innerText.trim());
            if (head.length < 3) continue;
            const rows = [];
            for (let i=1;i<trs.length;i++){
              const cells = Array.from(trs[i].querySelectorAll('td,th')).map(c=>c.innerText.trim());
              if (cells.length === head.length && cells.some(x=>x)) {
                const o = {}; head.forEach((h,j)=>o[h]=cells[j]); rows.push(o);
              }
            }
            if (rows.length) out.push({head, rows});
          }
          return out;
        }"""

        wide = []
        for ctx in self._all_frames(page):
            try:
                got = ctx.evaluate(js)
            except Exception:
                continue
            if got:
                wide.extend(got)

        def pick_internet(rows):
            for r in rows:
                first = next(iter(r.values()), "")
                if "INTERNET" in (first or "").upper():
                    return r
            return rows[0] if rows else {}

        def get(d, *needles):
            for n in needles:
                for k, v in d.items():
                    if n in k.lower() and v:
                        return v
            return None

        status_row, net_row = {}, {}
        for tbl in wide:
            hset = " ".join(tbl["head"]).lower()
            if "ip address" in hset and "gateway" not in hset:
                status_row = pick_internet(tbl["rows"]) or status_row
            elif "gateway" in hset or "dns" in hset:
                net_row = pick_internet(tbl["rows"]) or net_row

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

        # fall back to plain key/value rows if the wide layout wasn't found
        return summary or self._read_kv(page)

    def _read_kv(self, page) -> dict:
        """Read every two-cell label->value row, across the page and all frames."""
        data: dict[str, str] = {}
        js = r"""
        () => {
          const out = [];
          const rows = document.querySelectorAll('tr');
          rows.forEach(tr => {
            const cells = tr.querySelectorAll('td, th');
            if (cells.length === 2) {
              const k = cells[0].innerText.trim();
              const v = cells[1].innerText.trim();
              if (k && v) out.push([k, v]);
            }
          });
          return out;
        }"""
        for ctx in self._all_frames(page):
            try:
                pairs = ctx.evaluate(js)
            except Exception:
                continue
            for k, v in pairs or []:
                k = _clean(k).rstrip(":")
                v = _clean(v)
                if k and v and len(k) < 60 and k not in data:
                    data[k] = v
        return data

    def _read_client_rows(self, page) -> list[dict]:
        """Find a wide (>=3 col) table that looks like a DHCP/client list."""
        js = r"""
        () => {
          const tables = Array.from(document.querySelectorAll('table'));
          for (const t of tables) {
            const trs = Array.from(t.querySelectorAll('tr'));
            if (trs.length < 2) continue;
            const head = Array.from(trs[0].querySelectorAll('td,th')).map(c=>c.innerText.trim());
            if (head.length < 3) continue;
            const hay = head.join(' ').toLowerCase();
            if (!/mac|ip|device|host|lease|connect/.test(hay)) continue;
            const rows = [];
            for (let i=1;i<trs.length;i++){
              const cells = Array.from(trs[i].querySelectorAll('td,th')).map(c=>c.innerText.trim());
              if (cells.length === head.length && cells.some(x=>x)) {
                const o = {}; head.forEach((h,j)=>o[h]=cells[j]); rows.push(o);
              }
            }
            if (rows.length) return rows;
          }
          return [];
        }"""
        for ctx in self._all_frames(page):
            try:
                rows = ctx.evaluate(js)
            except Exception:
                continue
            if rows:
                # normalise to the dashboard's friendly columns where possible
                norm = []
                for r in rows:
                    o = {}
                    for k, v in r.items():
                        lk = k.lower()
                        if "device" in lk or "host" in lk or "name" in lk:
                            o["Hostname"] = v
                        elif "ip" in lk:
                            o["IP Address"] = v
                        elif "mac" in lk:
                            o["MAC"] = v
                        elif "connect" in lk or "type" in lk or "interface" in lk:
                            o["Interface"] = v
                        elif "lease" in lk:
                            o["Lease"] = v
                        else:
                            o[k] = v
                    norm.append(o)
                return norm
        return []

    def _read_gpon(self, page):
        kv = self._read_kv(page)

        def get(*needles):
            for n in needles:
                for k, v in kv.items():
                    if n in k.lower() and v:
                        return v
            return None

        optical: dict[str, str] = {}
        measures = [
            ("Rx Power", ["rx power", "rxpower", "recvpower", "optical rx"], True),
            ("Tx Power", ["tx power", "txpower", "transpower", "optical tx"], True),
            ("Temperature", ["temper", "temp"], True),
            ("Voltage", ["voltage", "volt"], True),
            ("Bias Current", ["bias"], True),
            ("Connect State", ["connect state", "ponstate", "linkstate", "los"], False),
            ("FEC Capability", ["fec capability"], False),
            ("FEC Upstream", ["fec upstream"], False),
            ("FEC Downstream", ["fec downstream"], False),
        ]
        for label, needles, is_measure in measures:
            v = get(*needles)
            if v:
                optical[label] = _round_measure(v) if is_measure else v

        traffic: dict[str, str] = {}
        counter_words = ("packet", "bytes", "error", "dropped", "pause")
        for k, v in kv.items():
            if any(w in k.lower() for w in counter_words) and v:
                traffic[k] = v

        return optical or kv, traffic

    def _read_uptime(self, page) -> str | None:
        kv = self._read_kv(page)
        for k, v in kv.items():
            if "uptime" in k.lower() or "up time" in k.lower():
                return v
        # fall back to an HH:MM:SS anywhere in any frame
        for ctx in self._all_frames(page):
            try:
                txt = ctx.evaluate("() => document.body ? document.body.innerText : ''")
            except Exception:
                continue
            m = re.search(r"\b(\d{1,4}:\d{2}:\d{2})\b", txt or "")
            if m:
                return m.group(1)
        return None
