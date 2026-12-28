@echo off
cd /d "%~dp0"
echo [1/2] Dang tu dong xuat Bao cao tong ket RAM Docker va Dien nang truoc khi tat...
if exist "venv\Scripts\python.exe" (
    call "venv\Scripts\python.exe" scripts\export_report.py --tag shutdown
)
echo [2/2] Dang tat cac tien trinh Python va dung 6 Docker Edge Containers...
taskkill /FI "WINDOWTITLE eq 1. MODBUS 3-PHASE SIMULATOR*" /T /F >nul 2>&1
taskkill /FI "WINDOWTITLE eq 2. IOT RELAY ACTUATOR*" /T /F >nul 2>&1
taskkill /FI "WINDOWTITLE eq 3. BANG DIEU KHIEN DEMO*" /T /F >nul 2>&1
taskkill /FI "WINDOWTITLE eq 4. OPTION 2 REAL METER GATEWAY*" /T /F >nul 2>&1
docker compose stop
echo [OK] Da luu bao cao tai .\reports\Bao_Cao_Moi_Nhat.docx va dung toan bo he thong!
pause