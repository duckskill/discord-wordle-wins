@echo off
cd /d "%~dp0"
powershell -NoProfile -Command "Remove-Item -ErrorAction SilentlyContinue (Join-Path ([Environment]::GetFolderPath('Startup')) 'Wordle Bot.lnk')"
if exist ".venv\Scripts\python.exe" ".venv\Scripts\python.exe" bot.py --stop
echo It won't start with Windows any more. "Run Bot in Background.bat" turns it back on.
echo.
pause
