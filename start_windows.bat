@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "SCRIPT=%~dp0poe2_dual_pad.py"
if not exist "%SCRIPT%" (
    echo [ERROR] poe2_dual_pad.py not found next to this script.
    pause
    exit /b 1
)

set "PY="

rem 1) py launcher (recommended on Windows)
where py >nul 2>nul && set "PY=py -3"

rem 2) python on PATH
if not defined PY (
    where python >nul 2>nul && set "PY=python"
)

rem 3) common install locations
if not defined PY (
    for %%D in (
        "%LOCALAPPDATA%\Programs\Python\Python313"
        "%LOCALAPPDATA%\Programs\Python\Python312"
        "%LOCALAPPDATA%\Programs\Python\Python311"
        "%LOCALAPPDATA%\Programs\Python\Python310"
    ) do (
        if not defined PY if exist "%%~D\python.exe" set "PY=%%~D\python.exe"
    )
)

if not defined PY (
    echo [ERROR] Python 3.10+ not found.
    echo         Install it from https://www.python.org/downloads/
    echo         and enable "Add python.exe to PATH".
    pause
    exit /b 1
)

echo Using: %PY%
echo.

%PY% -u "%SCRIPT%" %*

echo.
echo Press any key to close.
pause >nul
