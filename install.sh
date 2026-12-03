#!/usr/bin/env bash
# Magic Hands setup for Mac and Linux.
# Usage: curl -fsSL https://getmagichands.github.io/install.sh | bash -s -- YOUR_PAIRING_CODE
set -euo pipefail

BASE="https://getmagichands.github.io"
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
  curl -fsSL "$BASE/magic_hands_agent.py" -o "$DIR/magic_hands_agent.py"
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
  if ! command -v python3 >/dev/null 2>&1; then
    echo "Magic Hands needs Python 3. Run: xcode-select --install   then run this same command again."
    exit 1
  fi
  mkdir -p "$DIR"
  python3 -m venv "$DIR/venv"
  "$DIR/venv/bin/python" -m pip install --quiet --upgrade pip >/dev/null 2>&1 || true
  "$DIR/venv/bin/python" -m pip install --quiet pyautogui pillow
  curl -fsSL "$BASE/magic_hands_agent.py" -o "$DIR/magic_hands_agent.py"
  "$DIR/venv/bin/python" "$DIR/magic_hands_agent.py" --claim "$CODE"
  PLIST="$HOME/Library/LaunchAgents/com.magichands.agent.plist"
  mkdir -p "$HOME/Library/LaunchAgents"
  cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.magichands.agent</string>
  <key>ProgramArguments</key>
  <array>
    <string>$DIR/venv/bin/python</string>
    <string>$DIR/magic_hands_agent.py</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$DIR/agent.log</string>
  <key>StandardErrorPath</key><string>$DIR/agent.log</string>
</dict>
</plist>
EOF
  launchctl unload "$PLIST" >/dev/null 2>&1 || true
  launchctl load "$PLIST"
  echo ""
  echo "Done. Last step, about 20 seconds:"
  echo "Your Mac will pop up two Allow requests for Magic Hands (it shows up as Python)."
  echo "On each one, click Open System Settings and switch Python ON:"
  echo "  1. Screen Recording   (lets your AI see the screen)"
  echo "  2. Accessibility      (lets your AI click and type)"
  echo "No popup? Open System Settings > Privacy & Security, find both lists and turn on Python."
  echo "If Python is not listed, click + and add: $DIR/venv/bin/python"
  open "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture" >/dev/null 2>&1 || true

else
  echo "This script is for Mac and Linux. On Windows, ask your assistant for the Windows installer link."
  exit 1
fi
