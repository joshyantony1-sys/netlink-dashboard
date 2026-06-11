"""
browser_login_test.py
---------------------
Runs ONE browser login against the router and reports, in plain English,
exactly what happened - so we can see whether login truly failed or whether
the success-check in router_client_browser.py is misfiring.

It saves:
  - login_after.png   (screenshot of the page right after submitting login)
  - device_after.png  (screenshot after navigating to the device info page)
  - login_diag.txt    (urls, titles, and a snippet of what was on each page)

Run it from the dashboard folder:
    python browser_login_test.py
"""

import json
import re
from pathlib import Path

from playwright.sync_api import sync_playwright

cfg = json.loads((Path(__file__).parent / "config.json").read_text())
base = cfg["router_url"].rstrip("/")
auth = cfg.get("auth", {})
user = auth.get("username", "admin")
pw = auth.get("password", "")
login_page = auth.get("login_page_path", "/admin/login.asp")

# pick the first non-clients page to test navigation against
test_path = "/status_device_basic_info.asp"
for p in cfg.get("pages", []):
    if p.get("type") != "clients":
        test_path = p["path"]
        break

out = []
def log(s):
    print(s)
    out.append(s)

with sync_playwright() as pw_ctx:
    browser = pw_ctx.chromium.launch(headless=True)
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    page.set_default_timeout(15000)

    log(f"1) opening login page: {base}{login_page}")
    page.goto(f"{base}{login_page}", wait_until="domcontentloaded")
    page.wait_for_timeout(800)
    log(f"   landed url: {page.url}")
    log(f"   title: {page.title()!r}")

    html = page.content()
    # what input fields exist?
    names = re.findall(r"<input[^>]*name=['\"]([^'\"]+)['\"]", html, re.I)
    log(f"   input fields on login page: {names}")
    # is there a verification code value baked in?
    codes = re.findall(r"value\s*=\s*['\"]([A-Za-z0-9]{4,6})['\"]", html)
    log(f"   candidate baked values (codes?): {codes[:8]}")

    # fill credentials into whatever exists
    def fill(sels, val):
        for s in sels:
            try:
                if page.locator(s).count() > 0:
                    page.locator(s).first.fill(val)
                    return s
            except Exception:
                pass
        return None

    u = fill(["input[name='username1']","input[name='username']","#username"], user)
    p_ = fill(["input[name='psd1']","input[name='psd']","#psd","input[type='password']"], pw)
    log(f"   filled username via {u}, password via {p_}")

    # read the verification field's current value (the JS may have set it)
    vcode_val = None
    for s in ["input[name='verification_code']","#verification_code","input[name='vcode']"]:
        try:
            if page.locator(s).count() > 0:
                vcode_val = page.locator(s).first.input_value()
                log(f"   verification field {s} current value: {vcode_val!r}")
                break
        except Exception:
            pass
    if vcode_val in (None, ""):
        # try to set it from a baked code
        m = re.search(r"CreateCode[\s\S]{0,400}?value\s*=\s*['\"]([A-Za-z0-9]{3,8})['\"]", html, re.I)
        if m:
            for s in ["input[name='verification_code']","#verification_code","input[name='vcode']"]:
                try:
                    if page.locator(s).count() > 0:
                        page.locator(s).first.fill(m.group(1))
                        log(f"   set verification field {s} = {m.group(1)} (from CreateCode)")
                        break
                except Exception:
                    pass

    log("2) submitting login...")
    # set hidden + visible fields directly, then call the firmware's own login fn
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
            {"u": user, "p": pw, "c": vcode_val or ""},
        )
    except Exception as e:
        log(f"   (field-set warning: {e})")

    clicked = None
    try:
        ran = page.evaluate(
            """() => {
                if (typeof on_submit === 'function') { on_submit(); return 'on_submit'; }
                if (typeof doLogin === 'function') { doLogin(); return 'doLogin'; }
                if (typeof login === 'function')   { login();   return 'login'; }
                return '';
            }"""
        )
        if ran:
            clicked = f"page function {ran}()"
    except Exception as e:
        log(f"   (login-fn warning: {e})")

    if not clicked:
        for s in ["input[type='submit']","button[type='submit']","#loginbtn",
                  "#btnLogin","input[value='Login']","input[name='button'][value*='ogin']",
                  "button:has-text('Login')","a:has-text('Login')"]:
            try:
                if page.locator(s).count() > 0:
                    page.locator(s).first.click()
                    clicked = s
                    break
            except Exception:
                pass
    if not clicked:
        page.evaluate("() => { var f=document.forms[0]; if (f) f.submit(); }")
        clicked = "form.submit() fallback"
    log(f"   submitted via {clicked}")

    page.wait_for_timeout(2500)
    log(f"   after-login url: {page.url}")
    log(f"   after-login title: {page.title()!r}")
    page.screenshot(path="login_after.png")
    body_now = (page.content() or "").lower()
    log(f"   page still mentions 'login.asp' in url? {'login.asp' in page.url.lower()}")
    log(f"   page has a Logout link? {'logout' in body_now}")
    log(f"   page has 'verification'? {'verification' in body_now}")

    log(f"3) navigating to test page: {base}{test_path}")
    page.goto(f"{base}{test_path}", wait_until="domcontentloaded")
    page.wait_for_timeout(1500)
    log(f"   url: {page.url}")
    log(f"   title: {page.title()!r}")
    page.screenshot(path="device_after.png", full_page=True)

    # count tables / rows visible across frames
    total_rows = 0
    has_xpon = False
    for fr in page.frames:
        try:
            n = fr.evaluate("() => document.querySelectorAll('tr').length")
            total_rows += n
            t = fr.evaluate("() => document.body ? document.body.innerText : ''")
            if "XPON" in (t or ""):
                has_xpon = True
        except Exception:
            pass
    log(f"   total <tr> across all frames: {total_rows}")
    log(f"   'XPON' visible anywhere: {has_xpon}")

    ctx.close()
    browser.close()

Path("login_diag.txt").write_text("\n".join(out), encoding="utf-8")
print("\nSaved: login_after.png, device_after.png, login_diag.txt")
print("Send me login_diag.txt contents (or a screenshot of this output) plus the two PNGs.")
