@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" tools\check_devices.py --output device_report.json
echo.
echo Connection details saved to device_report.json
pause
