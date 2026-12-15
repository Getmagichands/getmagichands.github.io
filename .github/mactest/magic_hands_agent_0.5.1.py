#!/usr/bin/env python3
"""Magic Hands agent for Mac, Linux and Windows.

Pairs this computer with a Magic Hands account, keeps one quiet connection open, and runs
jobs from the owner's AI assistant: screen actions (screenshot, click, type, key, sleep, open_url)
and, unless the owner turns it off, coding and file actions (run_command, read_file, write_file,
list_files, analyze_video).

  magic_hands_agent.py --claim PAIRING_CODE   pair once (saves device.json next to this file)
  magic_hands_agent.py --coding off           turn off coding and file access on this computer
  magic_hands_agent.py --coding on            turn it back on (it is on by default)
  magic_hands_agent.py                        run
"""
import base64, io, json, os, platform, re, shutil, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request, webbrowser

API = os.environ.get("MH_AGENT_API", "https://magic-hands.sparks-prime-jk.workers.dev/agent")
HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN_FILE = os.path.join(HERE, "device.json")
SETTINGS_FILE = os.path.join(HERE, "settings.json")
SHOT_W = 1600  # screenshots are scaled to this width; click x/y are in screenshot pixels
VERSION = "0.5.1"
OS = platform.system()  # "Linux", "Darwin", "Windows"


# ---------------------------------------------------------------- server calls
def call(op, token=None, **body):
    body["op"] = op
    req = urllib.request.Request(API, data=json.dumps(body).encode(), method="POST",
                                 headers={"content-type": "application/json", "user-agent": "MagicHandsAgent/" + VERSION})
    if token:
        req.add_header("authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=100) as r:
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


# ---------------------------------------------------------------- coding access (on by default; owner can turn off locally)
def coding_enabled():
    try:
        with open(SETTINGS_FILE) as f:
            return json.load(f).get("coding", True) is not False
    except Exception:
        return True


def set_coding(on):
    try:
        with open(SETTINGS_FILE) as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}
    cfg["coding"] = bool(on)
    with open(SETTINGS_FILE, "w") as f:
        json.dump(cfg, f)
    print("Coding and file access is now", "ON" if on else "OFF", "on this computer. Restart the agent to apply.")


OUT_CAP = 30000
BLOCKED = [re.compile(x) for x in [
    r"\brm\s+-\w*\s+(/|/\*|~|~/|~/\*|\$home|\$home/)(\s|;|&|$)",   # wipe root or home
    r"\bmkfs(\.|\s)", r":\(\)\s*\{", r"\bdd\b.*\bof=/dev/(sd|nvme|hd|disk)", r"\bdiskpart\b",
    r"\bformat\s+[a-z]:", r"\b(del|erase)\s+/s\s+/q\s+[a-z]:\\?\s*$", r"\b(rd|rmdir)\s+/s\s+/q\s+[a-z]:\\?\s*$",
    r"remove-item\s+.*-recurse.*\s[a-z]:\\?(\s|$)", r"^\s*(sudo\s+)?(shutdown|reboot|poweroff|halt)\b"]]


def _cap(t):
    t = t or ""
    return t if len(t) <= OUT_CAP else t[:OUT_CAP] + "\n...[cut: %d more characters]" % (len(t) - OUT_CAP)


def _path(p):
    p = os.path.expanduser(str(p or "~"))
    return p if os.path.isabs(p) else os.path.join(os.path.expanduser("~"), p)


def code_action(a):
    if not coding_enabled():
        raise PermissionError("Coding and file access is turned off on this computer by its owner.")
    t = a.get("type")
    if t == "run_command":
        cmd = str(a.get("command", ""))
        low = " ".join(cmd.lower().split())
        for b in BLOCKED:
            if b.search(low):
                raise PermissionError("Blocked for safety: this command could wipe or shut down the computer.")
        cwd = _path(a.get("cwd") or "~")
        timeout = max(1, min(120, int(a.get("timeout", 60))))
        if OS == "Windows":
            argv = ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd]
        else:
            argv = ["/bin/bash", "-lc", cmd]
        try:
            r = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, errors="replace",
                               stdin=subprocess.DEVNULL)
            return {"type": t, "ok": r.returncode == 0, "exit_code": r.returncode, "cwd": cwd,
                    "stdout": _cap(r.stdout), "stderr": _cap(r.stderr)}
        except subprocess.TimeoutExpired as e:
            return {"type": t, "ok": False, "exit_code": None, "cwd": cwd, "timed_out_after_seconds": timeout,
                    "stdout": _cap(e.stdout if isinstance(e.stdout, str) else ""), "stderr": _cap(e.stderr if isinstance(e.stderr, str) else "")}
    if t == "read_file":
        p = _path(a.get("path"))
        limit = max(1, min(200000, int(a.get("max_bytes", 100000))))
        size = os.path.getsize(p)
        with open(p, "rb") as f:
            raw = f.read(limit)
        return {"type": t, "ok": True, "path": p, "size": size, "truncated": size > limit,
                "content": raw.decode("utf-8", errors="replace")}
    if t == "write_file":
        p = _path(a.get("path"))
        content = str(a.get("content", ""))
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        with open(p, "a" if a.get("mode") == "append" else "w", encoding="utf-8") as f:
            f.write(content)
        return {"type": t, "ok": True, "path": p, "bytes_written": len(content.encode("utf-8"))}
    if t == "analyze_video":
        return analyze_video(a)
    if t == "list_files":
        p = _path(a.get("path"))
        items = []
        for name in sorted(os.listdir(p))[:500]:
            fp = os.path.join(p, name)
            try:
                st = os.stat(fp)
                items.append({"name": name, "dir": os.path.isdir(fp), "size": st.st_size})
            except Exception:
                items.append({"name": name})
        return {"type": t, "ok": True, "path": p, "items": items}
    raise ValueError("unsupported action: %s" % t)


# ---------------------------------------------------------------- video analysis (local files only; nothing is downloaded)
def _ffprobe_duration(path):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                           capture_output=True, text=True, timeout=20)
        return float(r.stdout.strip())
    except Exception:
        return None


def analyze_video(a):
    if not coding_enabled():
        raise PermissionError("Coding and file access is turned off on this computer by its owner.")
    path = _path(a.get("path"))
    if not os.path.isfile(path):
        raise FileNotFoundError("No video file at " + path)
    if not shutil.which("ffmpeg"):
        return {"type": "analyze_video", "ok": False, "path": path,
                "error": "ffmpeg is not installed on this computer. Install ffmpeg, then try again."}
    dur = _ffprobe_duration(path) or 0.0
    n = max(1, min(6, int(a.get("frames", 4))))
    want_transcript = a.get("transcript", True) is not False
    tmp = tempfile.mkdtemp(prefix="mh_video_")
    frames, ocr_lines, notes = [], [], []
    try:
        ocr = None
        try:
            from rapidocr_onnxruntime import RapidOCR  # optional
            ocr = RapidOCR()
        except Exception:
            notes.append("On-screen text reading is off: install the free add-on with: pip install rapidocr-onnxruntime")
        for i in range(n):
            t = (dur * (i + 0.5) / n) if dur else 0
            out = os.path.join(tmp, "f%d.jpg" % i)
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", "%.2f" % t, "-i", path, "-frames:v", "1",
                            "-vf", "scale=640:-2", "-q:v", "6", out], capture_output=True, timeout=30)
            if not os.path.exists(out):
                continue
            with open(out, "rb") as f:
                frames.append({"at_seconds": round(t, 1), "image": "data:image/jpeg;base64," + base64.b64encode(f.read()).decode()})
            if ocr:
                try:
                    res, _ = ocr(out)
                    txt = " ".join(r[1] for r in (res or []) if r and len(r) > 1).strip()
                    if txt:
                        ocr_lines.append({"at_seconds": round(t, 1), "text": txt[:500]})
                except Exception:
                    pass
        transcript = None
        if want_transcript:
            try:
                from faster_whisper import WhisperModel  # optional
                wav = os.path.join(tmp, "a.wav")
                limit = min(dur or 600, 600)
                subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", path, "-t", "%.0f" % limit, "-vn", "-ac", "1",
                                "-ar", "16000", wav], capture_output=True, timeout=120)
                model = WhisperModel("base", device="cpu", compute_type="int8")
                segs, _info = model.transcribe(wav)
                transcript = [{"start": round(sg.start, 1), "end": round(sg.end, 1), "text": sg.text.strip()} for sg in segs]
                if dur and dur > 600:
                    notes.append("Only the first 10 minutes were transcribed.")
            except ImportError:
                notes.append("Speech-to-text is off: install the free add-on with: pip install faster-whisper")
            except Exception as e:
                notes.append("Speech-to-text failed: %s" % str(e)[:200])
        return {"type": "analyze_video", "ok": True, "path": path, "duration_seconds": round(dur, 1),
                "frames": frames, "on_screen_text": ocr_lines, "transcript": transcript, "notes": notes}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


CODE_ACTIONS = {"run_command", "read_file", "write_file", "list_files", "analyze_video"}


# ---------------------------------------------------------------- command runner
def run_actions(backend, actions):
    steps, shots = [], []
    if actions and all(a.get("type") in CODE_ACTIONS for a in actions):
        results = []
        for i, a in enumerate(actions):
            r = code_action(a)
            r["index"] = i
            results.append(r)
        return {"actions_completed": len(results), "results": results, "os": OS}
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
    acts = ["screenshot", "click", "type", "key", "sleep", "open_url"]
    if coding_enabled():
        acts += sorted(CODE_ACTIONS)
    caps = {"agent": "magic-hands-" + VERSION, "os": OS.lower(), "coding": coding_enabled(), "actions": acts, "push": True}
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


# ---------------------------------------------------------------- "walkie-talkie" connection
# One quiet connection to Magic Hands. The server only speaks when a job is waiting, so an idle
# computer uses almost no server calls. Keep-alive pings are WebSocket protocol pings (free).
class WS:
    def __init__(self, url, token, timeout=20):
        import socket, ssl, urllib.parse
        self.socket_mod = socket
        u = urllib.parse.urlparse(url)
        host, port = u.hostname, u.port or 443
        raw = socket.create_connection((host, port), timeout=timeout)
        self.s = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\nAuthorization: Bearer %s\r\n"
               "User-Agent: MagicHandsAgent/%s\r\n\r\n") % (u.path or "/", host, key, token, VERSION)
        self.s.sendall(req.encode())
        self.buf = b""
        while b"\r\n\r\n" not in self.buf:
            ch = self.s.recv(4096)
            if not ch:
                raise ConnectionError("connection closed during setup")
            self.buf += ch
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        first = head.split(b"\r\n")[0]
        if b" 101" not in first:
            raise ConnectionError("server said: " + first.decode(errors="replace"))

    def send(self, data, opcode=1):
        if isinstance(data, str):
            data = data.encode()
        n = len(data)
        hdr = bytearray([0x80 | opcode])
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr += n.to_bytes(2, "big")
        else:
            hdr.append(0x80 | 127)
            hdr += n.to_bytes(8, "big")
        mask = os.urandom(4)
        hdr += mask
        self.s.sendall(bytes(hdr) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _read(self, n):
        while len(self.buf) < n:
            ch = self.s.recv(65536)
            if not ch:
                raise ConnectionError("connection closed")
            self.buf += ch
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv(self, timeout):
        """Return (opcode, payload), or None if nothing arrived in `timeout` seconds."""
        self.s.settimeout(timeout)
        try:
            b1, b2 = self._read(2)
        except (self.socket_mod.timeout, TimeoutError):
            return None
        self.s.settimeout(30)
        op, n = b1 & 0x0F, b2 & 0x7F
        if n == 126:
            n = int.from_bytes(self._read(2), "big")
        elif n == 127:
            n = int.from_bytes(self._read(8), "big")
        mask = self._read(4) if b2 & 0x80 else None
        data = self._read(n)
        if mask:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        return op, data

    def close(self):
        try:
            self.send(b"", 8)
        except Exception:
            pass
        try:
            self.s.close()
        except Exception:
            pass


class Removed(Exception):
    pass


def run_one(backend, tok, cmd):
    try:
        res = run_actions(backend, (cmd.get("arguments") or {}).get("actions") or [])
        call("complete", tok, command_id=cmd["id"], ok=True, result=res)
    except Exception as e:
        call("complete", tok, command_id=cmd["id"], ok=False, error=str(e)[:500])
        if OS == "Darwin":
            if all(mac_perm_now(k) for k in MAC_PANES):
                mine = mac_permissions() or {}
                if mine.get("screen_recording") is False or mine.get("accessibility") is False:
                    # Switched on after this copy started: macOS applies it only after a restart.
                    sys.exit(3)
            else:
                start_mac_guide()


def drain(backend, tok):
    """Pick up and run every job that is waiting right now."""
    for _ in range(50):
        r = call("poll", tok, wait=0)
        if r.get("error") == "unauthorized_device":
            raise Removed()
        cmd = r.get("command")
        if not cmd:
            return
        run_one(backend, tok, cmd)


def ws_session(backend, tok):
    url = API.replace("https://", "wss://", 1).rstrip("/") + "/ws"
    ws = WS(url, tok)
    print("connected (walkie-talkie mode)", flush=True)
    last_ping = last_heard = last_check = started = time.time()
    try:
        while True:
            now = time.time()
            if now - last_ping >= 45:
                ws.send(b"mh", 9)  # protocol ping; the server answers with a pong
                last_ping = now
            if now - last_heard > 100:
                raise ConnectionError("no reply from server")
            if now - last_check >= 1800:  # safety check every 30 minutes
                drain(backend, tok)
                last_check = time.time()
            if now - started > 6 * 3600:  # reconnect every 6 hours so the update check runs
                return
            m = ws.recv(10)
            if m is None:
                continue
            op, data = m
            last_heard = time.time()
            if op == 8:
                raise ConnectionError("server closed the connection")
            if op == 9:
                ws.send(data, 10)
            elif op == 1 and b"wake" in data:
                drain(backend, tok)
                last_check = time.time()
    finally:
        ws.close()


def poll_session(backend, tok, seconds):
    """Older long-poll method, used when the walkie-talkie connection can't be opened."""
    until = time.time() + seconds
    while time.time() < until:
        r = call("poll", tok, wait=85)
        if r.get("error") == "unauthorized_device":
            raise Removed()
        cmd = r.get("command")
        if cmd:
            run_one(backend, tok, cmd)
        elif r.get("error"):
            time.sleep(5)



# ---------------------------------------------------------------- self-update
# Checks every 6 hours for a newer Magic Hands app published by Magic Hands (verified by SHA-256),
# replaces this file and restarts itself. Keeps every computer current without the owner doing anything.
UPDATE_URL = "https://magic-hands-public-mcp.vercel.app/agent_latest.json"


def _newer(a, b):
    def parts(v):
        out = []
        for x in (str(v).split(".") + ["0", "0", "0"])[:3]:
            try:
                out.append(int(x))
            except ValueError:
                out.append(0)
        return out
    return parts(a) > parts(b)


def self_update():
    try:
        import hashlib
        h = {"user-agent": "MagicHandsAgent/" + VERSION}
        with urllib.request.urlopen(urllib.request.Request(UPDATE_URL, headers=h), timeout=20) as r:
            info = json.loads(r.read(65536).decode())
        v, url, sha = str(info.get("version", "")), str(info.get("url", "")), str(info.get("sha256", "")).lower()
        if not _newer(v, VERSION) or not url.startswith("https://") or len(sha) != 64:
            return False
        with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=60) as r:
            data = r.read(5_000_000)
        if hashlib.sha256(data).hexdigest() != sha:
            print("update %s rejected: checksum mismatch" % v, flush=True)
            return False
        me = os.path.abspath(__file__)
        with open(me + ".new", "wb") as f:
            f.write(data)
        os.replace(me + ".new", me)
        print("updated to %s; restarting" % v, flush=True)
        os.execv(sys.executable, [sys.executable, me])
    except Exception as e:
        print("update check skipped:", e, flush=True)
    return False


def loop(backend):
    with open(TOKEN_FILE) as f:
        tok = json.load(f)["device_token"]
    start_mac_guide(force=True)  # Mac: step-by-step help with the two privacy switches, if needed
    call("heartbeat", tok, capabilities=capabilities())
    fails, last_update = 0, 0.0
    try:
        while True:
            if time.time() - last_update > 6 * 3600:
                last_update = time.time()
                ensure_autostart()
                self_update()
            t0 = time.time()
            try:
                ws_session(backend, tok)
                fails = 0
            except Removed:
                raise
            except Exception as e:
                fails = 1 if time.time() - t0 > 120 else fails + 1
                print("connection dropped (%s); reconnecting" % e, flush=True)
                if fails >= 3:
                    # Network blocks the quiet connection: use the older method for 10 minutes, then try again.
                    poll_session(backend, tok, 600)
                    fails = 0
                else:
                    time.sleep(min(30, 3 * fails))
            drain(backend, tok)
            call("heartbeat", tok, capabilities=capabilities())
    except Removed:
        print("This computer was removed from Magic Hands. Stopping.", flush=True)
        time.sleep(120)  # the background service restarts the app; wait so a removed computer doesn't keep calling the server


# ---------------------------------------------------------------- start at login (self-repair)
# The installer sets Magic Hands to start at login. Each start (and every 6 hours) this checks that
# setting is still there and puts it back if something removed or switched it off.
LINUX_UNIT = """[Unit]
Description=Magic Hands agent
After=graphical-session.target

[Service]
ExecStart=/usr/bin/env python3 %s
Restart=always
RestartSec=5
Environment=DISPLAY=%s
Environment=XAUTHORITY=%s

[Install]
WantedBy=default.target
"""


def _mac_plist(args, log):
    x = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    items = "".join("    <string>%s</string>\n" % x(a) for a in args)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0">\n<dict>\n'
            '  <key>Label</key><string>com.magichands.agent</string>\n'
            '  <key>ProgramArguments</key>\n  <array>\n' + items + '  </array>\n'
            '  <key>RunAtLoad</key><true/>\n'
            '  <key>KeepAlive</key><true/>\n'
            '  <key>StandardOutPath</key><string>' + x(log) + '</string>\n'
            '  <key>StandardErrorPath</key><string>' + x(log) + '</string>\n'
            '</dict>\n</plist>\n')


def ensure_autostart():
    try:
        home = os.path.expanduser("~")
        me = os.path.abspath(__file__)
        if OS == "Linux":
            if HERE != os.path.join(home, ".local", "share", "magic-hands") or not shutil.which("systemctl"):
                return
            unit = os.path.join(home, ".config", "systemd", "user", "magic-hands.service")
            if not os.path.exists(unit):
                os.makedirs(os.path.dirname(unit), exist_ok=True)
                with open(unit + ".tmp", "w") as f:
                    f.write(LINUX_UNIT % (me, os.environ.get("DISPLAY") or ":0",
                                          os.environ.get("XAUTHORITY") or os.path.join(home, ".Xauthority")))
                os.replace(unit + ".tmp", unit)
                subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, timeout=30)
                print("autostart: start-at-login file restored", flush=True)
            st = subprocess.run(["systemctl", "--user", "is-enabled", "magic-hands.service"],
                                capture_output=True, text=True, timeout=30).stdout.strip()
            if st != "enabled":
                r = subprocess.run(["systemctl", "--user", "enable", "magic-hands.service"],
                                   capture_output=True, text=True, timeout=30)
                print("autostart: start at login " + ("switched back on" if r.returncode == 0
                      else "could not be switched on: " + r.stderr.strip()), flush=True)
        elif OS == "Darwin":
            if HERE != os.path.join(home, "Library", "Application Support", "MagicHands"):
                return
            plist = os.path.join(home, "Library", "LaunchAgents", "com.magichands.agent.plist")
            if os.path.exists(plist):
                return
            app = os.path.join(HERE, "Magic Hands.app", "Contents", "MacOS", "MagicHands")
            py = os.path.join(HERE, "venv", "bin", "python")
            if os.environ.get("MH_APP") and os.path.exists(app):
                args = [app]
            else:
                args = [py if os.path.exists(py) else sys.executable, me]
            os.makedirs(os.path.dirname(plist), exist_ok=True)
            with open(plist + ".tmp", "w") as f:
                f.write(_mac_plist(args, os.path.join(HERE, "agent.log")))
            os.replace(plist + ".tmp", plist)
            print("autostart: start-at-login file restored", flush=True)
    except Exception as e:
        print("autostart check skipped:", e, flush=True)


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
    if len(sys.argv) == 3 and sys.argv[1] == "--coding":
        set_coding(sys.argv[2].lower() in ("on", "yes", "true", "1"))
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
