import base64, hashlib, json, os, secrets, subprocess, time, urllib.parse, urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

PUB="https://magic-hands-public-mcp.vercel.app"
SITE="https://getmagichands.github.io"
AGENT="https://magic-hands.sparks-prime-jk.workers.dev/agent"
LOCAL=Path(os.environ["LOCALAPPDATA"])/"MagicHands"

def req(url,data=None,headers=None,form=False,follow=True):
    h={"user-agent":"MagicHandsRecoveryE2E/1.0"}; h.update(headers or {})
    body=None
    if data is not None:
        if form:
            body=urllib.parse.urlencode(data).encode(); h["content-type"]="application/x-www-form-urlencoded"
        else:
            body=json.dumps(data).encode(); h["content-type"]="application/json"
    r=urllib.request.Request(url,data=body,headers=h,method="POST" if data is not None else "GET")
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*a,**k): return None
    op=urllib.request.build_opener() if follow else urllib.request.build_opener(NoRedirect)
    try:
        with op.open(r,timeout=90) as x: return x.status,x.headers,x.read()
    except urllib.error.HTTPError as e: return e.code,e.headers,e.read()

def jreq(url,data=None,headers=None,form=False,follow=True):
    s,h,b=req(url,data,headers,form,follow)
    return s,h,json.loads(b.decode(errors="replace") or "{}")

def check(name,ok,detail=""):
    print(("PASS  " if ok else "FAIL  ")+name+(" -- "+str(detail)[:300] if detail else ""),flush=True)
    if not ok: raise SystemExit(1)

# Fresh QA account on the real backend; qa-web prefix is excluded from product analytics.
_,_,reg=jreq(PUB+"/register",{"redirect_uris":["https://example.com/cb"],"client_name":"recovery-e2e"})
cid=reg["client_id"]
ver=secrets.token_urlsafe(40); chal=base64.urlsafe_b64encode(hashlib.sha256(ver.encode()).digest()).decode().rstrip("=")
email="qa-web-recovery-"+secrets.token_hex(4)+"@magichands.invalid"; pw="QaRecovery-"+secrets.token_hex(8)
st,hd,_=jreq(PUB+"/authorize",{"client_id":cid,"redirect_uri":"https://example.com/cb","code_challenge":chal,"code_challenge_method":"S256","email":email,"password":pw,"age18":"on","mode":"signup"},form=True,follow=False)
code=urllib.parse.parse_qs(urllib.parse.urlparse(hd.get("location","")).query).get("code",[""])[0]
_,_,tok=jreq(PUB+"/token",{"grant_type":"authorization_code","code":code,"client_id":cid,"redirect_uri":"https://example.com/cb","code_verifier":ver},form=True)
AT=tok.get("access_token",""); check("existing-account OAuth setup",bool(AT))

def mcp(name,args):
    _,_,r=jreq(PUB+"/mcp",{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":name,"arguments":args}},{"authorization":"Bearer "+AT,"accept":"application/json, text/event-stream"})
    return r["result"]

pair=mcp("create_pairing_code",{"name":"Recovery link E2E","platform":"windows"})["structuredContent"]
device_id=pair["device_id"]; setup=pair["setup_link"]; short=pair["setup_code"].replace("-","")
check("personalized recovery link issued for existing account",setup.startswith(SITE+"/go?code=") and short in setup.replace("-",""),setup)

# Real Edge browser opens the exact public link and must auto-start the real installer download.
if LOCAL.exists():
    subprocess.run(["powershell","-NoProfile","-Command",f"Remove-Item -Recurse -Force '{LOCAL}'"],check=False)
with sync_playwright() as p:
    browser=p.chromium.launch(channel="msedge",headless=True,accept_downloads=True)
    page=browser.new_page()
    try:
        with page.expect_download(timeout=60000) as di:
            resp=page.goto(setup,wait_until="domcontentloaded",timeout=60000)
        dl=di.value
    except PlaywrightTimeoutError:
        print("FAIL  public recovery link did not automatically start installer download",flush=True); raise SystemExit(1)
    suggested=dl.suggested_filename
    path=Path(os.environ["RUNNER_TEMP"])/suggested
    dl.save_as(str(path))
    check("public recovery link loads",resp is None or resp.status==200)
    check("link automatically downloads real Windows installer",suggested.startswith("MagicHandsSetup_") and suggested.endswith(".exe"),suggested)
    check("downloaded installer is substantial",path.stat().st_size>1_000_000,path.stat().st_size)
    browser.close()

# Execute the exact browser-downloaded installer. We do not suppress or bypass Windows protection.
proc=subprocess.Popen([str(path)])
deadline=time.time()+120
paired=False
while time.time()<deadline:
    try:
        devs=mcp("list_devices",{})["structuredContent"]["devices"]
        mine=[d for d in devs if d["id"]==device_id]
        if mine and mine[0].get("online_now"):
            paired=True; break
    except Exception as e:
        print("poll",e,flush=True)
    time.sleep(4)
check("browser-downloaded installer auto-pairs to the same existing account",paired)
check("device identity is preserved",mine[0]["id"]==device_id and mine[0]["platform"]=="windows")

# Prove the paired Windows agent actually works, not just that a DB row changed.
r=mcp("run_command",{"device_id":device_id,"command":"Write-Output recovery-link-e2e-ok"})
check("paired Windows computer executes a command","recovery-link-e2e-ok" in json.dumps(r.get("structuredContent",{})))

# Leave no active QA device.
try: mcp("revoke_device",{"device_id":device_id})
except Exception: pass
subprocess.run(["powershell","-NoProfile","-Command","Get-Process MagicHands,MagicHandsSetup_* -ErrorAction SilentlyContinue | Stop-Process -Force"],check=False)
print("ALL PASSED",flush=True)
