import json, pathlib, time, os
from playwright.sync_api import sync_playwright

PLUGIN_ID="plugin_asdk_app_6b0a7b4e8e008191ade71b6ae40f1fef"
TARGET=f"https://chatgpt.com/plugins/{PLUGIN_ID}?open_in_app=1"
starts={"n":0}
phone_status={"n":0}

def j(route,data,status=200):
    route.fulfill(status=status,content_type="application/json",headers={"access-control-allow-origin":"*"},body=json.dumps(data))

def handler(route):
    url=route.request.url
    if "/billing/me" in url:
        return j(route,{"email":"qa-android-addon@magichands.invalid"})
    if "/web/connect/start" in url:
        body=route.request.post_data_json or {}
        starts["n"]+=1
        if body.get("platform")=="android":
            return j(route,{"device_id":"qa-phone","platform":"android","setup_link":"https://magic-hands.sparks-prime-jk.workers.dev/phone/?code=ABC123"})
        return j(route,{"device_id":"qa-pc","platform":"linux","install_command":"echo QA"})
    if "/web/connect/status" in url:
        body=route.request.post_data_json or {}
        if body.get("device_id")=="qa-phone":
            phone_status["n"]+=1
            if phone_status["n"]<2:
                return j(route,{"paired":True,"ready":False,"setup_hint":"Phone connected. Turn on Accessibility."})
            return j(route,{"paired":True,"ready":True})
        return j(route,{"paired":True,"ready":True})
    if "/web/connect/track" in url or "/api/funnel" in url:
        return j(route,{"ok":True})
    return j(route,{"ok":True})

with sync_playwright() as p:
    browser=p.chromium.launch(headless=True, executable_path=os.environ.get("MH_CHROME") or None)
    context=browser.new_context(viewport={"width":1280,"height":720})
    context.add_init_script("""
      try { localStorage.setItem('mh_web','qa-android-token'); } catch(e) {}
      try { Object.defineProperty(navigator,'userAgentData',{get:()=>({platform:'Linux'})}); } catch(e) {}
      try { Object.defineProperty(navigator,'platform',{get:()=>'Linux'}); } catch(e) {}
    """)
    page=context.new_page()
    page.route("https://magic-hands-public-mcp.vercel.app/**",handler)
    page.goto(os.environ.get("MH_QA_URL","https://getmagichands.github.io/connect.html"),wait_until="domcontentloaded")
    page.wait_for_selector("#connect:not(.hide)",timeout=10000)
    page.locator("#connectBtn").click()
    page.wait_for_selector("#success:not(.hide)",timeout=10000)
    assert page.locator("#addAndroid").is_visible()
    page.locator("#addAndroid").click()
    page.wait_for_selector("#androidSetup:not(.hide)",timeout=5000)
    assert "ABC123" in page.locator("#androidLink").get_attribute("href")
    page.wait_for_function("document.querySelector('#androidStatus').textContent.includes('ready')",timeout=10000)
    deadline=time.time()+8
    while time.time()<deadline and PLUGIN_ID not in page.url:
        page.wait_for_timeout(200)
    assert PLUGIN_ID in page.url,page.url
    assert starts["n"]==2,starts
    assert phone_status["n"]>=2,phone_status
    print("ANDROID_ADDON_OK",starts,phone_status,page.url)
    context.close()
    browser.close()
