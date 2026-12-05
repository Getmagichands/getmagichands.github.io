"""Magic Hands phone app test on a real Android phone running in GitHub's cloud.

Makes a throwaway test account, connects the phone through the real setup link, then has the
"AI" use the phone the same way ChatGPT or Claude would. No secrets are needed.
"""
import base64, hashlib, json, os, re, secrets, subprocess, sys, time, urllib.parse, urllib.request

API_LEVEL = int(sys.argv[1]) if len(sys.argv) > 1 else 0
CFG = json.load(open(os.path.join(os.path.dirname(__file__), "config.json")))
PUB = "https://magic-hands-public-mcp.vercel.app"
PKG = "com.getmagichands.phone"
results, failed = [], False


def req(url, data=None, headers=None, form=False, follow=True):
    h = {"user-agent": "MagicHandsCI/1.0"}
    h.update(headers or {})
    body = None
    if data is not None:
        body = urllib.parse.urlencode(data).encode() if form else json.dumps(data).encode()
        h["content-type"] = "application/x-www-form-urlencoded" if form else "application/json"
    r = urllib.request.Request(url, data=body, headers=h, method="POST" if data is not None else "GET")

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    opener = urllib.request.build_opener() if follow else urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(r, timeout=90) as resp:
            return resp.status, resp.headers, resp.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read().decode(errors="replace")


def check(name, ok, detail=""):
    global failed
    results.append(("PASS" if ok else "FAIL") + "  " + name + ("  -- " + str(detail)[:400] if detail else ""))
    print(results[-1], flush=True)
    if not ok:
        failed = True


def info(name, detail=""):
    results.append("INFO  " + name + ("  -- " + str(detail)[:400] if detail else ""))
    print(results[-1], flush=True)


def adb(*a, timeout=60):
    p = subprocess.run(["adb"] + list(a), capture_output=True, text=True, timeout=timeout)
    return (p.stdout + p.stderr).strip()


def mask(v):
    print("::add-mask::" + v, flush=True)


# 1) throwaway test account through the real sign-in
_, _, t = req(PUB + "/register", {"redirect_uris": ["https://example.com/cb"], "client_name": "ci"})
cid = json.loads(t)["client_id"]
ver = secrets.token_urlsafe(40)
chal = base64.urlsafe_b64encode(hashlib.sha256(ver.encode()).digest()).decode().rstrip("=")
email = "qa-phone-ci%s@magichands.invalid" % secrets.token_hex(3)
pw = "QaTest-" + secrets.token_hex(6)
mask(pw)
st, hd, _ = req(PUB + "/authorize", {"client_id": cid, "redirect_uri": "https://example.com/cb", "code_challenge": chal,
                                     "code_challenge_method": "S256", "email": email, "password": pw, "age18": "on", "mode": "signup"},
                form=True, follow=False)
code = urllib.parse.parse_qs(urllib.parse.urlparse(hd.get("location", "")).query).get("code", [""])[0]
_, _, t = req(PUB + "/token", {"grant_type": "authorization_code", "code": code, "client_id": cid,
                               "redirect_uri": "https://example.com/cb", "code_verifier": ver}, form=True)
AT = json.loads(t).get("access_token", "")
mask(AT)
check("test account sign-in", bool(AT))


def mcp(name, args):
    _, _, t = req(PUB + "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}},
                  {"authorization": "Bearer " + AT, "accept": "application/json, text/event-stream"})
    return json.loads(t)["result"]


def act(actions, wait=25):
    t0 = time.time()
    r = mcp("execute_gui_actions", {"device_id": dev_id, "actions": actions, "wait_seconds": wait, "task": "phone app test"})
    sc = r.get("structuredContent", {})
    return r, sc, time.time() - t0


def screen_text(sc):
    for s in (sc.get("result") or {}).get("steps", []):
        if s.get("type") == "read_screen":
            return str(s.get("result", ""))
    return ""


# 2) install the app and give it the accessibility switch (a person flips this by hand)
print(adb("install", "-r", "-g", os.path.join(os.environ["RUNNER_TEMP"], "app.apk"), timeout=180), flush=True)
check("app installs", PKG in adb("shell", "pm", "list", "packages", PKG))
adb("shell", "settings", "put", "secure", "enabled_accessibility_services", PKG + "/" + PKG + ".PhoneAccessibilityService")
adb("shell", "settings", "put", "secure", "accessibility_enabled", "1")
adb("shell", "dumpsys", "deviceidle", "whitelist", "+" + PKG)
time.sleep(3)

# 3) the AI makes a phone setup link; the phone opens it (this is what tapping the link does)
r = mcp("create_pairing_code", {"name": "CI Android %d" % API_LEVEL, "platform": "android"})
sc = r["structuredContent"]
dev_id = sc["device_id"]
link = sc.get("setup_link", "")
check("phone setup link made", "/phone?code=" in link, link.split("?")[0])
short = sc["setup_code"].replace("-", "")


def tap_text_ui(label, timeout=20):
    t0 = time.time()
    while time.time() - t0 < timeout:
        d = adb("exec-out", "uiautomator", "dump", "/dev/tty", timeout=30)
        m = re.search(r'(?:text|content-desc)="%s"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"' % re.escape(label), d)
        if m:
            adb("shell", "input", "tap", str((int(m.group(1)) + int(m.group(3))) // 2), str((int(m.group(2)) + int(m.group(4))) // 2))
            return True
        time.sleep(2)
    return False


# The real one-button path: open the setup page in Chrome, tap Download (the page copies the code),
# then open the app the way the installer's "Open" button does. The app should connect by itself.
adb("shell", "am", "set-debug-app", "--persistent", "com.android.chrome")
adb("shell", "sh", "-c", "'echo \"chrome --disable-fre --no-default-browser-check --no-first-run\" > /data/local/tmp/chrome-command-line'")
adb("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", link, "com.android.chrome")
time.sleep(8)
for b in ["Accept & continue", "No thanks", "No Thanks", "Use without an account", "Got it"]:
    tap_text_ui(b, timeout=2)
time.sleep(2)
tapped = tap_text_ui("Download Magic Hands", timeout=25)
info("tapped Download on the phone page in Chrome", tapped)
time.sleep(3)
for b in ["Download anyway", "Cancel"]:
    tap_text_ui(b, timeout=2)
adb("shell", "am", "start", "-n", PKG + "/.MainActivity")


def wait_online(sec):
    t0 = time.time()
    while time.time() - t0 < sec:
        devs = mcp("list_devices", {})["structuredContent"]["devices"]
        mine = [d for d in devs if d["id"] == dev_id]
        if mine and mine[0]["status"] == "online":
            return True
        time.sleep(3)
    return False


clip_ok = wait_online(20)
how = "connected by itself (copied code)"
if not clip_ok:
    yes = tap_text_ui("Yes, connect", timeout=15)
    info("app asked 'Connect this phone?'", yes)
    clip_ok = yes and wait_online(30)
    how = "one tap on 'Yes, connect'"
check("one-button setup: tap Download, open the app -> " + how, clip_ok)
if not clip_ok:
    adb("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", "magichands://pair?code=" + short)

online = False
t0 = time.time()
while time.time() - t0 < 120:
    devs = mcp("list_devices", {})["structuredContent"]["devices"]
    mine = [d for d in devs if d["id"] == dev_id]
    if mine and mine[0]["online_now"] and mine[0]["status"] == "online":
        online = True
        break
    time.sleep(3)
check("phone connects and shows online (%.0fs)" % (time.time() - t0), online, json.dumps(mine[0] if mine else {})[:300])
caps = mine[0].get("capabilities", {}) if mine else {}
check("reports phone app " + CFG["expect_version"], CFG["expect_version"] in json.dumps(caps), caps.get("agent"))
time.sleep(4)

# 4) the AI uses the phone
r, sc, dt = act([{"type": "home"}, {"type": "read_screen"}])
txt = screen_text(sc)
check("home + read the screen (%.1fs)" % dt, sc.get("status") == "done" and "app:" in txt, (sc.get("error_text") or txt)[:300])
times = [dt]

r, sc, dt = act([{"type": "open_app", "app": "Settings"}, {"type": "sleep", "seconds": 1.5}, {"type": "read_screen"}])
txt = screen_text(sc)
check("open the Settings app (%.1fs)" % dt, sc.get("status") == "done" and "settings" in txt.lower(), (sc.get("error_text") or txt)[:400])
times.append(dt)

r, sc, dt = act([{"type": "scroll", "direction": "down"}, {"type": "read_screen"}])
txt2 = screen_text(sc)
check("scroll (%.1fs)" % dt, sc.get("status") == "done" and txt2 != txt, (sc.get("error_text") or "")[:200])
times.append(dt)

target = next((w for w in ["Display", "Battery", "Sound", "Storage", "Apps", "Accessibility"] if w in txt2), None)
if target:
    r, sc, dt = act([{"type": "tap_text", "text": target}, {"type": "sleep", "seconds": 1}, {"type": "read_screen"}])
    txt3 = screen_text(sc)
    check("tap a button by its words: %s (%.1fs)" % (target, dt), sc.get("status") == "done" and txt3 != txt2, (sc.get("error_text") or txt3)[:300])
    times.append(dt)
else:
    check("found a Settings item to tap", False, txt2[:300])

r, sc, dt = act([{"type": "back"}, {"type": "read_screen"}])
back_txt = screen_text(sc)
lines = [l for l in back_txt.split("-- status bar")[0].splitlines() if re.match(r"\[\d+,(\d{3,})\] ", l)]
check("back button (%.1fs)" % dt, sc.get("status") == "done", (sc.get("error_text") or "")[:200])

# tap by position, using a spot read from the screen
pick = next((l for l in lines if any(w in l for w in ["Display", "Battery", "Sound", "Storage", "Apps", "Network"])), None)
if pick:
    m = re.match(r"\[(\d+),(\d+)\] (.*)", pick)
    r, sc, dt = act([{"type": "tap", "x": int(m.group(1)), "y": int(m.group(2))}, {"type": "sleep", "seconds": 1}, {"type": "read_screen"}])
    after = screen_text(sc)
    check("tap at a position: %s (%.1fs)" % (m.group(3)[:30], dt), sc.get("status") == "done" and after != back_txt, (sc.get("error_text") or after)[:300])
    times.append(dt)
    act([{"type": "back"}])
else:
    info("no item to tap by position", "\n".join(lines[:15]))

# typing: the Settings search box
r, sc, dt = act([{"type": "home"}, {"type": "open_app", "app": "Settings"}, {"type": "sleep", "seconds": 1}, {"type": "read_screen"}])
s1 = screen_text(sc)
srch = next((l for l in s1.splitlines() if "search" in l.lower()), None)
if srch:
    m = re.match(r"\[(\d+),(\d+)\]", srch)
    r, sc, dt = act([{"type": "tap", "x": int(m.group(1)), "y": int(m.group(2))}, {"type": "sleep", "seconds": 1.5},
                     {"type": "type", "text": "battery"}, {"type": "sleep", "seconds": 1.5}, {"type": "read_screen"}])
    s2 = screen_text(sc)
    check("type into a text box (%.1fs)" % dt, sc.get("status") == "done" and "battery" in s2.lower(), (sc.get("error_text") or s2)[:300])
else:
    info("Settings had no search box on this Android version", s1[:200])

# screenshot (Android 11+)
r, sc, dt = act([{"type": "home"}, {"type": "screenshot"}])
imgs = [c for c in r.get("content", []) if c.get("type") == "image"]
check("screenshot comes back as a picture (%.1fs)" % dt, len(imgs) == 1 and len(imgs[0].get("data", "")) > 5000,
      (sc.get("error_text") or "") + " images=%d" % len(imgs))

# swipe by coordinates
r, sc, dt = act([{"type": "swipe", "x": 360, "y": 1100, "x2": 360, "y2": 400, "duration_ms": 300}, {"type": "sleep", "seconds": 1}, {"type": "home"}])
check("swipe (%.1fs)" % dt, sc.get("status") == "done", (sc.get("error_text") or "")[:200])

# open a website
r, sc, dt = act([{"type": "open_url", "url": "https://example.com"}, {"type": "sleep", "seconds": 4}, {"type": "read_screen"}])
info("open a website (%.1fs)" % dt, screen_text(sc)[:300] or sc.get("error_text"))
act([{"type": "home"}])

# safety: phone-only steps are rejected for computers, and computer-only steps for phones
r = mcp("execute_gui_actions", {"device_id": dev_id, "actions": [{"type": "launch_missiles"}]})
check("unknown steps are refused", r.get("isError") is True or "unsupported" in json.dumps(r))

avg = sum(times) / len(times)
check("snappy: average round trip %.1fs (goal under 4s)" % avg, avg < 4.0, ", ".join("%.1f" % x for x in times))

# 5) stays connected while idle, then answers right away
print("waiting 100s idle to confirm the connection stays up...", flush=True)
time.sleep(100)
devs = mcp("list_devices", {})["structuredContent"]["devices"]
mine = [d for d in devs if d["id"] == dev_id]
check("still online after 100s idle", bool(mine) and mine[0]["online_now"])
r, sc, dt = act([{"type": "read_screen"}])
check("job after idle (%.1fs)" % dt, sc.get("status") == "done", (sc.get("error_text") or "")[:200])

# 6) the red Stop button cancels the job and turns Magic Hands off
def bubble_frame():
    w = adb("shell", "dumpsys", "window", "windows", timeout=30)
    for block in w.split("Window #"):
        if PKG in block and ("ACCESSIBILITY_OVERLAY" in block or "ty=2032" in block or "ty=ACCESSIBILITY_OVERLAY" in block):
            m = re.search(r"mFrame=\[(\d+),(\d+)\]\[(\d+),(\d+)\]", block) or re.search(r"frame=\[(\d+),(\d+)\]\[(\d+),(\d+)\]", block)
            if m:
                return [int(g) for g in m.groups()]
    return None

r, sc, _ = act([{"type": "sleep", "seconds": 8}, {"type": "read_screen"}], wait=0)
cmd = sc.get("command_id")
time.sleep(3)
fr = bubble_frame()
check("'Magic Hands is working' bubble shows while a job runs", fr is not None, fr)
if fr:
    adb("shell", "input", "tap", str(fr[2] - 50), str((fr[1] + fr[3]) // 2))  # the red Stop is at the right end
    time.sleep(8)
    st = mcp("command_status", {"command_id": cmd})["structuredContent"]
    check("Stop button cancels the job", st.get("status") == "error" and "stop" in str(st.get("error_text", "")).lower(), st.get("error_text") or st.get("status"))
    notes = adb("shell", "dumpsys", "notification", "--noredact", timeout=30)
    check("Magic Hands shows it is off after Stop", "Magic Hands is off" in notes)
    time.sleep(2)
    r, sc, dt = act([{"type": "read_screen"}], wait=6)
    check("while off, the AI is told right away (%.1fs)" % dt, sc.get("status") == "phone_turned_off", sc.get("status"))
    # turn it back on from the app's switch the way a person would
    adb("shell", "am", "start", "-n", PKG + "/.MainActivity")
    time.sleep(3)
    dump = adb("exec-out", "uiautomator", "dump", "/dev/tty", timeout=30)
    m2 = re.search(r'text="Magic Hands is OFF"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', dump)
    if m2:
        adb("shell", "input", "tap", str((int(m2.group(1)) + int(m2.group(3))) // 2), str((int(m2.group(2)) + int(m2.group(4))) // 2))
        time.sleep(6)
        r, sc, dt = act([{"type": "home"}, {"type": "read_screen"}])
        check("works again after turning back on (%.1fs)" % dt, sc.get("status") == "done", (sc.get("error_text") or "")[:200])
    else:
        check("found the on/off switch in the app", False, dump[-400:])

# 7) free monthly phone actions run out cleanly
used = mcp("usage_status", {})["structuredContent"]
info("usage after tests", json.dumps({k: v for k, v in used.items() if "phone" in k}))
left = used.get("phone_actions_remaining_this_month") or 0
while left >= 25:
    act([{"type": "sleep", "seconds": 0}] * 25, wait=10)
    left -= 25
if left:
    act([{"type": "sleep", "seconds": 0}] * left, wait=10)
r, sc, _ = act([{"type": "read_screen"}])
check("after 100 free phone actions, it stops politely", sc.get("status") == "free_phone_actions_used", json.dumps(sc)[:200])

# 8) switch off -> opening the app jumps straight to the Magic Hands switch page
adb("shell", "settings", "put", "secure", "enabled_accessibility_services", "null")
time.sleep(3)
adb("shell", "am", "start", "-n", PKG + "/.MainActivity")
time.sleep(5)
acts = adb("shell", "dumpsys", "activity", "activities", timeout=30)
top = next((l.strip() for l in acts.splitlines() if "topResumedActivity" in l or "mResumedActivity" in l), "")
check("switch off: opening the app goes straight to the switch page", "settings" in top.lower(), top[:200])
dump = adb("exec-out", "uiautomator", "dump", "/dev/tty", timeout=30)
info("switch page shows Magic Hands", "Magic Hands" in dump)
adb("shell", "settings", "put", "secure", "enabled_accessibility_services", PKG + "/" + PKG + ".PhoneAccessibilityService")

mcp("revoke_device", {"device_id": dev_id})
print("\n---- app log ----\n" + adb("logcat", "-d", "-s", "MagicHands:*", "AndroidRuntime:E", timeout=30)[-4000:], flush=True)
print("\n==== RESULTS (Android %d) ====\n" % API_LEVEL + "\n".join(results), flush=True)
sys.exit(1 if failed else 0)
