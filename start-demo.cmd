@echo off
rem Double-click to start the demo. On the first run you may drag the Excel file onto this file.
setlocal
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 goto :nopython
python -B scripts\start_demo.py %*
goto :end

:nopython
echo Python was not found. Install Python 3.13 from python.org and tick "Add python.exe to PATH".

:end
if not defined NO_BROWSER pause
