#!/bin/bash
# Mac start-at-login test for Magic Hands. Talks to a fake local server only.
set -u
R=0
ok(){ echo "::notice title=PASS::$*"; echo "PASS: $*" >> "$GITHUB_STEP_SUMMARY"; }
bad(){ echo "::error title=FAIL::$*"; echo "FAIL: $*" >> "$GITHUB_STEP_SUMMARY"; R=1; }
info(){ echo "::notice title=INFO::$*"; echo "INFO: $*" >> "$GITHUB_STEP_SUMMARY"; }
HERE="$(cd "$(dirname "$0")" && pwd)"
AGENT="$HERE/magic_hands_agent_0.5.1.py"
DIR="$HOME/Library/Application Support/MagicHands"
PLIST="$HOME/Library/LaunchAgents/com.magichands.agent.plist"
info "macOS $(sw_vers -productVersion), agent sha $(shasum -a 256 "$AGENT" | cut -c1-12)"
# Keep every call away from the real Magic Hands servers.
echo "127.0.0.1 magic-hands.sparks-prime-jk.workers.dev magic-hands-public-mcp.vercel.app" | sudo tee -a /etc/hosts >/dev/null
cat > /tmp/fake.py <<'PY'
import json, http.server
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("content-length") or 0); b = json.loads(self.rfile.read(n) or b"{}")
        r = {"ok": True, "device_id": "ci-test", "device_token": "ci-test", "name": "CI Mac"} if b.get("op") == "claim" else {"ok": True}
        d = json.dumps(r).encode(); self.send_response(200); self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(d))); self.end_headers(); self.wfile.write(d)
    def do_GET(self):
        self.send_response(404); self.end_headers()
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("127.0.0.1", 8765), H).serve_forever()
PY
python3 /tmp/fake.py & sleep 2
export MH_AGENT_API=http://127.0.0.1:8765/agent
launchctl setenv MH_AGENT_API "$MH_AGENT_API"
curl -fsSL https://getmagichands.github.io/install.sh -o /tmp/install.sh
info "live installer sha $(shasum -a 256 /tmp/install.sh | cut -c1-12)"
MH_AGENT_SRC="$AGENT" bash /tmp/install.sh CITEST 2>&1 | tail -5
pid(){ launchctl list com.magichands.agent 2>/dev/null | awk -F'= ' '/"PID"/{gsub(/;/,"",$2);print $2}'; }
waitpid(){ for i in $(seq 1 30); do p=$(pid); [ -n "$p" ] && [ "$p" != "$1" ] && { echo "$p"; return; }; sleep 1; done; echo ""; }
# 1. Installer sets start at login
if [ -f "$PLIST" ] && plutil -lint "$PLIST" >/dev/null; then ok "installer wrote the start-at-login file"; else bad "no start-at-login file after install"; fi
plutil -extract RunAtLoad raw "$PLIST" 2>/dev/null | grep -q true && ok "starts at login (RunAtLoad on)" || bad "RunAtLoad not on"
plutil -extract KeepAlive raw "$PLIST" 2>/dev/null | grep -q true && ok "restarts if it stops (KeepAlive on)" || bad "KeepAlive not on"
info "runs: $(plutil -extract ProgramArguments.0 raw "$PLIST")"
P1=$(waitpid ""); [ -n "$P1" ] && ok "macOS is running it in the background (pid $P1)" || bad "not running after install"
cp "$PLIST" /tmp/plist.install
sleep 8
# 2. Crash: kill it, macOS should bring it back
kill -9 "$P1" 2>/dev/null; P2=$(waitpid "$P1"); [ -n "$P2" ] && ok "killed it, macOS restarted it (pid $P2)" || bad "did not come back after being killed"
# 3. Update: replace the program file the way the updater does, then restart
python3 - "$DIR/magic_hands_agent.py" <<'PY'
import os, sys
me = sys.argv[1]; d = open(me, "rb").read() + b"\n# simulated update\n"
open(me + ".new", "wb").write(d); os.replace(me + ".new", me)
PY
sleep 1; kill -9 "$P2" 2>/dev/null; P3=$(waitpid "$P2")
if [ -n "$P3" ] && cmp -s "$PLIST" /tmp/plist.install; then ok "after an update the start-at-login file is unchanged and it is running (pid $P3)"; else bad "update broke start at login"; fi
sleep 8
# 4. Self-repair: delete the start-at-login file, restart, the agent puts it back
rm -f "$PLIST"; kill -9 "$P3" 2>/dev/null; P4=$(waitpid "$P3")
for i in $(seq 1 30); do [ -f "$PLIST" ] && break; sleep 1; done
if [ -f "$PLIST" ]; then
  ok "start-at-login file was deleted and the agent put it back"
  cmp -s "$PLIST" /tmp/plist.install && ok "restored file is identical to the installer's" || { bad "restored file differs from the installer's"; diff /tmp/plist.install "$PLIST"; }
else bad "start-at-login file was not restored"; fi
# 5. Fresh launchd load of the restored file (what happens at the next login)
launchctl unload "$PLIST" 2>/dev/null; sleep 2; launchctl load "$PLIST"; P5=$(waitpid "")
[ -n "$P5" ] && ok "loading the restored file starts it, as at login (pid $P5)" || bad "restored file did not start it"
grep -q "autostart: start-at-login file restored" "$DIR/agent.log" && ok "agent log shows the repair" || info "repair line not in log"
info "NOT tested: a real Mac reboot or log-out/log-in"
echo "--- agent log tail"; tail -20 "$DIR/agent.log"
exit $R
