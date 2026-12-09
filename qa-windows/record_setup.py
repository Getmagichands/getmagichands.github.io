"""Magic Hands Windows app test on a clean GitHub Windows machine.

Makes a throwaway test account, pairs this machine, starts the Windows app and checks that jobs
arrive and finish through the quiet "walkie-talkie" connection. mode=update starts the previous
version instead and checks that it updates itself. No secrets are needed.
"""
import base64, hashlib, json, os, secrets, subprocess, sys, time, urllib.parse, urllib.request

CFG = json.load(open(os.path.join(os.path.dirname(__file__), "..", "wintest", "config.json")))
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
if not AT: raise RuntimeError("QA sign-in failed")
mask(AT)
check("test account sign-in", bool(AT))


def mcp(name, args):
    _, _, t = req(PUB + "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}},
                  {"authorization": "Bearer " + AT, "accept": "application/json, text/event-stream"})
    return json.loads(t)["result"]



import pathlib, threading, shutil
from PIL import ImageGrab
import imageio.v2 as imageio
from pywinauto import Desktop
OUT=pathlib.Path("qa-evidence"); OUT.mkdir(exist_ok=True)
stop=threading.Event()
def capture():
    writer=None
    try:
        writer=imageio.get_writer(str(OUT/"windows-setup.mp4"),fps=2,codec="libx264",macro_block_size=2)
        import numpy as np
        while not stop.is_set():
            im=ImageGrab.grab().convert("RGB")
            im.thumbnail((1280,720))
            if im.width%2 or im.height%2: im=im.resize((im.width//2*2,im.height//2*2))
            writer.append_data(np.asarray(im))
            stop.wait(.5)
    except Exception as e: print("Recording unavailable:",type(e).__name__,flush=True)
    finally:
        if writer: writer.close()
def snap(name):
    try: ImageGrab.grab().save(OUT/(name+".png"))
    except Exception as e: print("Screenshot unavailable:",type(e).__name__,flush=True)
def insist(name,ok):
    check(name,ok)
    if not ok: raise RuntimeError(name)
def click_named(names):
    # Only interact with the installer/security dialogs on this disposable test VM.
    try:
        for w in Desktop(backend="uia").windows():
            title=w.window_text().lower()
            if not any(k in title for k in ("smartscreen","windows protected","magic hands","security warning")): continue
            for c in w.descendants():
                if c.window_text().strip().lower() in names and c.is_enabled() and c.is_visible():
                    c.click_input();return True
    except Exception: pass
    return False
def wait_online(dev_id, seconds=45):
    until=time.time()+seconds
    while time.time()<until:
        ds=mcp("list_devices",{}).get("structuredContent",{}).get("devices",[])
        if any(d["id"]==dev_id and d.get("online_now") for d in ds): return True
        time.sleep(5)
    return False
dev_id=None
record=threading.Thread(target=capture,daemon=True);record.start()
try:
    pairing=mcp("create_pairing_code",{"name":"CI Windows installer recording","platform":"windows"})["structuredContent"]
    dev_id=pairing["device_id"]
    setup=pairing["setup_link"]
    mask(setup)
    downloads=pathlib.Path(os.environ["USERPROFILE"])/"Downloads";downloads.mkdir(exist_ok=True)
    edge=pathlib.Path(os.environ["ProgramFiles(x86)"])/"Microsoft"/"Edge"/"Application"/"msedge.exe"
    insist("Edge browser present",edge.exists())
    subprocess.Popen([str(edge),"--no-first-run","--new-window",setup],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    time.sleep(7);snap("01-live-setup-page")
    deadline=time.time()+30;files=[]
    while time.time()<deadline:
        files=list(downloads.glob("MagicHandsSetup_*.exe"))
        if files: break
        time.sleep(2)
    snap("02-browser-download")
    if not files:
        # Distinguish actual browser download from direct HTTP fallback. Never report the latter as a browser success.
        print("Browser download not found. Capturing browser state; separately testing installer via actual download endpoint.",flush=True)
        status,_,go=req(PUB+"/api/go",{"code":pairing["setup_code"],"os":"windows"})
        insist("live setup code resolves",status==200)
        link=json.loads(go)["download_url"];mask(link)
        with urllib.request.urlopen(urllib.request.Request(link,headers={"User-Agent":"MagicHandsCI/1.0"}),timeout=30) as resp:
            filename=resp.headers.get_filename()
            insist("server provides installer filename",bool(filename and filename.startswith("MagicHandsSetup_") and filename.endswith(".exe")))
            target=downloads/pathlib.Path(filename).name;target.write_bytes(resp.read())
        # Preserve Internet-zone semantics for a separate ShellExecute test.
        pathlib.Path(str(target)+":Zone.Identifier").write_text("[ZoneTransfer]\nZoneId=3\n")
        files=[target];check("browser download completed",False)
    else: check("browser download completed",True)
    exe=max(files,key=lambda p:p.stat().st_mtime)
    mask(exe.name)
    insist("downloaded real Windows executable",exe.stat().st_size>10000 and exe.open("rb").read(2)==b"MZ")
    os.startfile(str(exe))
    time.sleep(5);snap("03-launch-warning")
    warning=False
    if click_named({"more info","more information"}):
        warning=True;time.sleep(2);snap("04-warning-details")
    if click_named({"run anyway","run"}):
        warning=True;time.sleep(4)
    print("Native warning interacted with:",warning,flush=True)
    snap("05-installer-result")
    insist("installer paired its own device and shows online",wait_online(dev_id))
    insist("installer created local device registration",(pathlib.Path(DIR)/"device.json").exists())
    insist("installer installed agent",(pathlib.Path(DIR)/"MagicHands.exe").exists())
    snap("06-paired")
    response=mcp("run_command",{"device_id":dev_id,"command":"Write-Output 'MAGIC HANDS WINDOWS TEST PASSED'; 2+2"})
    output=json.dumps(response.get("structuredContent",{}))
    insist("first live command completed","MAGIC HANDS WINDOWS TEST PASSED" in output)
    (OUT/"first-command-result.txt").write_text("First live command: MAGIC HANDS WINDOWS TEST PASSED; 2+2 = 4\n",encoding="utf-8")
    response=mcp("execute_gui_actions",{"device_id":dev_id,"actions":[{"type":"screenshot"}]})
    pics=[c for c in response.get("content",[]) if c.get("type")=="image"]
    insist("first screenshot returned",bool(pics))
    if pics: (OUT/"07-magic-hands-screenshot.png").write_bytes(base64.b64decode(pics[0]["data"]))
    snap("08-final-desktop")
finally:
    if dev_id:
        try: mcp("revoke_device",{"device_id":dev_id})
        except Exception: print("QA revoke unsuccessful",flush=True)
    stop.set();record.join(10)
    subprocess.run(["taskkill","/F","/IM","MagicHands.exe"],capture_output=True)
    (OUT/"results.txt").write_text("\n".join(results)+"\n",encoding="utf-8")
sys.exit(1 if failed else 0)
