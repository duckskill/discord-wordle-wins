@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Setting up, first time only...
  where py >nul 2>nul && py -3 -m venv .venv || python -m venv .venv
)
".venv\Scripts\python.exe" -c "import discord, playwright, imageio_ffmpeg" >nul 2>nul || ".venv\Scripts\python.exe" -m pip install -r requirements.txt
".venv\Scripts\python.exe" bot.py --check
if errorlevel 1 (
  echo.
  pause
  exit /b 1
)
powershell -NoProfile -Command "$s = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Startup')) 'Wordle Bot.lnk')); $s.TargetPath = (Resolve-Path '.venv\Scripts\pythonw.exe').Path; $s.Arguments = 'bot.py --background'; $s.WorkingDirectory = (Get-Location).Path; $s.Save()"
if errorlevel 1 (
  echo Couldn't add the bot to Windows startup.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" bot.py --background
echo The bot is starting in the background. It will also start when you sign in to Windows.
echo To turn it off, use "Stop Bot.bat". Its messages are in bot_log.txt.
echo This window closes by itself.
timeout /t 15
