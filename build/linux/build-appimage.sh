#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

python -m PyInstaller --clean --noconfirm build/pyinstaller/twitch-chat-recorder.spec

APPDIR="$ROOT/build/AppDir"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin" "$APPDIR/usr/share/icons/hicolor/scalable/apps"
cp dist/twitch-chat-recorder "$APPDIR/usr/bin/twitch-chat-recorder"
cp build/linux/twitch-chat-recorder.desktop "$APPDIR/"
cp build/icons/twitch-chat-recorder.svg "$APPDIR/usr/share/icons/hicolor/scalable/apps/twitch-chat-recorder.svg"
cp build/icons/twitch-chat-recorder.svg "$APPDIR/twitch-chat-recorder.svg"
ln -s twitch-chat-recorder.svg "$APPDIR/.DirIcon"
cp build/linux/AppRun "$APPDIR/AppRun"
chmod +x "$APPDIR/AppRun"

if [[ ! -x "$ROOT/tools/appimagetool-x86_64.AppImage" ]]; then
  mkdir -p "$ROOT/tools"
  curl -fL --retry 3 \
    https://github.com/AppImage/AppImageKit/releases/download/continuous/appimagetool-x86_64.AppImage \
    -o "$ROOT/tools/appimagetool-x86_64.AppImage"
  chmod +x "$ROOT/tools/appimagetool-x86_64.AppImage"
fi

ARCH=x86_64 "$ROOT/tools/appimagetool-x86_64.AppImage" "$APPDIR" \
  "$ROOT/dist/Twitch-Chat-Recorder-x86_64.AppImage"
