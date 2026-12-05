@echo off
title GameStick Studio
cd /d "%~dp0"

if exist "GameStickStudio.exe" (
    start "" "GameStickStudio.exe"
    exit /b 0
)

python main.py
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo Error al iniciar GameStick Studio.
    pause
)
