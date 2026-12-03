@echo off
rem ============================================================
rem  CaseMindPilot stop - double-click friendly.
rem  - Stops only the process tree recorded by run.py in
rem    .casemindpilot.runtime.json (never kills by port alone)
rem  - Set CASEMIND_NO_PAUSE=1 to skip the final pause
rem  - Keep this file CRLF encoded (see .gitattributes)
rem  - Keep this file pure ASCII (see note in start.bat)
rem ============================================================
setlocal
cd /d "%~dp0"
title CaseMindPilot - Stop

rem Python order: project .venv -> py launcher -> python on PATH.
set "VENV_PY=%~dp0.venv\Scripts\python.exe"
if not exist "%VENV_PY%" goto try_py
"%VENV_PY%" -c "pass" >nul 2>&1
if errorlevel 1 goto try_py
"%VENV_PY%" stop.py %*
set "RC=%ERRORLEVEL%"
goto finish

:try_py
where py >nul 2>&1
if errorlevel 1 goto try_python
py -3 stop.py %*
set "RC=%ERRORLEVEL%"
goto finish

:try_python
where python >nul 2>&1
if errorlevel 1 goto no_python
python stop.py %*
set "RC=%ERRORLEVEL%"
goto finish

:no_python
echo.
echo [ERROR] Python 3.11+ not found. Install it and add it to PATH, then retry.
set "RC=1"
goto finish

:finish
if "%RC%"=="0" goto pause_gate
echo.
echo [ERROR] Stop failed, exit code %RC%.
:pause_gate
if defined CASEMIND_NO_PAUSE goto done
echo.
echo Press any key to close this window ...   (set CASEMIND_NO_PAUSE=1 to skip)
pause >nul
:done
exit /b %RC%
