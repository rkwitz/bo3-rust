@echo off
rem bo3-rust one-command setup: checks, Rust extraction, build and install. Safe to run again (resumes).
rem Usage: setup.bat [--check] [--yes] [--skip-extract] [--skip-build] [--full]
setlocal
cd /d "%~dp0"
set "PYEXE="
where py >nul 2>nul && set "PYEXE=py -3"
if not defined PYEXE where python >nul 2>nul && set "PYEXE=python"
if not defined PYEXE (
  echo Python 3.10+ was not found. Install it from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH" in the installer, then run setup.bat again.
  pause
  exit /b 1
)
%PYEXE% tools\setup.py %*
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" echo Setup did not finish. Read the message above, fix it, and run setup.bat again.
pause
exit /b %RC%
