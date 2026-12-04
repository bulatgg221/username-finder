@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>&1
if errorlevel 1 goto usepython
py -3 -c "import sys;sys.exit(sys.version_info[:2] < (3,12))" >nul 2>&1
if errorlevel 1 goto usepython
py -3 -m venv .venv
goto installed
:usepython
python -c "import sys;sys.exit(sys.version_info[:2] < (3,12))" >nul 2>&1
if errorlevel 1 goto nopython
python -m venv .venv
:installed
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed
echo Готово. Запустите start.bat.
pause
exit /b 0
:nopython
echo Установите Python 3.12 или новее с python.org. Включите Python Launcher и Tcl/Tk.
:failed
echo Установка не завершилась.
pause
exit /b 1
