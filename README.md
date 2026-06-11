# Netlink monitor — a custom dashboard for your own GPON router

A small self-hosted dashboard for the Netlink XPON ONT (model `XPON+2GE+1POTS+2WIFI`)
and most near-identical Realtek/GPON web interfaces. It logs into the router's
admin pages, reads the status tables, and shows them on one clean screen: link
state, public IP, uptime, optical RX power, WiFi, and connected clients — without
clicking through five tabs.

It runs entirely on your own machine, on your own LAN, against your own device.

```
 ┌─────────────┐      ┌──────────────────┐      ┌─────────────────┐
 │  router      │ HTML │  app.py (Flask)  │ JSON │  dashboard      │
 │  192.168.1.1 │─────▶│  login + parse   │─────▶│  in your browser│
 └─────────────┘      └──────────────────┘      └─────────────────┘
```

The browser can't read `192.168.1.1` directly (no CORS headers on the router),
so the little Flask app does the login and parsing and hands clean JSON to the page.

---

## Quick start (see it in 30 seconds — no router needed)

```bash
pip install -r requirements.txt
DEMO=1 python app.py
```

Open http://127.0.0.1:5000 — you'll see the dashboard populated with sample data.
On Windows PowerShell, use `$env:DEMO=1; python app.py`.

## Point it at your real router

1. Copy the config and add your password:
   ```bash
   cp config.example.json config.json
   ```
   Edit `config.json` — set `router_url` (likely `http://192.168.1.1`) and your
   admin `password`.

2. Find your router's login method and page paths (one-time — see below).

3. Run it:
   ```bash
   python app.py
   ```
   Open http://127.0.0.1:5000.

---

## Finding your router's login + pages

Every firmware names things slightly differently. Two ways to get the details:

### Option A — let the helper probe (try this first)
With your password in `config.json`:
```bash
python discover.py
```
It logs in and tests a list of common status-page paths, printing which ones
return a readable table. Copy the `OK` paths into the `pages` list of `config.json`.

### Option B — capture it yourself with DevTools (always works)
1. In Chrome, open `192.168.1.1` and press **F12** → **Network** tab.
2. **For the login:** log out, then log in while recording. Find the request that
   fires on submit (often a POST). Note its **path**, and the **form field names**
   for username/password. Put those into `auth.login_path`,
   `auth.username_field`, `auth.password_field` in `config.json`.
   - If logging in pops a browser username/password box instead of a web form,
     set `"method": "basic"`.
   - If the page runs JavaScript that scrambles the password before sending,
     set `"base64_password": true` (covers the common case); if it's something
     fancier, tell me what you see in the request and I'll adapt the client.
3. **For each status page:** click a tab (Device Info, WAN, etc.) and watch which
   document/request loads in the Network tab. That path goes in `pages`.

The parser is generic: any page that lays out data as two-column
`label | value` rows (like the Device Info screen) is read automatically, so you
don't need to name individual fields — just the page path.

---

## config.json reference

| Field | Meaning |
|---|---|
| `router_url` | Base URL of the router, e.g. `http://192.168.1.1` |
| `auth.method` | `form` (web login form), `basic` (browser auth box), or `none` |
| `auth.username` / `auth.password` | Your admin credentials |
| `auth.login_path` | Path the login form POSTs to |
| `auth.username_field` / `auth.password_field` | Form field names from DevTools |
| `auth.base64_password` | `true` if the password is base64-encoded before sending |
| `auth.extra_fields` | Any extra hidden form fields the login needs |
| `pages[]` | List of `{name, path}` status pages to read; add `"type":"clients"` for the DHCP/client table |

---

## Notes & good habits

- `config.json` holds your router password — it's listed in `.gitignore` so you
  don't commit it. Keep it that way.
- The dashboard binds to `127.0.0.1` only, so it's reachable just from your own
  machine, not the wider network.
- Data is cached for 5 seconds server-side so polling doesn't hammer the router.
- This reads status pages only — it doesn't change any router settings.

## If something doesn't line up

These ONTs vary a lot. If `discover.py` finds nothing, or login won't take, copy
the exact request you see in DevTools (path, method, form fields) and I can adjust
`router_client.py` to match your firmware precisely.

---

## Publishing to GitHub

`config.json` (your router password) and `debug_*.html` (your IP/serial) are
git-ignored and must never be committed. Verify before your first push with
`git status` — you should NOT see `config.json` in the list.

```bash
git init
git add .
git status                      # confirm config.json is NOT listed
git commit -m "Netlink ONT dashboard"
git branch -M main
git remote add origin https://github.com/<you>/netlink-dashboard.git
git push -u origin main
```

Anyone who clones the repo runs `cp config.example.json config.json`, adds their
own password, and they're set.

## Running it 24/7

This must run on a machine **on the same LAN as the router** — it talks to
`192.168.1.1` directly, which only exists inside your network. A cloud host
cannot reach it. Good options: a Raspberry Pi, an always-on mini-PC, or any
home server. To keep it running after reboot, wrap `python app.py` in a
systemd service (Linux) or Task Scheduler (Windows). To view it from outside
your home, add a tunnel (Tailscale or Cloudflare Tunnel) on that same device —
but the app itself still runs at home.
