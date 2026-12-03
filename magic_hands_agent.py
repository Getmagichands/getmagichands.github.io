#!/usr/bin/env python3
"""Magic Hands agent for Mac, Linux and Windows.

Pairs this computer with a Magic Hands account, then polls for commands and
runs them. Supports only: screenshot, click, type, key, sleep, open_url.
It never runs shell commands and never reads or changes files.

  magic_hands_agent.py --claim PAIRING_CODE   pair once (saves device.json next to this file)
  magic_hands_agent.py                        run
"""
import base64, io, json, os, platform, shutil, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request, webbrowser

API = os.environ.get("MH_AGENT_API", "https://apkfpnjonodbssujjtdn.supabase.co/functions/v1/magic-hands-agent")
HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN_FILE = os.path.join(HERE, "device.json")
SHOT_W = 1600  # screenshots are scaled to this width; click x/y are in screenshot pixels
VERSION = "0.2.3"
OS = platform.system()  # "Linux", "Darwin", "Windows"


# ---------------------------------------------------------------- server calls
def call(op, token=None, **body):
    body["op"] = op
    req = urllib.request.Request(API, data=json.dumps(body).encode(), method="POST",
                                 headers={"content-type": "application/json", "user-agent": "MagicHandsAgent/" + VERSION})
    if token:
        req.add_header("authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except Exception:
            return {"error": "http_%d" % e.code}


# ---------------------------------------------------------------- key names
COMMON_KEYS = {
    "enter": "enter", "return": "enter", "esc": "esc", "escape": "esc", "tab": "tab",
    "backspace": "backspace", "delete": "delete", "del": "delete", "space": "space",
    "up": "up", "down": "down", "left": "left", "right": "right", "home": "home", "end": "end",
    "pageup": "pageup", "page_up": "pageup", "pagedown": "pagedown", "page_down": "pagedown",
    "ctrl": "ctrl", "control": "ctrl", "alt": "alt", "option": "alt", "shift": "shift",
    "win": "super", "windows": "super", "super": "super", "cmd": "super", "command": "super", "meta": "super",
    "insert": "insert", "printscreen": "printscreen", "capslock": "capslock",
}


def split_keys(k):
    parts = [p.strip().lower() for p in str(k).replace(" ", "").split("+") if p.strip()]
    out = []
    for p in parts:
        if p in COMMON_KEYS:
            out.append(COMMON_KEYS[p])
        elif len(p) > 1 and p[0] == "f" and p[1:].isdigit():
            out.append(p)
        else:
            out.append(p)
    return out


# ---------------------------------------------------------------- Linux (X11) backend
class LinuxBackend:
    XKEYS = {"enter": "Return", "esc": "Escape", "tab": "Tab", "backspace": "BackSpace", "delete": "Delete",
             "space": "space", "up": "Up", "down": "Down", "left": "Left", "right": "Right", "home": "Home",
             "end": "End", "pageup": "Prior", "pagedown": "Next", "ctrl": "ctrl", "alt": "alt", "shift": "shift",
             "super": "super", "win": "super", "windows": "super", "meta": "super", "cmd": "super", "command": "super", "option": "alt", "insert": "Insert", "printscreen": "Print", "capslock": "Caps_Lock"}

    def __init__(self):
        self.env = dict(os.environ)
        self.env.setdefault("DISPLAY", ":0")
        for tool in ("xdotool", "ffmpeg"):
            if not shutil.which(tool):
                raise SystemExit("Magic Hands needs %s. Install it with your package manager, e.g. sudo apt install %s" % (tool, tool))

    def size(self):
        out = subprocess.run(["xdotool", "getdisplaygeometry"], capture_output=True, text=True, env=self.env).stdout.split()
        return int(out[0]), int(out[1])

    def screenshot_jpeg(self):
        w, h = self.size()
        sh = int(round(h * SHOT_W / float(w)))
        fd, path = tempfile.mkstemp(suffix=".jpg")
        os.close(fd)
        try:
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "x11grab", "-video_size", "%dx%d" % (w, h),
                            "-i", self.env["DISPLAY"], "-frames:v", "1", "-vf", "scale=%d:%d" % (SHOT_W, sh), "-q:v", "6", path],
                           check=True, env=self.env, timeout=20)
            with open(path, "rb") as f:
                return f.read(), SHOT_W, sh
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    def _xdo(self, *args):
        subprocess.run(["xdotool", *args], check=True, env=self.env, timeout=60)

    def click(self, x, y, button="left", double=False):
        w, _ = self.size()
        s = w / float(SHOT_W)
        btn = {"left": "1", "middle": "2", "right": "3"}.get(button, "1")
        self._xdo("mousemove", str(int(round(x * s))), str(int(round(y * s))), "click", "--repeat", "2" if double else "1", btn)

    def type(self, text):
        # Type line by line and press Return between lines, so line breaks survive in every app.
        parts = str(text).replace("\r\n", "\n").split("\n")
        for i, part in enumerate(parts):
            if part:
                self._xdo("type", "--delay", "12", "--", part)
            if i < len(parts) - 1:
                self._xdo("key", "Return")

    def key(self, keys):
        names = []
        for k in keys:
            if k in self.XKEYS:
                names.append(self.XKEYS[k])
            elif len(k) > 1 and k[0] == "f" and k[1:].isdigit():
                names.append("F" + k[1:])
            else:
                names.append(k)
        self._xdo("key", "--clearmodifiers", "+".join(names))

    def open_url(self, url):
        subprocess.Popen(["xdg-open", url], env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


# ---------------------------------------------------------------- Mac / Windows backend
class PyAutoGuiBackend:
    def __init__(self):
        try:
            import pyautogui  # noqa
            from PIL import Image  # noqa
        except ImportError:
            raise SystemExit("Magic Hands needs pyautogui and pillow: python3 -m pip install pyautogui pillow")
        import pyautogui
        pyautogui.FAILSAFE = False
        pyautogui.PAUSE = 0.05
        self.g = pyautogui
        if OS == "Windows":
            try:
                import ctypes
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                pass

    def size(self):
        w, h = self.g.size()  # logical points on Mac, pixels on Windows
        return int(w), int(h)

    def screenshot_jpeg(self):
        img = self.g.screenshot().convert("RGB")
        sh = int(round(img.height * SHOT_W / float(img.width)))
        img = img.resize((SHOT_W, sh))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=70)
        return buf.getvalue(), SHOT_W, sh

    def click(self, x, y, button="left", double=False):
        w, _ = self.size()
        s = w / float(SHOT_W)
        self.g.click(int(round(x * s)), int(round(y * s)), clicks=2 if double else 1, interval=0.08,
                     button=button if button in ("left", "right", "middle") else "left")

    def _paste(self, text):
        if OS == "Darwin":
            subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)
            self.g.hotkey("command", "v")
        else:
            subprocess.run(["clip"], input=text.encode("utf-16"), check=True)
            self.g.hotkey("ctrl", "v")

    def type(self, text):
        if all(32 <= ord(c) < 127 or c in "\n\t" for c in text):
            self.g.write(text, interval=0.01)
        else:
            self._paste(text)

    def key(self, keys):
        mapped = []
        for k in keys:
            if k == "super":
                mapped.append("command" if OS == "Darwin" else "win")
            elif k == "alt" and OS == "Darwin":
                mapped.append("option")
            else:
                mapped.append(k)
        if len(mapped) == 1:
            self.g.press(mapped[0])
        else:
            self.g.hotkey(*mapped)

    def open_url(self, url):
        webbrowser.open(url)


def make_backend():
    if OS == "Linux":
        if os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland" and not os.environ.get("DISPLAY"):
            raise SystemExit("Magic Hands on Linux needs an X11 session. Choose an Xorg session at the login screen.")
        return LinuxBackend()
    return PyAutoGuiBackend()


# ---------------------------------------------------------------- command runner
def run_actions(backend, actions):
    steps, shots = [], []
    for i, a in enumerate(actions):
        t = a.get("type")
        if t == "screenshot":
            data, w, h = backend.screenshot_jpeg()
            shots.append("data:image/jpeg;base64," + base64.b64encode(data).decode())
            steps.append({"index": i, "type": t, "ok": True, "width": w, "height": h})
        elif t == "click":
            backend.click(float(a["x"]), float(a["y"]), str(a.get("button", "left")).lower(),
                          bool(a.get("double")) or a.get("clicks") == 2)
            steps.append({"index": i, "type": t, "ok": True})
        elif t == "type":
            backend.type(str(a.get("text", "")))
            steps.append({"index": i, "type": t, "ok": True})
        elif t == "key":
            backend.key(split_keys(a.get("key", "")))
            steps.append({"index": i, "type": t, "ok": True, "key": a.get("key")})
        elif t == "sleep":
            time.sleep(max(0.0, min(30.0, float(a.get("seconds", 1)))))
            steps.append({"index": i, "type": t, "ok": True})
        elif t == "open_url":
            url = str(a.get("url", ""))
            if not (url.startswith("http://") or url.startswith("https://")):
                raise ValueError("open_url only accepts http or https links")
            backend.open_url(url)
            time.sleep(2)
            steps.append({"index": i, "type": t, "ok": True})
        else:
            raise ValueError("unsupported action: %s" % t)
        time.sleep(0.15)
    out = {"actions_completed": len(steps), "steps": steps, "os": OS,
           "coordinates": "click x/y use the pixel space of the screenshots (%d px wide)" % SHOT_W}
    if shots:
        out["screenshots"] = shots
    return out


# ---------------------------------------------------------------- Mac privacy permissions
def mac_permissions(prompt=False):
    """Screen Recording and Accessibility status on a Mac. With prompt=True, macOS shows its own
    Allow popups and adds this app to both lists, so the user only has to switch it on."""
    if OS != "Darwin":
        return None
    import ctypes, ctypes.util
    out = {}
    try:
        cg = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreGraphics") or "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        ok = bool(cg.CGPreflightScreenCaptureAccess())
        if not ok and prompt:
            cg.CGRequestScreenCaptureAccess.restype = ctypes.c_bool
            cg.CGRequestScreenCaptureAccess()
        out["screen_recording"] = ok
    except Exception:
        out["screen_recording"] = "unknown"
    try:
        ax = ctypes.cdll.LoadLibrary(ctypes.util.find_library("ApplicationServices") or "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        ax.AXIsProcessTrusted.restype = ctypes.c_bool
        ok = bool(ax.AXIsProcessTrusted())
        if not ok and prompt:
            cf = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreFoundation") or "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
            key = ctypes.c_void_p.in_dll(ax, "kAXTrustedCheckOptionPrompt")
            true = ctypes.c_void_p.in_dll(cf, "kCFBooleanTrue")
            cf.CFDictionaryCreate.restype = ctypes.c_void_p
            cf.CFDictionaryCreate.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
                                              ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p]
            keys = (ctypes.c_void_p * 1)(key.value)
            vals = (ctypes.c_void_p * 1)(true.value)
            kcb = ctypes.c_char.in_dll(cf, "kCFTypeDictionaryKeyCallBacks")
            vcb = ctypes.c_char.in_dll(cf, "kCFTypeDictionaryValueCallBacks")
            opts = cf.CFDictionaryCreate(None, keys, vals, 1, ctypes.addressof(kcb), ctypes.addressof(vcb))
            ax.AXIsProcessTrustedWithOptions.restype = ctypes.c_bool
            ax.AXIsProcessTrustedWithOptions.argtypes = [ctypes.c_void_p]
            ax.AXIsProcessTrustedWithOptions(opts)
        out["accessibility"] = ok
    except Exception:
        out["accessibility"] = "unknown"
    return out


# ---------------------------------------------------------------- Mac permission guide
MAC_PANES = {"accessibility": "Privacy_Accessibility", "screen_recording": "Privacy_ScreenCapture"}
MAC_WHY = {"accessibility": "click and type for you", "screen_recording": "see your screen"}
_guide_lock = threading.Lock()
_guide_last = [0.0]


def mac_perm(kind, ask=False):
    """One Mac privacy permission for this app. ask=True also makes macOS list the app and show its popup."""
    import ctypes, ctypes.util
    if kind == "screen_recording":
        cg = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreGraphics") or "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        ok = bool(cg.CGPreflightScreenCaptureAccess())
        if not ok and ask:
            cg.CGRequestScreenCaptureAccess.restype = ctypes.c_bool
            cg.CGRequestScreenCaptureAccess()
        return ok
    ax = ctypes.cdll.LoadLibrary(ctypes.util.find_library("ApplicationServices") or "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    ax.AXIsProcessTrusted.restype = ctypes.c_bool
    ok = bool(ax.AXIsProcessTrusted())
    if not ok and ask:
        cf = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreFoundation") or "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        key = ctypes.c_void_p.in_dll(ax, "kAXTrustedCheckOptionPrompt")
        true = ctypes.c_void_p.in_dll(cf, "kCFBooleanTrue")
        cf.CFDictionaryCreate.restype = ctypes.c_void_p
        cf.CFDictionaryCreate.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
                                          ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p]
        keys = (ctypes.c_void_p * 1)(key.value)
        vals = (ctypes.c_void_p * 1)(true.value)
        kcb = ctypes.c_char.in_dll(cf, "kCFTypeDictionaryKeyCallBacks")
        vcb = ctypes.c_char.in_dll(cf, "kCFTypeDictionaryValueCallBacks")
        opts = cf.CFDictionaryCreate(None, keys, vals, 1, ctypes.addressof(kcb), ctypes.addressof(vcb))
        ax.AXIsProcessTrustedWithOptions.restype = ctypes.c_bool
        ax.AXIsProcessTrustedWithOptions.argtypes = [ctypes.c_void_p]
        ax.AXIsProcessTrustedWithOptions(opts)
    return ok


def mac_perm_now(kind, ask=False):
    """Checks in a fresh process: macOS only tells an already-running process about a new permission after a restart."""
    args = [sys.executable, os.path.abspath(__file__), "--perm", kind] + (["ask"] if ask else [])
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=30).stdout.strip().endswith("1")
    except Exception:
        return False


def _mac_dialog(text, button, wait=900):
    """A plain dialog in front of everything. True when the button was clicked."""
    def q(s):
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    icon = " with icon note"
    app = os.environ.get("MH_APP", "")
    icns = os.path.join(os.path.dirname(os.path.dirname(app)), "Resources", "AppIcon.icns") if app else ""
    if icns and os.path.exists(icns):
        icon = " with icon (POSIX file %s)" % q(icns)
    script = "display dialog %s with title \"Magic Hands\" buttons {%s} default button 1%s giving up after %d" % (q(text), q(button), icon, wait)
    try:
        out = subprocess.run(["osascript", "-e", "activate", "-e", script], capture_output=True, text=True, timeout=wait + 30).stdout
    except Exception:
        return False
    return "gave up:true" not in out and button in out


_SETTINGS_APPS = ("System Settings", "System Preferences")


def _settings_open(wait):
    end = time.time() + wait
    while time.time() < end:
        for name in _SETTINGS_APPS:
            if subprocess.run(["pgrep", "-x", name], capture_output=True).returncode == 0:
                return True
        time.sleep(0.5)
    return False


def _close_settings():
    for name in _SETTINGS_APPS:
        subprocess.run(["pkill", "-x", name], capture_output=True)


def mac_guide(force=False):
    """Walks the person through the Mac privacy switches, one at a time, then says All set."""
    if OS != "Darwin" or not _guide_lock.acquire(blocking=False):
        return
    try:
        if not force and time.time() - _guide_last[0] < 600:
            return
        _guide_last[0] = time.time()
        need = [k for k in MAC_PANES if not mac_perm_now(k)]
        if not need:
            return
        for i, kind in enumerate(need, 1):
            step = ("Step %d of %d" % (i, len(need))) if len(need) > 1 else "One last step"
            lead = "Magic Hands is installed. Two quick clicks and your AI can use this Mac.\n\n" if i == 1 and len(need) > 1 else ("Step 1 done.\n\n" if i > 1 else "")
            text = "%s%s: let your AI %s.\n\nClick Open Settings, then turn ON the switch next to Magic Hands." % (lead, step, MAC_WHY[kind])
            _close_settings()
            if not _mac_dialog(text, "Open Settings"):
                return
            # macOS adds Magic Hands to the list and shows its own popup whose button opens the exact page.
            mac_perm_now(kind, ask=True)
            if not _settings_open(6):
                subprocess.run(["open", "x-apple.systempreferences:com.apple.preference.security?" + MAC_PANES[kind]],
                               capture_output=True, timeout=20)
            end = time.time() + 900
            while time.time() < end and not mac_perm_now(kind):
                time.sleep(1.5)
            if not mac_perm_now(kind):
                return
            print("permission on:", kind, flush=True)
            time.sleep(1.5)
            _close_settings()  # so the next step starts clean and our message is easy to see
        _mac_dialog("All set! Your AI can now use this Mac.\n\nGo back to ChatGPT or Claude and say: take a screenshot of my Mac.", "Done", wait=120)
    finally:
        _guide_lock.release()


def start_mac_guide(force=False):
    if OS == "Darwin":
        threading.Thread(target=mac_guide, args=(force,), daemon=True).start()


def capabilities():
    caps = {"agent": "magic-hands-" + VERSION, "os": OS.lower(),
            "actions": ["screenshot", "click", "type", "key", "sleep", "open_url"]}
    if OS == "Darwin":
        caps["mac_permissions"] = {k: mac_perm_now(k) for k in MAC_PANES}
        caps["mac_app"] = bool(os.environ.get("MH_APP"))
    return caps


def claim(code):
    r = call("claim", pairing_code=code.strip(), capabilities=capabilities())
    if not r.get("ok"):
        print("Pairing failed:", r.get("error"), "- ask your assistant for a fresh code and try again.")
        sys.exit(1)
    fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"device_id": r["device_id"], "device_token": r["device_token"], "name": r.get("name")}, f)
    print("Paired as", r.get("name"))


def loop(backend):
    with open(TOKEN_FILE) as f:
        tok = json.load(f)["device_token"]
    start_mac_guide(force=True)  # Mac: step-by-step help with the two privacy switches, if needed
    call("heartbeat", tok, capabilities=capabilities())
    idle, last_beat = 0, time.time()
    while True:
        if time.time() - last_beat > 120:
            call("heartbeat", tok, capabilities=capabilities())
            last_beat = time.time()
        r = call("poll", tok)
        if r.get("error") == "unauthorized_device":
            print("This computer was removed from Magic Hands. Stopping.", flush=True)
            time.sleep(120)  # the background service restarts the app; wait so a removed computer doesn't keep calling the server
            return
        cmd = r.get("command")
        if not cmd:
            idle += 1
            time.sleep(1.0 if idle < 30 else 2.0)
            continue
        idle = 0
        try:
            res = run_actions(backend, (cmd.get("arguments") or {}).get("actions") or [])
            call("complete", tok, command_id=cmd["id"], ok=True, result=res)
        except Exception as e:
            call("complete", tok, command_id=cmd["id"], ok=False, error=str(e)[:500])
            if OS == "Darwin":
                if all(mac_perm_now(k) for k in MAC_PANES):
                    mine = mac_permissions() or {}
                    if mine.get("screen_recording") is False or mine.get("accessibility") is False:
                        # Switched on after this copy started: macOS applies it only after a restart,
                        # so exit and let the background service start a fresh copy.
                        sys.exit(3)
                else:
                    start_mac_guide()


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--perm" and sys.argv[2] in ("accessibility", "screen_recording"):
        try:
            print(1 if mac_perm(sys.argv[2], ask=len(sys.argv) > 3) else 0)
        except Exception:
            print(0)
        return
    if len(sys.argv) == 2 and sys.argv[1] == "--guide":
        mac_guide(force=True)
        return
    if len(sys.argv) == 2 and sys.argv[1] == "--permissions":
        print(json.dumps(mac_permissions(prompt=True)))
        return
    if len(sys.argv) == 3 and sys.argv[1] == "--claim":
        claim(sys.argv[2])
        return
    if not os.path.exists(TOKEN_FILE):
        raise SystemExit("Not paired yet. Run: magic_hands_agent.py --claim YOUR_CODE")
    backend = make_backend()
    while True:
        try:
            loop(backend)
            return
        except Exception as e:
            print("agent error, retrying:", e)
            time.sleep(5)


if __name__ == "__main__":
    main()
