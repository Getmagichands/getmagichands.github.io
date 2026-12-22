"""Magic Hands nightly setup robot (Dec 21 2026).
Acts like a brand-new user: makes an account on the real sign-in page, sets up a real computer, sends it a job, then
breaks things on purpose. Runs on GitHub's free machines, never on a customer's computer.
Limits: one run a night, and each computer stops itself after MAX_CALLS requests to Magic Hands.
Its accounts end in @magichands.invalid, which analytics and emails already leave out."""
import base64, ctypes, hashlib, json, os, platform, re, secrets, shutil, subprocess, sys, threading, time
import http.server, urllib.error, urllib.parse, urllib.request

SITE = "https://getmagichands.github.io"
MCP = "https://magic-hands-public-mcp.vercel.app"
SIGNIN = "https://apkfpnjonodbssujjtdn.supabase.co/auth/v1"
CLIENT = os.environ.get("ROBOT_CLIENT", "")          # the robot's own public sign-in id (no secret)
BACK = "http://127.0.0.1:47865/cb"
MAX_CALLS = int(os.environ.get("ROBOT_MAX_CALLS", "150"))
WIN = os.name == "nt"
calls, results, devices = 0, [], []


class Limit(Exception):
    pass


def count(n=1):
    global calls
    calls += n
    if calls > MAX_CALLS:
        raise Limit(f"stopped at the limit of {MAX_CALLS} requests")


def check(name, ok, detail=""):
    results.append({"name": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok or not detail else f"  [{str(detail)[:300]}]"), flush=True)
    return bool(ok)


def web(method, url, body=None, headers=None, form=False, timeout=40, redirect=True):
    count()
    h = {"user-agent": "MagicHandsRobot/1.0", **(headers or {})}
    data = None
    if body is not None:
        data = urllib.parse.urlencode(body).encode() if form else json.dumps(body).encode()
        h.setdefault("content-type", "application/x-www-form-urlencoded" if form else "application/json")
    opener = urllib.request.build_opener() if redirect else urllib.request.build_opener(NoRedirect)
    try:
        r = opener.open(urllib.request.Request(url, data=data, headers=h, method=method), timeout=timeout)
        return r.status, dict(r.headers), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode("utf-8", "replace")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


def fresh():
    who = f"qa-robot-{time.strftime('%Y%m%d')}-{platform.system().lower()}-{secrets.token_hex(3)}@magichands.invalid"
    ver = secrets.token_urlsafe(48)
    return who, secrets.token_urlsafe(18), ver, base64.urlsafe_b64encode(hashlib.sha256(ver.encode()).digest()).decode().rstrip("=")


class User:
    """One signed-in fake user talking to Magic Hands the way an AI app does."""

    def __init__(self, token):
        self.token, self.n = token, 0

    def tool(self, name, /, **args):
        self.n += 1
        s, _, t = web("POST", MCP + "/mcp", {"jsonrpc": "2.0", "id": self.n, "method": "tools/call", "params": {"name": name, "arguments": args}},
                      {"authorization": "Bearer " + self.token, "accept": "application/json, text/event-stream"})
        if t.lstrip().startswith(("event:", "data:")):
            t = [x[5:].strip() for x in t.splitlines() if x.startswith("data:")][-1]
        try:
            r = json.loads(t).get("result") or {}
        except ValueError:
            return {"_error": f"http {s}: {t[:200]}"}
        if r.get("structuredContent"):
            return {**r["structuredContent"], "_images": [c for c in r.get("content", []) if c.get("type") == "image"]}
        for c in reversed(r.get("content", [])):
            if c.get("type") == "text":
                i = c["text"].find("{")
                try:
                    return json.loads(c["text"][i:])
                except ValueError:
                    pass
        return {"_error": json.dumps(r)[:300] or f"http {s}"}

    def code(self, plat, name):
        r = self.tool("create_pairing_code", name=name, platform=plat)
        if r.get("device_id"):
            devices.append((self, r["device_id"]))
        return r

    def online(self, did, secs=45):
        end = time.time() + secs
        while time.time() < end:
            for d in self.tool("list_devices").get("devices", []):
                if (d.get("id") or d.get("device_id")) == did and (d.get("online_now") or d.get("status") == "online"):
                    return True
            time.sleep(4)
        return False

    def job(self, did, label, screen=True, must_screen=True):
        word = "robot-" + secrets.token_hex(3)
        r = self.tool("run_command", device_id=did, command="echo " + word, timeout_seconds=30)
        if r.get("status") in ("queued", "pending", "running") and (r.get("command_id") or r.get("id")):
            time.sleep(6)
            r = self.tool("command_status", command_id=r.get("command_id") or r["id"])
        check(f"{label}: runs a command", word in json.dumps(r), json.dumps(r)[:300])
        if not screen:
            return
        r = self.tool("execute_gui_actions", device_id=did, actions=[{"type": "screenshot"}])
        ok = '"ok": true' in json.dumps(r) or bool(r.get("_images"))
        if must_screen:
            check(f"{label}: takes a screenshot", ok, json.dumps(r)[:300])
        else:
            print("      screenshot:", "worked" if ok else "needs the permission a real person gives, not counted")


# ------------------------------------------------------------------ sign-in, the way ChatGPT users do it
def chatgpt_signup(browser, ua=None):
    """Create account -> approve -> back to the AI, on the real page. Returns (user, setup page, tracker names)."""
    who, pw, ver, chal = fresh()
    got, hits = {}, []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if "code" in q or "error" in q:
                got.update({k: v[0] for k, v in q.items()})
            self.send_response(200); self.send_header("content-type", "text/html"); self.end_headers(); self.wfile.write(b"back in the AI app")

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 47865), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    cx = browser.new_context(**({"user_agent": ua} if ua else {}), viewport={"width": 1100, "height": 800}, accept_downloads=True)
    try:
        cx.grant_permissions(["clipboard-read", "clipboard-write"], origin="https://magic-hands.sparks-prime-jk.workers.dev")
    except Exception:
        pass
    quiet(cx, hits)
    pg = cx.new_page()
    url = SIGNIN + "/oauth/authorize?" + urllib.parse.urlencode({"response_type": "code", "client_id": CLIENT, "redirect_uri": BACK, "code_challenge": chal, "code_challenge_method": "S256", "state": "robot", "scope": "openid email"})
    try:
        pg.goto(url, wait_until="domcontentloaded", timeout=45000)
        pg.wait_for_selector("#email", state="visible", timeout=25000)
        body = pg.inner_text("body")
        check("sign-in page: opens on Create account, no price", "create account" in body.lower() and "$" not in body, body[:200])
        pg.fill("#email", who); pg.fill("#pw", pw); pg.check("#age"); pg.click("#go")
        ap = pg.locator("button:visible, a.button:visible").filter(has_text=re.compile(r"download magic hands|connect|allow|approve", re.I)).first
        ap.wait_for(timeout=30000)
        check("sign-in page: account made in one step", True)
        setup = None
        try:
            with cx.expect_page(timeout=15000) as np:
                ap.click()
            setup = np.value
        except Exception:
            pass
        end = time.time() + 30
        while "code" not in got and time.time() < end:
            pg.wait_for_timeout(300)
        if not check("sign-in page: sends the person back to their AI", "code" in got, got or pg.inner_text("body")[:200]):
            return None, setup, hits, cx
        s, _, t = web("POST", SIGNIN + "/oauth/token", {"grant_type": "authorization_code", "code": got["code"], "redirect_uri": BACK, "client_id": CLIENT, "code_verifier": ver}, form=True)
        tok = json.loads(t).get("access_token") if s == 200 else None
        check("sign-in page: the AI gets access", tok, t)
        return (User(tok) if tok else None), setup, hits, cx
    except Exception as e:
        check("sign-in page works from start to finish", False, f"{type(e).__name__}: {str(e)[:220]} | page says: {safe_text(pg)}")
        return None, None, hits, cx
    finally:
        srv.shutdown(); srv.server_close()


def safe_text(pg):
    try:
        return " ".join(pg.inner_text("body").split())[:200]
    except Exception:
        return "?"


def quiet(cx, hits):
    """The page's trackers are checked here but not sent on, so the robot never shows up in the visitor numbers."""
    def h(route):
        try:
            hits.append(json.loads(route.request.post_data or "{}").get("e"))
        except Exception:
            pass
        route.fulfill(status=204, body="", headers={"access-control-allow-origin": "*", "access-control-allow-headers": "*"})
    cx.route("**/api/hit", h)
    cx.on("request", lambda r: count() if "/api/go" in r.url else None)


# ------------------------------------------------------------------ sign-in, the way Grok, Muse and Claude users do it
def other_ai_signup():
    who, pw, ver, chal = fresh()
    s, _, t = web("POST", MCP + "/register", {"redirect_uris": [BACK], "client_name": "Magic Hands nightly robot"})
    cid = json.loads(t).get("client_id") if s == 201 else None
    if not check("other AIs: can register", cid, t):
        return None
    p = {"response_type": "code", "client_id": cid, "redirect_uri": BACK, "state": "robot", "code_challenge": chal, "code_challenge_method": "S256"}
    s, _, t = web("GET", MCP + "/authorize?" + urllib.parse.urlencode(p))
    check("other AIs: sign-in page opens", s == 200 and "Create account" in t, f"http {s}")
    s, h, t = web("POST", MCP + "/authorize", {**p, "email": who, "password": pw, "age18": "on", "mode": "signup"}, form=True, redirect=False)
    loc = {k.lower(): v for k, v in h.items()}.get("location", "")
    code = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query).get("code", [""])[0]
    if not check("other AIs: account made", code, f"http {s} {loc[:80]}"):
        return None
    s, _, t = web("POST", MCP + "/token", {"grant_type": "authorization_code", "code": code, "redirect_uri": BACK, "client_id": cid, "code_verifier": ver}, form=True)
    tok = json.loads(t).get("access_token") if s == 200 else None
    check("other AIs: get access", tok, t)
    return User(tok) if tok else None


# ------------------------------------------------------------------ Windows
def ps(cmd, timeout=90):
    r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=timeout)
    return (r.stdout + r.stderr).strip()


INET = r"HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings"


class Windows:
    def __init__(self, msix):
        self.dir = os.path.abspath("app"); shutil.rmtree(self.dir, ignore_errors=True); shutil.unpack_archive(msix, self.dir, "zip")
        self.exe = os.path.join(self.dir, "MagicHands.exe"); self.version = re.search(r'\bVersion="([\d.]+)"', open(os.path.join(self.dir, "AppxManifest.xml"), encoding="utf-8").read().split("<Identity", 1)[1]).group(1)
        ps(r"New-Item -Force 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock' | Out-Null; Set-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock' AllowDevelopmentWithoutDevLicense 1; Set-NetFirewallProfile -All -Enabled True")
        for f in ("AppxSignature.p7x", "AppxBlockMap.xml", "[Content_Types].xml"):
            if os.path.exists(os.path.join(self.dir, f)): os.remove(os.path.join(self.dir, f))
        self.err = ps(f"Add-AppxPackage -Register '{self.dir}\\AppxManifest.xml' -ErrorAction Stop")
        self.app = ps("(Get-AppxPackage *MagicHands*).PackageFamilyName").strip()
        self.id = re.search(r'<Application\s[^>]*Id="([^"]+)"', open(os.path.join(self.dir, "AppxManifest.xml"), encoding="utf-8").read()).group(1)

    def open(self):  # the Store's Open button
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{self.app}!{self.id}"]) if self.app else subprocess.Popen([self.exe])

    def link(self, url):  # what the page's Connect button does
        os.startfile(url)

    def box(self, title, secs):
        u = ctypes.windll.user32; end = time.time() + secs
        while time.time() < end:
            h = u.FindWindowW("#32770", title)
            if h: return h
            time.sleep(0.2)
        return 0

    def press(self, h, button):  # 1 OK, 2 Cancel, 6 Yes
        ctypes.windll.user32.PostMessageW(h, 0x111, button, 0)

    def reset(self):
        ps("Get-Process MagicHands -ErrorAction SilentlyContinue | Stop-Process -Force; Start-Sleep 1; "
           "Remove-Item \"$env:LOCALAPPDATA\\MagicHandsStore\" -Recurse -Force -ErrorAction SilentlyContinue; "
           "Get-ChildItem \"$env:LOCALAPPDATA\\Packages\" -Filter '*MagicHands*' -ErrorAction SilentlyContinue | ForEach-Object { Remove-Item \"$($_.FullName)\\LocalCache\\Local\\MagicHandsStore\" -Recurse -Force -ErrorAction SilentlyContinue }")

    def block(self, on):
        ps("Remove-NetFirewallRule -DisplayName mhrobot -ErrorAction SilentlyContinue" + (f"; New-NetFirewallRule -DisplayName mhrobot -Direction Outbound -Program '{self.exe}' -Action Block | Out-Null" if on else ""))

    def vpn(self, on):
        ps(f"Set-ItemProperty '{INET}' ProxyServer '127.0.0.1:7890'; Set-ItemProperty '{INET}' ProxyEnable {1 if on else 0}")
        w = ctypes.windll.wininet; w.InternetSetOptionW(0, 39, 0, 0); w.InternetSetOptionW(0, 37, 0, 0)

    def shot(self, name):
        try:
            from PIL import ImageGrab
            os.makedirs("shots", exist_ok=True); ImageGrab.grab().save(f"shots/{name}.png")
        except Exception:
            pass


def yes(w, label):
    h = w.box("Magic Hands", 25)
    if check(f"{label}: the app asks to connect", h): time.sleep(0.8); w.press(h, 6)
    return bool(h)


def windows(browser):
    w = Windows(os.environ.get("ROBOT_APP", "MagicHands.msix"))
    print(f"app {w.version}, installed as a real Windows app: {bool(w.app)} {w.err[:200]}")
    try:
        s, _, t = web("GET", "https://displaycatalog.mp.microsoft.com/v7.0/products/9NRWZF44XCLV?market=US&languages=en-us")
        live = max(re.findall(r"MagicHands_([\d.]+)_", t), key=lambda v: [int(x) for x in v.split(".")])
        check(f"the robot tests the same app version the Store has ({live})", [int(x) for x in w.version.split(".")] >= [int(x) for x in live.split(".")], f"robot has {w.version}")
    except Exception as e:
        print("      could not read the Store version:", e)
    subprocess.Popen([sys.executable, "testproxy.py"], creationflags=0x08000000)
    user, setup, hits, cx = chatgpt_signup(browser)
    if not user: return
    # 1. an ordinary person on an ordinary PC
    n = "normal PC"
    if check(f"{n}: the setup page opens by itself", setup):
        try:
            setup.wait_for_selector("#store", state="visible", timeout=25000)
            check(f"{n}: page shows only the Store button", setup.is_visible("#sbtn") and not setup.is_visible("#sfail"))
            setup.bring_to_front(); setup.click("#sbtn"); time.sleep(2)
            clip = ps("Get-Clipboard"); check(f"{n}: the button hands the setup link to the app", clip.startswith("magichands:pair?code="), "clipboard: " + clip[:30])
            w.open()
            if yes(w, n):
                try: setup.wait_for_selector("#ready", state="visible", timeout=40000); ok = True
                except Exception: ok = False
                w.shot("normal"); check(f"{n}: page says connected", ok, safe_text(setup))
                ds = [d for d in user.tool("list_devices").get("devices", []) if d.get("status") != "pairing"]
                if check(f"{n}: shows up online", ds): devices.append((user, ds[0].get("id") or ds[0].get("device_id"))); user.job(devices[-1][1], n)
            check(f"{n}: every step is tracked", {"consent_signup_ok", "setup_store_shown", "setup_store_click"} <= set(hits), sorted(set(map(str, hits))))
        except Limit: raise
        except Exception as e: check(f"{n}: finishes setup", False, f"{type(e).__name__}: {e}")
    # 2. the network blocks the app, but a VPN is on. They also closed the page and opened the link again
    n = "VPN on, app blocked"; w.reset()
    r = user.code("windows", "Robot VPN"); link = pairing(r.get("setup_code"), "windows"); again = pairing(r.get("setup_code"), "windows")
    check("page opened twice: the link still works", link and again)
    w.block(True); w.vpn(True); w.link("magichands:pair?code=" + again)
    h = w.box("Magic Hands", 40); w.shot("vpn"); ok = user.online(r.get("device_id"), 30); check(f"{n}: connects anyway", ok)
    if h: w.press(h, 1)
    if ok: user.job(r["device_id"], n, screen=False)
    # 3. blocked with no VPN: a clear message, then it finishes by itself when the VPN comes on
    n = "blocked, no VPN"; w.reset(); w.vpn(False)
    r = user.code("windows", "Robot blocked"); w.link("magichands:pair?code=" + (pairing(r.get("setup_code"), "windows") or "x"))
    h = w.box("Magic Hands - still connecting", 30); w.shot("blocked"); check(f"{n}: says so in plain words", h)
    w.vpn(True); check(f"{n}: finishes by itself when the VPN comes on", user.online(r.get("device_id"), 40))
    w.block(False); w.vpn(False)
    used = pairing(r.get("setup_code"), "windows"); check("old link: a used link can't be used again", not used)
    # 4. the Store doesn't work: the direct download must appear and connect
    n = "Store broken"; w.reset(); ps("Get-AppxPackage *MagicHands* | Remove-AppxPackage")
    r = user.code("windows", "Robot no Store")
    try:
        pg = cx.new_page(); pg.goto(r["setup_link"], wait_until="domcontentloaded"); pg.wait_for_selector("#store", state="visible", timeout=25000)
        pg.click("#sbtn"); time.sleep(1); pg.evaluate("document.getElementById('connfall').hidden=false"); pg.click("#plink")
        try: pg.wait_for_selector("#sfail", state="visible", timeout=30000); ok = True
        except Exception: ok = False
        if check(f"{n}: the direct download shows up", ok):
            with pg.expect_download(timeout=90000) as d: pg.click("#sdl")
            f = os.path.abspath(d.value.suggested_filename); d.value.save_as(f); count()
            check(f"{n}: the file downloads", os.path.getsize(f) > 1_000_000 and f.endswith(".exe"), f)
            subprocess.Popen([f]); check(f"{n}: the direct app connects", user.online(r["device_id"], 60)); w.shot("direct")
            user.job(r["device_id"], n, screen=False)
    except Limit: raise
    except Exception as e: check(f"{n}: finishes setup", False, f"{type(e).__name__}: {e}")


def pairing(short, plat):
    s, _, t = web("POST", MCP + "/api/go", {"code": short, "os": plat})
    m = re.search(r"pairing_code=([A-Za-z0-9_-]{20,})", t) or re.search(r"bash -s -- ([A-Za-z0-9_-]{20,})", t)
    if m: print(f"::add-mask::{m.group(1)}")
    return m.group(1) if m and s == 200 else None


# ------------------------------------------------------------------ Mac and Linux
def unix(browser, plat):
    n = "Mac" if plat == "macos" else "Linux"
    user = other_ai_signup()
    if not user: return
    r = user.code(plat, "Robot " + n)
    cx = browser.new_context(); hits = []; quiet(cx, hits); pg = cx.new_page()
    try:
        pg.goto(r["setup_link"], wait_until="domcontentloaded", timeout=45000); pg.wait_for_selector("#cmdtext", state="visible", timeout=25000)
        cmd = pg.inner_text("#cmdtext").strip()
    except Exception as e:
        check(f"{n}: setup page shows the one line to paste", False, f"{e} | {safe_text(pg)}"); return
    print("::add-mask::" + cmd.split()[-1])
    check(f"{n}: setup page shows the one line to paste", cmd.startswith("curl -fsSL https://getmagichands.github.io/install.sh | bash -s -- "), cmd[:70])
    env = {**os.environ}
    if plat == "linux":
        # a fresh Linux PC without the two tools: must say exactly what to install, and must not use up the link
        slim = os.path.abspath("slimbin"); os.makedirs(slim, exist_ok=True)
        for t in ("bash", "uname", "curl", "python3", "mkdir", "cat"):
            if shutil.which(t) and not os.path.exists(f"{slim}/{t}"): os.symlink(shutil.which(t), f"{slim}/{t}")
        o = subprocess.run(["bash", "-c", cmd], env={**env, "PATH": slim}, capture_output=True, text=True, timeout=60); count()
        check("Linux missing tools: says exactly what to install", "sudo apt install" in o.stdout and "xdotool" in o.stdout, o.stdout + o.stderr)
    o = subprocess.run(["bash", "-c", cmd], env=env, capture_output=True, text=True, timeout=300); count(3)
    check(f"{n}: the line installs it", o.returncode == 0, (o.stdout + o.stderr)[-300:])
    if check(f"{n}: comes online", user.online(r["device_id"], 60), (o.stdout + o.stderr)[-200:]):
        try: pg.wait_for_selector("#ready", state="visible", timeout=30000); ok = True
        except Exception: ok = False
        check(f"{n}: page says connected", ok, safe_text(pg)); user.job(r["device_id"], n, must_screen=plat == "linux")
    o = subprocess.run(["bash", "-c", cmd], env=env, capture_output=True, text=True, timeout=300); count(2)
    check(f"{n}: pasting the used line again fails with a message, not silence", o.returncode != 0 and (o.stdout + o.stderr).strip(), (o.stdout + o.stderr)[-200:])


def main():
    start = time.time(); only = sys.argv[1] if len(sys.argv) > 1 else ""
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            if WIN: b = p.chromium.launch(channel="msedge", headless=False)
            else: b = p.chromium.launch(headless=True, **({"executable_path": os.environ["ROBOT_BROWSER"]} if os.environ.get("ROBOT_BROWSER") else {}))
            if only == "signin":
                u, setup, hits, cx = chatgpt_signup(b, "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"); print("setup page:", setup and setup.url.split("?")[0], "| trackers:", hits); print(u and json.dumps(u.tool("list_devices"))[:200])
            elif WIN: windows(b)
            else: unix(b, "macos" if sys.platform == "darwin" else "linux")
            for u, d in {d: (u, d) for u, d in devices}.values():  # leave nothing behind
                try: u.tool("revoke_device", device_id=d)
                except Limit: break
            b.close()
    except Limit as e:
        check("stayed inside its limit", False, e)
    except Exception as e:
        check("the robot ran to the end", False, f"{type(e).__name__}: {e}")
    bad = [r for r in results if not r["ok"]]
    line = f"{len(results) - len(bad)} of {len(results)} checks passed, {calls} requests used of {MAX_CALLS}, {round(time.time() - start)} seconds"
    print(("ALL PASSED: " if not bad else f"{len(bad)} FAILED: ") + line)
    json.dump({"os": platform.system(), "summary": line, "calls": calls, "results": results}, open("result.json", "w"), indent=1)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(f"## {platform.system()}: {line}\n\n" + "\n".join(("- ✅ " if r["ok"] else "- ❌ **") + r["name"] + ("" if r["ok"] else f"** {r['detail']}") for r in results) + "\n")
    for r in bad: print(f"::error::{r['name']}: {r['detail'][:200]}")
    sys.exit(1 if bad or not results else 0)


main()
