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
    RUN_AS_ROOT=""
    if [ "$(id -u)" -ne 0 ]; then
      if command -v sudo >/dev/null 2>&1; then RUN_AS_ROOT="sudo"; else
        echo "Please install:$MISSING as an administrator, then run this setup again."
        exit 1
      fi
    fi
    if command -v apt-get >/dev/null 2>&1; then
      echo "Installing the missing Linux packages..."
      $RUN_AS_ROOT apt-get update -qq
      $RUN_AS_ROOT apt-get install -y $MISSING
    elif command -v dnf >/dev/null 2>&1; then
      echo "Installing the missing Linux packages..."
      $RUN_AS_ROOT dnf install -y $MISSING
    else
      echo "Install these packages with your system package manager:$MISSING"
      echo "Then run this same setup command again."
      exit 1
    fi
    for t in python3 xdotool ffmpeg curl; do command -v "$t" >/dev/null 2>&1 || { echo "Still missing $t after installation."; exit 1; }; done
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
  if ! command -v python3 >/dev/null 2>&1; then
    echo "Magic Hands needs Python 3. Run: xcode-select --install   then run this same command again."
    exit 1
  fi
  mkdir -p "$DIR"
  python3 -m venv "$DIR/venv"
  "$DIR/venv/bin/python" -m pip install --quiet --upgrade pip >/dev/null 2>&1 || true
  "$DIR/venv/bin/python" -m pip install --quiet pyautogui pillow
  if [ -n "${MH_AGENT_SRC:-}" ]; then
    cp "$MH_AGENT_SRC" "$DIR/magic_hands_agent.py"
  else
    { curl -fsSL "$AGENT_URL" -o "$DIR/magic_hands_agent.py" || curl -fsSL "$BASE/magic_hands_agent.py" -o "$DIR/magic_hands_agent.py"; }
  fi
  "$DIR/venv/bin/python" "$DIR/magic_hands_agent.py" --claim "$CODE"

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
  echo "Done! Magic Hands is connected. Opening macOS Accessibility settings now..."
  ACCESS_URL="x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?Privacy_Accessibility"
  open "$ACCESS_URL" >/dev/null 2>&1 || open "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility" >/dev/null 2>&1 || true
  echo "Turn on the switch next to $NAME. Then return to the Magic Hands setup page for Screen Recording."

else
  echo "This script is for Mac and Linux. On Windows, ask your assistant for the Windows installer link."
  exit 1
fi
