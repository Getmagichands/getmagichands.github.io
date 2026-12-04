"""Magic Hands Windows app test on a clean GitHub Windows machine.

Makes a throwaway test account, pairs this machine, starts the Windows app and checks that jobs
arrive and finish through the quiet "walkie-talkie" connection. mode=update starts the previous
version instead and checks that it updates itself. No secrets are needed.
"""
import base64, hashlib, json, os, secrets, subprocess, sys, time, urllib.parse, urllib.request

CFG = json.load(open(os.path.join(os.path.dirname(__file__), "config.json")))
PUB = "https://magic-hands-public-mcp.vercel.app"
API = CFG["agent_api"]
DIR = os.path.join(os.environ["LOCALAPPDATA"], "MagicHands")
results, failed = [], False


def req(url, data=None, headers=None, form=False, follow=True):
    h = {"user-agent": "MagicHandsCI/1.0"}
    h.update(headers or {})
    body = None
    if data is not None:
        if form:
            body = urllib.parse.urlencode(data).encode()
            h["content-type"] = "application/x-www-form-urlencoded"
        else:
            body = json.dumps(data).encode()
            h["content-type"] = "application/json"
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
    results.append(("PASS" if ok else "FAIL") + "  " + name + ("  -- " + str(detail)[:300] if detail else ""))
    print(results[-1], flush=True)
    if not ok:
        failed = True


def mask(v):
    print("::add-mask::" + v, flush=True)


# 1) throwaway test account through the real sign-in
_, _, t = req(PUB + "/register", {"redirect_uris": ["https://example.com/cb"], "client_name": "ci"})
cid = json.loads(t)["client_id"]
ver = secrets.token_urlsafe(40)
chal = base64.urlsafe_b64encode(hashlib.sha256(ver.encode()).digest()).decode().rstrip("=")
email = "qa-web-ci%s@magichands.invalid" % secrets.token_hex(3)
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


# 2) pair this machine
r = mcp("create_pairing_code", {"name": "CI Windows test", "platform": "windows"})["structuredContent"]
dev_id = r["device_id"]
pcode = urllib.parse.parse_qs(urllib.parse.urlparse(r["installer_url"]).query)["pairing_code"][0]
mask(pcode)
_, _, t = req(API, {"op": "claim", "pairing_code": pcode, "capabilities": {}})
claim = json.loads(t)
mask(claim.get("device_token", "x"))
check("pairing", claim.get("ok") is True, claim.get("error", ""))
os.makedirs(DIR, exist_ok=True)
json.dump({"device_id": claim["device_id"], "device_token": claim["device_token"], "name": "CI Windows test"},
          open(os.path.join(DIR, "device.json"), "w"))

# 3) start the app
exe = os.path.join(DIR, "MagicHands.exe")  # installed location, so self-update can replace it
import shutil
shutil.copy(os.path.join(os.environ["RUNNER_TEMP"], "app.exe"), exe)
proc = subprocess.Popen([exe])
log = os.path.join(DIR, "agent.log")


def logtext():
    try:
        return open(log, encoding="utf-8", errors="replace").read()
    except Exception:
        return ""


if CFG.get("mode") == "update":
    deadline = time.time() + 300
    while time.time() < deadline and "updated to " + CFG["expect_version"] not in logtext():
        time.sleep(5)
    check("old version updated itself to " + CFG["expect_version"], "updated to " + CFG["expect_version"] in logtext())
    time.sleep(20)

deadline = time.time() + 60
while time.time() < deadline and "walkie-talkie" not in logtext():
    time.sleep(2)
check("quiet connection opened", "walkie-talkie" in logtext())
devs = mcp("list_devices", {})["structuredContent"]["devices"]
mine = [d for d in devs if d["id"] == dev_id]
check("shows online", bool(mine) and mine[0]["online_now"])
check("reports version " + CFG["expect_version"], bool(mine) and CFG["expect_version"] in json.dumps(mine[0].get("capabilities", {})),
      mine[0].get("capabilities", {}).get("agent") if mine else "")

t0 = time.time()
r = mcp("run_command", {"device_id": dev_id, "command": "Write-Output hello-windows; 2+2"})
out = json.dumps(r.get("structuredContent", {}))
check("run_command finished (%.1fs)" % (time.time() - t0), "hello-windows" in out, out[:200])

t0 = time.time()
r = mcp("list_files", {"device_id": dev_id, "path": DIR})
check("list_files (%.1fs)" % (time.time() - t0), "device.json" in json.dumps(r.get("structuredContent", {})))

t0 = time.time()
r = mcp("execute_gui_actions", {"device_id": dev_id, "actions": [{"type": "screenshot"}]})
kinds = [c.get("type") for c in r.get("content", [])]
print("INFO  screenshot (%.1fs): %s %s" % (time.time() - t0, r.get("structuredContent", {}).get("status"), kinds), flush=True)

print("waiting 100s idle to confirm the connection stays up...", flush=True)
time.sleep(100)
devs = mcp("list_devices", {})["structuredContent"]["devices"]
mine = [d for d in devs if d["id"] == dev_id]
check("still online after 100s idle", bool(mine) and mine[0]["online_now"])
r = mcp("run_command", {"device_id": dev_id, "command": "Write-Output after-idle"})
check("job after idle", "after-idle" in json.dumps(r.get("structuredContent", {})))

mcp("revoke_device", {"device_id": dev_id})
time.sleep(3)
subprocess.run(["taskkill", "/F", "/IM", "MagicHands.exe"], capture_output=True)
print("\n---- agent.log ----\n" + logtext()[-3000:], flush=True)
print("\n==== RESULTS ====\n" + "\n".join(results), flush=True)
sys.exit(1 if failed else 0)
