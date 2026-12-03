@echo off
rem Entry point: build and run only the tests affected by the current git diff.
rem Usage: run_impacted_tests.bat [--build-dir DIR] [--base REF] [--no-build] [--report FILE]
rem Keep this file ASCII-only so that it does not depend on the console code page.
setlocal
set "RUNNER=%~dp0scripts\run_impacted_tests.py"

where py >nul 2>nul
if errorlevel 1 goto use_python
py -3 "%RUNNER%" %*
exit /b %errorlevel%

:use_python
where python >nul 2>nul
if errorlevel 1 goto no_python
python "%RUNNER%" %*
exit /b %errorlevel%

:no_python
echo [small-tem] Python 3 was not found. Install Python 3 and try again.
exit /b 2
