# Build Twitch Chat Recorder

## Linux AppImage

On Ubuntu 22.04 (or a compatible x86_64 Linux build host):

```bash
python -m pip install -r requirements.txt -r build/requirements-build.txt
bash build/linux/build-appimage.sh
```

The resulting file is `dist/Twitch-Chat-Recorder-x86_64.AppImage`.

## Windows executable

On Windows:

```powershell
py -m pip install -r requirements.txt -r build/requirements-build.txt
py build/scripts/make_icon.py
py -m PyInstaller --clean --noconfirm build/pyinstaller/twitch-chat-recorder.spec
```

The resulting executable is `dist/twitch-chat-recorder.exe`. Build on Windows to produce a native Windows executable; PyInstaller is not a cross-compiler.

## Data locations

- Running from source / ordinary ELF: project directory (portable local mode).
- AppImage: XDG config, data and state directories under the current user's home.
- Windows EXE: per-user AppData directories.

The application icon in the GUI and tray is drawn by Qt code; the SVG in `build/icons` supplies desktop integration and package metadata.
