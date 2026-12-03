@echo off
rem ============================================================
rem  CaseMindPilot launcher - double-click friendly.
rem  - Starts backend (8900) + frontend (5174) via run.py
rem  - Stops via stop.bat, or Ctrl+C in this window
rem  - No PyCharm needed; .venv is picked up automatically
rem  - Set CASEMIND_NO_PAUSE=1 to skip the final pause
rem  - Keep this file CRLF encoded (see .gitattributes)
rem  - Keep this file pure ASCII: cmd.exe parses batch files in the
rem    console code page (936 on Chinese Windows), so UTF-8 text here
rem    gets split mid-character and runs as bogus commands.
rem ============================================================
setlocal
cd /d "%~dp0"
title CaseMindPilot - Start

rem Python order: project .venv -> py launcher -> python on PATH.
set "VENV_PY=%~dp0.venv\Scripts\python.exe"
if not exist "%VENV_PY%" goto try_py
"%VENV_PY%" -c "pass" >nul 2>&1
if errorlevel 1 goto try_py
"%VENV_PY%" run.py %*
set "RC=%ERRORLEVEL%"
goto finish

:try_py
where py >nul 2>&1
if errorlevel 1 goto try_python
py -3 run.py %*
set "RC=%ERRORLEVEL%"
goto finish

:try_python
where python >nul 2>&1
if errorlevel 1 goto no_python
python run.py %*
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
echo [ERROR] CaseMindPilot exited abnormally, exit code %RC%.
echo         Check the log above (port in use / dependency install failed, etc.).
:pause_gate
if defined CASEMIND_NO_PAUSE goto done
echo.
echo Press any key to close this window ...   (set CASEMIND_NO_PAUSE=1 to skip)
pause >nul
:done
exit /b %RC%
