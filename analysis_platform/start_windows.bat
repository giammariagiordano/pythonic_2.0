@echo off
setlocal

cd /d "%~dp0\.."

where py >nul 2>nul
if %ERRORLEVEL%==0 (
    set "PYTHON_CMD=py"
) else (
    set "PYTHON_CMD=python"
)

if not exist ".venv\Scripts\python.exe" (
    %PYTHON_CMD% -m venv .venv
    if errorlevel 1 goto :error
)

".venv\Scripts\python.exe" -m pip install -r "analysis_platform\requirements.txt"
if errorlevel 1 goto :error

".venv\Scripts\python.exe" "analysis_platform\run_server.py"
goto :eof

:error
echo Failed to start the analysis platform.
exit /b 1
