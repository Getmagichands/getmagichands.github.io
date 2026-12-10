import json, os, pathlib, re
from playwright.sync_api import sync_playwright

PLATFORM=os.environ["MH_QA_PLATFORM"]
LABEL={"windows":"Windows PC","macos":"Mac","linux":"Linux computer"}[PLATFORM]
OUT=pathlib.Path("handoff-videos")
OUT.mkdir(exist_ok=True)
PLUGIN_ID="plugin_asdk_app_6b0a7b4e8e008191ade71b6ae40f1fef"
TARGET=f"https://chatgpt.com/plugins/{PLUGIN_ID}?open_in_app=1"
status_calls={"n":0}

def fulfill_json(route, data, status=200):
    route.fulfill(status=status, content_type="application/json", body=json.dumps(data))

def handler(route):
    url=route.request.url
    if "/billing/me" in url:
        return fulfill_json(route, {"email":"qa-handoff@magichands.invalid"})
    if "/web/connect/start" in url:
        if PLATFORM=="windows":
            return fulfill_json(route, {
                "device_id":"qa-handoff-device",
                "platform":"windows",
                "download_url":"https://magic-hands-public-mcp.vercel.app/qa-handoff-download"
            })
        return fulfill_json(route, {
            "device_id":"qa-handoff-device",
            "platform":PLATFORM,
            "install_command":"curl -fsSL https://getmagichands.github.io/install.sh | bash -s -- QA_HANDOFF_CODE"
        })
    if "/web/connect/status" in url:
        status_calls["n"]+=1
        if PLATFORM=="macos" and status_calls["n"]==1:
            return fulfill_json(route, {
                "paired":True,
                "ready":False,
                "setup_hint":"Mac connected. Finish Accessibility and Screen Recording, then return here."
            })
        if status_calls["n"]<2:
            return fulfill_json(route, {"paired":False,"ready":False})
        return fulfill_json(route, {"paired":True,"ready":True})
    if "/web/connect/track" in url or "/api/funnel" in url:
        return fulfill_json(route, {"ok":True})
    if "/qa-handoff-download" in url:
        return route.fulfill(
            status=200,
            headers={
                "content-type":"application/octet-stream",
                "content-disposition":"attachment; filename=MagicHandsSetup_QA.exe"
            },
            body=b"QA"
        )
    return fulfill_json(route, {"ok":True})

platform_name={"windows":"Windows","macos":"macOS","linux":"Linux"}[PLATFORM]
with sync_playwright() as p:
    browser=p.chromium.launch(headless=True)
    context=browser.new_context(
        viewport={"width":1280,"height":720},
        record_video_dir=str(OUT),
        record_video_size={"width":1280,"height":720},
        accept_downloads=True
    )
    context.add_init_script(f"""
        try {{ localStorage.setItem('mh_web','qa-handoff-token'); }} catch(e) {{}}
        try {{ Object.defineProperty(navigator,'userAgentData',{{get:()=>({{platform:{json.dumps(platform_name)}}})}}); }} catch(e) {{}}
        try {{ Object.defineProperty(navigator,'platform',{{get:()=>{json.dumps(platform_name)}}}); }} catch(e) {{}}
    """)
    page=context.new_page()
    page.route("https://magic-hands-public-mcp.vercel.app/**", handler)
    page.goto("https://getmagichands.github.io/connect.html", wait_until="domcontentloaded")
    page.wait_for_selector("#connect:not(.hide)", timeout=10000)
    detected=page.locator("#detectedText").inner_text()
    print("DETECTED", detected)
    assert detected==LABEL, (PLATFORM, detected)
    page.locator("#connectBtn").click()
    import time
    deadline=time.time()+20
    while time.time()<deadline and PLUGIN_ID not in page.url:
        page.wait_for_timeout(400)
    print("HANDOFF_URL", page.url)
    assert PLUGIN_ID in page.url, page.url
    page.wait_for_timeout(4000)
    video=page.video
    context.close()
    path=pathlib.Path(video.path())
    dest=OUT/f"handoff-{PLATFORM}.webm"
    path.replace(dest)
    print("VIDEO", dest, dest.stat().st_size)
    browser.close()
