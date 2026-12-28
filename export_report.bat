@echo off
cd /d "%~dp0"
title XUAT BAO CAO RAM DOCKER EDGE VA DIEN NANG CONG NGHIEP
echo ===========================================================================
echo   XUAT BAO CAO RAM DOCKER EDGE VA DIEN NANG CONG NGHIEP (.docx + .csv)
echo ===========================================================================
call "venv\Scripts\python.exe" scripts\export_report.py --tag manual
echo.
echo Dang mo thu muc bao cao .\reports\ ...
start "" "%~dp0reports"
pause