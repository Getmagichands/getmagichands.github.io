import base64, hashlib, json, os, secrets, shutil, subprocess, sys, threading, time
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs
import requests
from playwright.sync_api import sync_playwright

BASE="https://magic-hands-public-mcp.vercel.app"
PORT=8877
ROOT=Path(__file__).resolve().parents[1]
PLAT={"win32":"windows","darwin":"macos","linux":"linux"}[sys.platform]
EMAIL=f"qa-web-oneclick-{PLAT}-{secrets.token_hex(4)}@magichands.invalid"
PASSWORD="QaOneClick-"+secrets.token_urlsafe(12)
MARKER="oneclick-e2e-ok"

class Quiet(SimpleHTTPRequestHandler):
    def log_message(self,*a): pass

def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ")+name+((" -- "+str(detail)[:500]) if detail else ""), flush=True)
    if not ok: raise SystemExit(1)

def start_server():
    os.chdir(ROOT)
    srv=ThreadingHTTPServer(("127.0.0.1",PORT),Quiet)
    threading.Thread(target=srv.serve_forever,daemon=True).start()
    return srv

def oauth_access(email,password):
    s=requests.Session()
    reg=s.post(BASE+"/register",json={"redirect_uris":["https://example.com/cb"],"client_name":"oneclick-e2e"},timeout=30)
    check("OAuth client registration",reg.status_code==201,reg.text)
    cid=reg.json()["client_id"]
    verifier=secrets.token_urlsafe(40)
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    form={"client_id":cid,"redirect_uri":"https://example.com/cb","code_challenge":challenge,"code_challenge_method":"S256","email":email,"password":password,"mode":"signin"}
    a=s.post(BASE+"/authorize",data=form,allow_redirects=False,timeout=30)
    check("OAuth sign-in",a.status_code in (301,302,303,307,308),a.status_code)
    code=parse_qs(urlparse(a.headers["location"]).query)["code"][0]
    t=s.post(BASE+"/token",data={"grant_type":"authorization_code","code":code,"client_id":cid,"redirect_uri":"https://example.com/cb","code_verifier":verifier},timeout=30)
    check("OAuth token exchange",t.ok,t.text)
    return t.json()["access_token"]

def mcp(access,name,args):
    r=requests.post(BASE+"/mcp",headers={"authorization":"Bearer "+access,"accept":"application/json, text/event-stream"},json={"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":name,"arguments":args}},timeout=90)
    check("MCP "+name,r.ok,r.text[:600])
    j=r.json()
    return j["result"].get("structuredContent",{})

def run_installer(page):
    if PLAT=="windows":
        with page.expect_download(timeout=60000) as di:
            page.locator("#connectBtn").click()
        dl=di.value
        fn=dl.suggested_filename
        check("Windows installer filename",fn.startswith("MagicHandsSetup_") and fn.endswith(".exe"),fn)
        target=Path(os.environ["RUNNER_TEMP"])/fn
        dl.save_as(str(target))
        check("Windows installer downloaded",target.stat().st_size>1_000_000,target.stat().st_size)
        subprocess.Popen([str(target)])
    else:
        page.locator("#connectBtn").click()
        page.locator("#terminalBox").wait_for(state="visible",timeout=30000)
        cmd=page.locator("#command").inner_text().strip()
        check("Terminal setup command returned",cmd.startswith("curl -fsSL https://getmagichands.github.io/install.sh | bash -s -- "),cmd[:100])
        env=os.environ.copy()
        if PLAT=="linux":
            if not shutil.which("Xvfb"):
                subprocess.run(["sudo","apt-get","update","-qq"],check=True)
                subprocess.run(["sudo","apt-get","install","-y","xvfb"],check=True)
            subprocess.Popen(["Xvfb",":0","-screen","0","1280x720x24"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            time.sleep(2)
            env["DISPLAY"]=":0"
            env["XDG_SESSION_TYPE"]="x11"
        code=cmd.rsplit(" ",1)[-1]
        p=subprocess.run(["bash",str(ROOT/"install.sh"),code],text=True,capture_output=True,timeout=300,env=env)
        print("INSTALL STDOUT\n"+p.stdout[-4000:],flush=True)
        print("INSTALL STDERR\n"+p.stderr[-4000:],flush=True)
        check(PLAT+" install script exits cleanly",p.returncode==0,p.returncode)

def main():
    srv=start_server()
    print("GHOST_ACCOUNT",EMAIL,flush=True)
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        ctx=browser.new_context(accept_downloads=True)
        page=ctx.new_page()
        page.goto(f"http://127.0.0.1:{PORT}/connect.html?src=chatgpt",wait_until="domcontentloaded",timeout=30000)
        check("QA connect page loaded","Connect" in page.title())
        detected=page.locator("#platform").input_value()
        check("OS auto-detected",detected==PLAT,detected)
        page.locator("#email").fill(EMAIL)
        page.locator("#password").fill(PASSWORD)
        page.locator("#age18").check()
        page.locator("#signup").click()
        page.locator("#connect").wait_for(state="visible",timeout=30000)
        check("Ghost account created and signed in",EMAIL in page.locator("#accountLine").inner_text())
        run_installer(page)
        if PLAT=="macos":
            deadline=time.time()+180
            hint=""
            while time.time()<deadline:
                hint=page.locator("#setupStatus").inner_text()
                if "Mac connected" in hint or "Privacy & Security" in hint: break
                time.sleep(3)
            check("Website stops at Mac privacy permissions instead of false-ready","Mac connected" in hint or "Privacy & Security" in hint,hint)
        else:
            page.locator("#success").wait_for(state="visible",timeout=180000)
            check("Website observed paired device",True)
        access=oauth_access(EMAIL,PASSWORD)
        devs=mcp(access,"list_devices",{}).get("devices",[])
        mine=[d for d in devs if d.get("platform")==PLAT and d.get("online_now")]
        check("Paired VM is online through MCP",len(mine)>=1,devs)
        device=mine[-1]
        command="Write-Output "+MARKER if PLAT=="windows" else "printf '"+MARKER+"\\n'"
        result=mcp(access,"run_command",{"device_id":device["id"],"command":command})
        check("Paired VM executes a real command",MARKER in json.dumps(result),result)
        if PLAT in ("windows","linux"):
            gui=mcp(access,"execute_gui_actions",{"device_id":device["id"],"actions":[{"type":"screenshot"}],"task":"one-click VM GUI check"})
            check("Screen-control screenshot action succeeds","actions_completed" in json.dumps(gui) or "screenshot" in json.dumps(gui).lower(),gui)
        else:
            mp=device.get("capabilities",{}).get("mac_permissions",{})
            check("Mac agent reports the human privacy gates",mp.get("accessibility") is False and mp.get("screen_recording") is False,mp)
        try: mcp(access,"revoke_device",{"device_id":device["id"]})
        except Exception as e: print("cleanup warning",e,flush=True)
        browser.close()
    srv.shutdown()
    print("ALL PASSED",PLAT,EMAIL,flush=True)

if __name__=="__main__": main()
