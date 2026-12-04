@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
 echo Сначала запустите install.bat.
 pause
 exit /b 1
)
".venv\Scripts\python.exe" -c "from config import Config;Config.load()" >nul 2>&1
if not errorlevel 1 goto run
".venv\Scripts\python.exe" setup_finder.py --gui
if errorlevel 1 goto failed
:run
".venv\Scripts\python.exe" main.py
if not errorlevel 1 exit /b 0
:failed
pause
exit /b 1
