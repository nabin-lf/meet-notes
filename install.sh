#!/bin/bash
# Sets up Meet Notes on this Mac. Safe to run again: it updates the program and
# keeps your name, word list, recordings and notes.
#   ./install.sh             install or update, then start the server
#   ./install.sh --no-start  copy the files only
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
DIR="$HOME/.local/share/meet-notes"
MODEL="$DIR/models/ggml-large-v3-q5_0.bin"
SIZE=1081140203
LABEL=local.meet-notes
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
export PATH="/opt/homebrew/bin:$HOME/.local/bin:$PATH"

[ "$(uname -sm)" = "Darwin arm64" ] || { echo "This needs an Apple Silicon Mac."; exit 1; }
command -v brew >/dev/null || { echo "Install Homebrew first: https://brew.sh"; exit 1; }

echo "1/5 Whisper and audio tools"
command -v whisper-server >/dev/null || brew install whisper-cpp
command -v ffmpeg >/dev/null || brew install ffmpeg
[ -x /opt/homebrew/bin/python3 ] || brew install python
command -v claude >/dev/null || echo "    Claude Code is missing. Recording works, but no English notes until you install it and sign in."

echo "2/5 Program files"
mkdir -p "$DIR/models"
if [ "$SRC" != "$DIR" ]; then
  mkdir -p "$DIR/extension"
  cp "$SRC/helper.py" "$SRC/viewer.py" "$SRC/README.md" "$SRC/install.sh" "$DIR/"
  cp "$SRC"/extension/* "$DIR/extension/"
  [ -f "$DIR/words.txt" ] || cp "$SRC/words.txt" "$DIR/"
  [ -f "$DIR/fixes.txt" ] || cp "$SRC/fixes.txt" "$DIR/"
  [ -f "$DIR/names.txt" ] || cp "$SRC/names.txt" "$DIR/"
fi

echo "3/5 Your name"
if [ ! -s "$DIR/name.txt" ]; then
  read -r -p "    Your name exactly as Google Meet shows it: " NAME
  [ -n "$NAME" ] || { echo "A name is needed."; exit 1; }
  printf '%s\n' "$NAME" > "$DIR/name.txt"
fi
echo "    $(cat "$DIR/name.txt")"

echo "4/5 Speech model (1.1 GB, once)"
if [ "$(stat -Lf %z "$MODEL" 2>/dev/null || echo 0)" != "$SIZE" ]; then
  curl -fL -C - -o "$MODEL.part" https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-q5_0.bin
  [ "$(stat -f %z "$MODEL.part")" = "$SIZE" ] || { echo "The download is incomplete. Run this again."; exit 1; }
  mv "$MODEL.part" "$MODEL"
fi

echo "5/5 Server"
mkdir -p "$(dirname "$PLIST")"
cat > "$PLIST" <<XML
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>/opt/homebrew/bin/python3</string><string>$DIR/helper.py</string></array>
  <key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>/opt/homebrew/bin:$HOME/.local/bin:/usr/bin:/bin</string><key>HOME</key><string>$HOME</string></dict>
  <key>StandardErrorPath</key><string>$DIR/helper.log</string>
</dict></plist>
XML
[ "${1:-}" = "--no-start" ] && { echo "Files are ready. The server was not started."; exit 0; }
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
sleep 1
launchctl bootstrap "gui/$(id -u)" "$PLIST"
for _ in $(seq 1 15); do
  sleep 1
  if curl -fs http://127.0.0.1:47823/status >/dev/null; then
    echo
    echo "The server is running: http://127.0.0.1:47823/"
    echo "Last step: open dia://extensions or chrome://extensions, turn on Developer mode,"
    echo "click Load unpacked and choose: $DIR/extension"
    exit 0
  fi
done
echo "The server did not answer. See $DIR/helper.log"; exit 1
