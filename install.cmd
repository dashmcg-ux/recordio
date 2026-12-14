@echo off
rem Installs Recordio for the current user on Windows and starts it.
rem Needs Python 3.10 or newer. Quit Recordio before updating.
setlocal
cd /d "%~dp0"
set "APP=%LOCALAPPDATA%\Recordio"

set "PYTHON=py -3"
%PYTHON% --version >nul 2>&1 || set "PYTHON=python"
rem A window opened before Python was installed doesn't have it on its PATH yet.
%PYTHON% --version >nul 2>&1 || set PYTHON="%LOCALAPPDATA%\Programs\Python\Launcher\py.exe" -3
%PYTHON% --version >nul 2>&1 || (
    echo Python was not found. Install it with:  winget install Python.Python.3.12
    exit /b 1
)

%PYTHON% -m venv --clear "%APP%\venv" || exit /b 1
"%APP%\venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check --upgrade --force-reinstall . || exit /b 1

powershell -NoProfile -Command "$s = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Recordio.lnk')); $s.TargetPath = (Join-Path $env:APP 'venv\Scripts\pythonw.exe'); $s.Arguments = '-m recordio'; $s.WorkingDirectory = $env:APP; $s.Save()" || exit /b 1

if "%~1"=="--no-start" exit /b 0
start "" /d "%APP%" "%APP%\venv\Scripts\pythonw.exe" -m recordio
echo Recordio is running. Look for the record icon near the clock.
echo It is also in the Start menu. Turn on "Start at login" in its menu if you like.
