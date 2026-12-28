#!/usr/bin/env bash
# Magic Hands setup for Mac and Linux.
# Usage: curl -fsSL https://getmagichands.github.io/install.sh | bash -s -- YOUR_PAIRING_CODE
set -euo pipefail

BASE="https://getmagichands.github.io"
AGENT_URL="https://magic-hands-public-mcp.vercel.app/agent.py"
CODE="${1:-}"
if [ -z "$CODE" ]; then
  read -r -p "Paste your Magic Hands pairing code: " CODE < /dev/tty
fi
if [ -z "$CODE" ]; then
  echo "No pairing code. Ask your assistant to connect this computer with Magic Hands to get one."
  exit 1
fi

OS="$(uname -s)"
echo "Setting up Magic Hands on $OS..."

if [ "$OS" = "Linux" ]; then
  DIR="$HOME/.local/share/magic-hands"
  MISSING=""
  for t in python3 xdotool ffmpeg curl; do command -v "$t" >/dev/null 2>&1 || MISSING="$MISSING $t"; done
  if [ -n "$MISSING" ]; then
    echo "Magic Hands needs:$MISSING"
    echo "Install with: sudo apt install$MISSING   (Fedora: sudo dnf install$MISSING)"
    echo "Then run this same command again."
    exit 1
  fi
  if [ "${XDG_SESSION_TYPE:-x11}" = "wayland" ]; then
    echo "Heads up: Magic Hands on Linux needs an X11 (Xorg) session. On Wayland, pick an Xorg session at the login screen."
  fi
  mkdir -p "$DIR"
  { curl -fsSL "$AGENT_URL" -o "$DIR/magic_hands_agent.py" || curl -fsSL "$BASE/magic_hands_agent.py" -o "$DIR/magic_hands_agent.py"; }
  python3 "$DIR/magic_hands_agent.py" --claim "$CODE"
  UNIT_DIR="$HOME/.config/systemd/user"
  mkdir -p "$UNIT_DIR"
  cat > "$UNIT_DIR/magic-hands.service" <<EOF
[Unit]
Description=Magic Hands agent
After=graphical-session.target

[Service]
ExecStart=/usr/bin/env python3 $DIR/magic_hands_agent.py
Restart=always
RestartSec=5
Environment=DISPLAY=${DISPLAY:-:0}
Environment=XAUTHORITY=${XAUTHORITY:-$HOME/.Xauthority}

[Install]
WantedBy=default.target
EOF
  systemctl --user daemon-reload
  systemctl --user enable magic-hands.service >/dev/null 2>&1
  systemctl --user restart magic-hands.service
  echo "Done. This computer is connected to Magic Hands and starts automatically when you log in."

elif [ "$OS" = "Darwin" ]; then
  DIR="$HOME/Library/Application Support/MagicHands"
  APP_URL="${MH_APP_URL:-https://getmagichands.github.io/mac/MagicHands-mac.zip}"
  APP_SHA="${MH_APP_SHA:-d9f9fcbe79a5fbb3c14ed926a4f6f34f01c01782fbe525adea03643e018c9ea0}"
  mkdir -p "$DIR"
  # Step log (Dec 23): if setup stops, send only which step stopped and the macOS version. No names, files or codes.
  STEP="start"; OSV="$(sw_vers -productVersion 2>/dev/null | tr -c '0-9\n' '_')"
  note() { curl -fsS -m 5 -X POST "https://magic-hands-public-mcp.vercel.app/api/hit" --data "{\"p\":\"/mac-install\",\"e\":\"$1_$OSV\"}" >/dev/null 2>&1 || true; }
  stopped() { note "mac_stopped_$STEP"; echo ""; echo "Setup stopped at: $STEP. Please run the same command one more time. If it stops again, go to $BASE/support"; }
  trap stopped ERR
  note mac_started
  # Every Mac has a fake "python3" that only opens a big "install developer tools" window, and then setup stopped.
  # Use the Mac's Python only if it is real. If not, get a small private copy (23 MB) that lives in the Magic Hands folder.
  real_python() {
    local p
    p="$(command -v python3 2>/dev/null)" || return 1
    if [ "$p" = "/usr/bin/python3" ] && ! xcode-select -p >/dev/null 2>&1; then return 1; fi
    "$p" -c 'import sys, venv, ensurepip; sys.exit(sys.version_info < (3, 8))' >/dev/null 2>&1 || return 1
    echo "$p"
  }
  OWN=""; LOG="$DIR/setup.log"
  get_python() {
    STEP="get_python"
    echo "Getting your Mac ready. This takes about a minute..."
    case "$(uname -m)" in
      arm64) CPU="aarch64"; PY_SHA="608715a9847420a9928bdf8d2fb8138b85fdd688880a5f957c25513160597255" ;;
      *) CPU="x86_64"; PY_SHA="c6383b7e07bfda82bde259e716b1a66b57e794601bc883c4a60a14d5685fa995" ;;
    esac
    curl -fL --retry 3 --progress-bar "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.12.16%2B20261215-$CPU-apple-darwin-install_only_stripped.tar.gz" -o "$DIR/python.tar.gz" || return 1
    STEP="check_python"
    [ "$(shasum -a 256 "$DIR/python.tar.gz" | cut -d' ' -f1)" = "$PY_SHA" ] || return 1
    rm -rf "$DIR/python" "$DIR/venv" || return 1
    tar -xzf "$DIR/python.tar.gz" -C "$DIR" || return 1
    rm -f "$DIR/python.tar.gz"
    PY="$DIR/python/bin/python3"; OWN=1
    note mac_got_python
  }
  get_parts() {
    STEP="venv"
    "$PY" -m venv "$DIR/venv" >"$LOG" 2>&1 || return 1
    STEP="parts"
    "$DIR/venv/bin/python" -m pip $1 install --quiet --upgrade pip >/dev/null 2>&1 || true
    "$DIR/venv/bin/python" -m pip $1 install --quiet pyautogui pillow >"$LOG" 2>&1 || return 1
  }
  # One word for why it stopped, so it can be fixed. The message itself never leaves this Mac.
  why() {
    if grep -qiE "no space left" "$LOG"; then echo disk
    elif grep -qiE "'--user' install|virtualenv" "$LOG"; then echo config
    elif grep -qiE "certificate|SSLError" "$LOG"; then echo ssl
    elif grep -qiE "timed out|NewConnectionError|connection (broken|refused|aborted|reset)|name resolution|nodename nor servname|proxy" "$LOG"; then echo net
    elif grep -qiE "clang|xcrun|xcode|failed to build|building wheel|subprocess-exited" "$LOG"; then echo build
    elif grep -qiE "no matching distribution" "$LOG"; then echo nomatch
    elif grep -qiE "permission denied|not permitted" "$LOG"; then echo perm
    else echo other; fi
  }
  if ! PY="$(real_python)"; then get_python || { stopped; exit 1; }; fi
  if ! get_parts ""; then
    # The Mac's own Python or its settings got in the way: start clean with our own copy and no outside settings.
    note "mac_retry_$(why)_py$("$PY" -c 'import sys; print("%d_%d" % sys.version_info[:2])' 2>/dev/null || true)"
    unset PYTHONPATH PYTHONHOME PYTHONSTARTUP || true
    export PIP_CONFIG_FILE=/dev/null
    rm -rf "$DIR/venv"
    if [ -z "$OWN" ]; then get_python || { stopped; exit 1; }; fi
    get_parts --isolated || { STEP="${STEP}_$(why)"; stopped; exit 1; }
  fi
  rm -f "$LOG"
  STEP="download"
  if [ -n "${MH_AGENT_SRC:-}" ]; then
    cp "$MH_AGENT_SRC" "$DIR/magic_hands_agent.py"
  # Mac version with a second address, for networks that block the first one. If it can't be downloaded or read here, use the usual file.
  elif curl -fsSL "$BASE/magic_hands_agent_mac.py" -o "$DIR/agent_mac.new" && "$DIR/venv/bin/python" -c 'import ast, sys; ast.parse(open(sys.argv[1], encoding="utf-8").read())' "$DIR/agent_mac.new" >/dev/null 2>&1; then
    mv -f "$DIR/agent_mac.new" "$DIR/magic_hands_agent.py"
  else
    rm -f "$DIR/agent_mac.new"
    { curl -fsSL "$AGENT_URL" -o "$DIR/magic_hands_agent.py" || curl -fsSL "$BASE/magic_hands_agent.py" -o "$DIR/magic_hands_agent.py"; }
  fi
  STEP="connect"
  "$DIR/venv/bin/python" "$DIR/magic_hands_agent.py" --claim "$CODE"
  STEP="app"

  # The small Magic Hands app makes the Mac's privacy lists say "Magic Hands" instead of "Python".
  APP="$DIR/Magic Hands.app"
  RUN=("$DIR/venv/bin/python" "$DIR/magic_hands_agent.py")
  NAME="Python"
  if curl -fsSL "$APP_URL" -o "$DIR/app.zip" 2>/dev/null && [ "$(shasum -a 256 "$DIR/app.zip" | cut -d' ' -f1)" = "$APP_SHA" ]; then
    rm -rf "$APP"
    if ditto -x -k "$DIR/app.zip" "$DIR" && codesign --verify "$APP" >/dev/null 2>&1; then
      RUN=("$APP/Contents/MacOS/MagicHands")
      NAME="Magic Hands"
    fi
  fi
  rm -f "$DIR/app.zip"

  PLIST="$HOME/Library/LaunchAgents/com.magichands.agent.plist"
  mkdir -p "$HOME/Library/LaunchAgents"
  write_plist() {
    {
      echo '<?xml version="1.0" encoding="UTF-8"?>'
      echo '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">'
      echo '<plist version="1.0">'
      echo '<dict>'
      echo '  <key>Label</key><string>com.magichands.agent</string>'
      echo '  <key>ProgramArguments</key>'
      echo '  <array>'
      for a in "$@"; do echo "    <string>$a</string>"; done
      echo '  </array>'
      echo '  <key>RunAtLoad</key><true/>'
      echo '  <key>KeepAlive</key><true/>'
      echo "  <key>StandardOutPath</key><string>$DIR/agent.log</string>"
      echo "  <key>StandardErrorPath</key><string>$DIR/agent.log</string>"
      echo '</dict>'
      echo '</plist>'
    } > "$PLIST"
    launchctl unload "$PLIST" >/dev/null 2>&1 || true
    launchctl load "$PLIST"
  }
  write_plist "${RUN[@]}"
  if [ "$NAME" = "Magic Hands" ]; then
    sleep 5
    if ! pgrep -f "$DIR/magic_hands_agent.py" >/dev/null 2>&1; then
      # The app could not start on this Mac: run Magic Hands directly instead.
      NAME="Python"
      write_plist "$DIR/venv/bin/python" "$DIR/magic_hands_agent.py"
    fi
  fi
  echo ""
  note mac_done
  echo "Done! A Magic Hands window is popping up now."
  echo "Click Open Settings and turn on the switch next to $NAME. Two quick clicks and you're set."

else
  echo "This script is for Mac and Linux. On Windows, ask your assistant for the Windows installer link."
  exit 1
fi
