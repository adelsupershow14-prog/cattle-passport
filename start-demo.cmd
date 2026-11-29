@echo off
rem Starts the demo from any folder: double-click this file.
setlocal
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
if not defined PORT set PORT=8000
set URL=http://127.0.0.1:%PORT%

netstat -ano | findstr /r /c:"127\.0\.0\.1:%PORT% .*LISTENING" >nul
if not errorlevel 1 (
  echo Demo is already running: %URL%
  if not defined NO_BROWSER start "" %URL%
  goto :end
)

if not exist demo.db (
  if not exist passport.db (
    echo passport.db not found next to this file. Import the Excel file first, see README.md
    goto :end
  )
  copy passport.db demo.db >nul
  echo Created demo.db
)
if not exist demo_import.xlsx python scripts\make_demo_file.py demo.db demo_import.xlsx

echo Starting: %URL%   To stop: close this window or press Ctrl+C
if not defined NO_BROWSER start "" /b cmd /c "ping -n 6 127.0.0.1 >nul & start %URL%"
python -m passport --db demo.db serve --demo --port %PORT%

:end
if not defined NO_BROWSER pause
