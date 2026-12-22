@echo off
setlocal
cd /d "%~dp0"

if exist "dist\GamepadServer.exe" (
    echo Launching dist\GamepadServer.exe %*
    "dist\GamepadServer.exe" %*
) else (
    echo Launching Python server main.py %*
    python main.py %*
)
endlocal
