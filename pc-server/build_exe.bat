@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo [GamepadServer] Building standalone Windows executable...

where pyinstaller >nul 2>nul
if errorlevel 1 (
    echo ERROR: PyInstaller not found. Run: pip install -r requirements.txt
    exit /b 1
)

pyinstaller --onefile --noconsole --clean --noconfirm ^
    --name GamepadServer ^
    --icon=gamepad.ico ^
    --add-data="gamepad.ico;." ^
    --add-data="web_icon.png;." ^
    --paths "." ^
    --paths ".." ^
    --hidden-import=protocol ^
    --hidden-import=protocol.packet ^
    --hidden-import=gamepad_bridge ^
    --hidden-import=server ^
    --hidden-import=audio_router ^
    --hidden-import=audio_stream ^
    --hidden-import=soundcard.mediafoundation ^
    --hidden-import=ble_transport ^
    --hidden-import=pc_input ^
    --hidden-import=usb_bridge_helper ^
    --hidden-import=web_gamepad ^
    --hidden-import=gui ^
    --hidden-import=PIL ^
    --hidden-import=PIL.Image ^
    --collect-all=vgamepad ^
    --collect-all=bleak ^
    --collect-all=pystray ^
    --collect-all=soundcard ^
    --collect-all=numpy ^
    main.py

if errorlevel 1 (
    echo ERROR: PyInstaller build failed.
    exit /b 1
)

echo.
echo [GamepadServer] Build succeeded: dist\GamepadServer.exe
endlocal
