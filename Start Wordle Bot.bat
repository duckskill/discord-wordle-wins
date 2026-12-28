@echo off
cd /d "%~dp0"
title Wordle bot
if not exist ".venv\Scripts\python.exe" (
  echo Setting up, first time only...
  where py >nul 2>nul && py -3 -m venv .venv || python -m venv .venv
)
".venv\Scripts\python.exe" -c "import discord, playwright, imageio_ffmpeg" >nul 2>nul || ".venv\Scripts\python.exe" -m pip install -r requirements.txt
".venv\Scripts\python.exe" bot.py
echo.
pause
