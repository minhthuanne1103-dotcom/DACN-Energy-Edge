@echo off
cd /d "%~dp0"
title HE THONG GIAM SAT AN TOAN DIEN - AI EDGE - TOI UU NANG LUONG

echo ===========================================================================
echo   KHOI DONG HA TANG GIAM SAT VA TOI UU NANG LUONG CONG NGHIEP - DOCKER EDGE
echo   Chuan: IEC 60947 / IEEE 1159 / NEMA MG1 / IEC 60204-1 / TT 39 / ISO 50001
echo ===========================================================================

echo [0/7] Kiem tra Docker Desktop...
docker info >nul 2>&1
if errorlevel 1 (
    echo [LOI] Docker Desktop chua duoc bat!
    echo Vui long mo ung dung Docker Desktop, doi bao "Engine running" roi chay lai run_all.bat.
    pause
    exit /b 1
)

if not exist "venv\Scripts\python.exe" (
    echo [1/7] Dang tao moi truong ao Python...
    python -m venv venv
    call "venv\Scripts\pip.exe" install -r requirements.txt
) else (
    echo [1/7] Moi truong ao Python da san sang!
)

if not exist "certs\ca.crt" (
    echo [2/7] Dang tao chung chi bao mat TLS va file mat khau ACL Mosquitto...
    call "venv\Scripts\python.exe" scripts\generate_certs.py
)
if not exist "mosquitto\config\passwd" (
    call "venv\Scripts\python.exe" scripts\generate_certs.py
)

if not exist "ai-service\models\model_meta.json" (
    echo [2/7] Dang huan luyen mo hinh AI Isolation Forest...
    call "venv\Scripts\python.exe" scripts\train_ai_model.py
)

echo [3/7] Dang khoi chay 6 Container Docker Edge...
docker compose up -d --build
if errorlevel 1 (
    echo [LOI] Khong the khoi chay Docker Compose!
    pause
    exit /b 1
)

echo [4/7] Dang cap phat tu dong Grafana - InfluxDB - PostgreSQL - 14 Panel...
call "venv\Scripts\python.exe" scripts\setup_grafana.py

echo [5/7] Dang bat Modbus 3-Phase Simulator, IoT Relay va Bang Dieu Khien Demo...
start "1. MODBUS 3-PHASE SIMULATOR" cmd /k ""%~dp0venv\Scripts\python.exe" scripts\modbus_sim_server.py"
timeout /t 2 /nobreak >nul
start "2. IOT RELAY ACTUATOR" cmd /k ""%~dp0venv\Scripts\python.exe" scripts\iot_relay_actuator.py"
start "3. BANG DIEU KHIEN DEMO" cmd /k ""%~dp0venv\Scripts\python.exe" scripts\fault_injector.py"

findstr /I /C:"REAL_METER_ENABLED=true" .env >nul 2>&1
if not errorlevel 1 (
    echo [OPTION 2] Phat hien REAL_METER_ENABLED=true - Bat Host Gateway doc cong COM...
    start "4. OPTION 2 REAL METER GATEWAY" cmd /k ""%~dp0venv\Scripts\python.exe" scripts\modbus_to_mqtt.py"
)

echo [6/7] Doi 5 giay on dinh du lieu va tu dong xuat Bao cao RAM Docker + Dien nang...
timeout /t 5 /nobreak >nul
call "venv\Scripts\python.exe" scripts\export_report.py --tag startup

echo [7/7] Dang mo giao dien Grafana Dashboard tren trinh duyet...
start "" "http://localhost:3000/d/industrial-energy-ai"

echo.
echo [HOAN TAT] He thong Docker Edge da chay! Bao cao luu tai thu muc .\reports\
echo Dang hien thi log Hybrid AI Edge:
echo ===========================================================================
docker logs -f edge_ai_engine
pause