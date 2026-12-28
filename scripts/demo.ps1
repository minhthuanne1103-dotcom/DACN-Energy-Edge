# KHOI DONG + GIAM SAT + TU SUA khi demo (de Grafana khong bi "No data").
#
#   Bat dau demo : powershell -ExecutionPolicy Bypass -File scripts\demo.ps1
#   Chi kiem tra : powershell -ExecutionPolicy Bypass -File scripts\demo.ps1 -Once
#   Dung (Ctrl+C) : cac container van chay; tat bang: docker compose stop
#
# Script lam: (1) bat Docker Desktop neu tat, (2) bat 6 container, (3) bat Modbus simulator + IoT relay chay ngam,
# (4) cai Grafana, (5) cu 10 giay kiem tra va TU SUA: Docker tat, container chet, simulator/relay chet,
# loi token InfluxDB (unauthorized), du lieu ngung chay.
param([switch]$Once, [switch]$Real, [int]$Interval = 10)

$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:PYTHONIOENCODING = "utf-8"
New-Item -ItemType Directory -Force logs | Out-Null

$py = @(".\venv\Scripts\python.exe", "C:\Users\Admin\DACN-Energy-Edge\venv\Scripts\python.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $py) { $py = "python" }
$py = (Resolve-Path $py -ErrorAction SilentlyContinue | Select-Object -First 1).Path
if (-not $py) { $py = "python" }
$containers = "edge_mosquitto", "edge_influxdb", "edge_postgres", "edge_modbus_gateway", "edge_ai_engine", "edge_grafana"

function Say($tag, $msg, $color = "Gray") { Write-Host ("{0} [{1}] {2}" -f (Get-Date -Format "HH:mm:ss"), $tag, $msg) -ForegroundColor $color }

function Test-Docker { docker info --format "{{.ServerVersion}}" 2>$null | Out-Null; return ($LASTEXITCODE -eq 0) }

function Start-DockerDesktop {
    Say "DOCKER" "Docker chua chay -> dang bat Docker Desktop..." Yellow
    $exe = "C:\Program Files\Docker\Docker\Docker Desktop.exe"
    if (Test-Path $exe) { Start-Process $exe }
    for ($i = 0; $i -lt 60; $i++) { Start-Sleep -Seconds 4; if (Test-Docker) { Say "DOCKER" "San sang." Green; return $true } }
    Say "DOCKER" "Docker khong len duoc sau 4 phut. Hay mo Docker Desktop bang tay." Red
    return $false
}

function Get-RunningContainers { @(docker ps --format "{{.Names}}" 2>$null) }

function Wait-Healthy {
    for ($i = 0; $i -lt 30; $i++) {
        $ok = $true
        foreach ($c in "edge_influxdb", "edge_postgres") {
            $h = docker inspect $c --format "{{.State.Health.Status}}" 2>$null
            if ($h -ne "healthy") { $ok = $false }
        }
        if ($ok) { return }
        Start-Sleep -Seconds 3
    }
}

function Test-Port($port) { return [bool](Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) }
function Test-Script($name) {
    return [bool](Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match [regex]::Escape($name) })
}

function Start-HostScript($name, $log) {
    Say "SCRIPT" "Bat $name (chay ngam, log: logs\$log)" Yellow
    $a = "scripts\$name"
    if ($Real -and $name -eq "modbus_sim_server.py") { $a += " --real"; Say "DU LIEU" "Phat lai DU LIEU THAT (UCI Household Power)" Cyan }
    Start-Process -FilePath $py -ArgumentList $a -WorkingDirectory $root -WindowStyle Hidden `
        -RedirectStandardOutput "logs\$log.out.log" -RedirectStandardError "logs\$log.err.log"
}

function Invoke-Grafana-Setup {
    for ($i = 0; $i -lt 20; $i++) {
        $c = curl.exe -s -o NUL -w "%{http_code}" http://localhost:3000/api/health
        if ($c -eq "200") { break }
        Start-Sleep -Seconds 2
    }
    & $py scripts\setup_grafana.py 2>&1 | ForEach-Object { "$_" } | Select-String "\[OK\]|\[LOI\]" | ForEach-Object { Say "GRAFANA" $_.Line }
}

# Token InfluxDB lech giua cac container -> tao lai 3 container voi token tu .env roi cai lai Grafana
function Repair-Influx {
    Say "SUA" "Loi xac thuc InfluxDB -> tao lai influxdb + ai_engine + grafana..." Yellow
    docker compose up -d --force-recreate influxdb ai_engine grafana 2>&1 | Out-Null
    Wait-Healthy
    Invoke-Grafana-Setup
}

function Test-Influx-Auth {
    $out = curl.exe -s -u admin:admin "http://localhost:3000/api/datasources/uid/edge_influxdb_uid/health"
    $bad = ($out -match "unauthorized") -or ((docker logs --since 20s edge_ai_engine 2>&1 | Select-String "unauthorized").Count -gt 0)
    return (-not $bad)
}

function Test-Fresh-Data {
    $n = @(docker logs --since 25s edge_ai_engine 2>&1 | Select-String "DEV_00[12]").Count
    return ($n -gt 0)
}

function Invoke-Check([bool]$fix) {
    $problems = @()

    if (-not (Test-Docker)) {
        if ($fix -and (Start-DockerDesktop)) { docker compose up -d 2>&1 | Out-Null; Wait-Healthy }
        return @("Docker tat")
    }

    $running = Get-RunningContainers
    $missing = $containers | Where-Object { $running -notcontains $_ }
    if ($missing) {
        $problems += "container tat: $($missing -join ', ')"
        if ($fix) { docker compose up -d 2>&1 | Out-Null; Wait-Healthy }
    }

    if (-not ((Test-Port 5020) -and (Test-Port 5021))) {
        $problems += "Modbus simulator khong chay (cong 5020/5021)"
        if ($fix) { Start-HostScript "modbus_sim_server.py" "sim"; Start-Sleep -Seconds 3 }
    }
    if (-not (Test-Script "iot_relay_actuator.py")) {
        $problems += "IoT relay khong chay"
        if ($fix) { Start-HostScript "iot_relay_actuator.py" "relay" }
    }

    if (-not $missing) {
        if (-not (Test-Influx-Auth)) {
            $problems += "InfluxDB tu choi token (unauthorized)"
            if ($fix) { Repair-Influx }
        }
        elseif (-not (Test-Fresh-Data) -and (Test-Port 5020)) {
            $problems += "khong co du lieu moi trong 25 giay"
            if ($fix) {
                docker restart edge_modbus_gateway edge_ai_engine 2>&1 | Out-Null
                Start-Sleep -Seconds 15
            }
        }
    }
    return $problems
}

# ============================== CHAY ==============================
Say "DEMO" "Thu muc: $root | Python: $py" Cyan
if (-not (Test-Docker)) { if (-not (Start-DockerDesktop)) { exit 1 } }

if (-not $Once) {
    Say "DEMO" "Bat 6 container..." Cyan
    docker compose up -d 2>&1 | Out-Null
    Wait-Healthy
    if (-not (Test-Port 5020)) { Start-HostScript "modbus_sim_server.py" "sim"; Start-Sleep -Seconds 3 }
    if (-not (Test-Script "iot_relay_actuator.py")) { Start-HostScript "iot_relay_actuator.py" "relay" }
    if (-not (Test-Script "resource_monitor.py")) { Start-HostScript "resource_monitor.py" "ram" }
    Invoke-Grafana-Setup
    Start-Sleep -Seconds 10
}

# ---------- LUONG SU KIEN TRUC TIEP (hien ngay khi tiem loi o cua so khac) ----------
function Invoke-Psql($sql) {
    return @(docker exec edge_postgres psql -U edge_admin -d energy_management -At -F "|" -c $sql 2>$null)
}
function Get-MaxId($table, $col) {
    $r = Invoke-Psql "SELECT COALESCE(MAX($col),0) FROM $table;" | Select-Object -First 1
    $n = 0; [void][int]::TryParse("$r", [ref]$n); return $n
}
function Show-Alert($line) {
    $f = $line -split "\|", 7          # gio | thiet bi | muc do | lop | hanh dong | chi tiet
    if ($f.Count -lt 6) { return }
    $t, $dev, $sev, $layer, $act = $f[0], $f[1], $f[2], $f[3], $f[4]
    $detail = if ($f.Count -ge 6) { $f[5] } else { "" }
    $color = "Cyan"; $tag = "THONG TIN "
    if ($sev -eq "CRITICAL") { $color = "Red"; $tag = "NGUY HIEM " }
    elseif ($act -eq "AUTO_LOAD_SHEDDING") { $color = "Magenta"; $tag = "CAT TAI   " }
    elseif ($sev -eq "WARNING") { $color = "Yellow"; $tag = "CANH BAO  " }
    Write-Host ("{0} [{1}] {2} {3,-8} {4,-19} {5}" -f $t, $tag, $dev, "", $act, $layer) -ForegroundColor $color
    if ($detail) { Write-Host ("            -> " + $detail) -ForegroundColor DarkGray }
}
function Show-RelayEvent($line) {
    $f = $line -split "\|", 6          # gio | thiet bi | lenh | nguon | ly do
    if ($f.Count -lt 4) { return }
    $t, $dev, $cmd, $src = $f[0], $f[1], $f[2], $f[3]
    $reason = if ($f.Count -ge 5) { $f[4] } else { "" }
    switch ($cmd) {
        "TRIP_OFF"     { Write-Host ("{0} [RELAY     ] {1} >>> DA NGAT DIEN VA KHOA (LATCH) <<<  nguon: {2}" -f $t, $dev, $src) -ForegroundColor White -BackgroundColor Red }
        "SHED_LOAD"    { Write-Host ("{0} [RELAY     ] {1} CAT TAI PHU TRO (ISO 50001)  nguon: {2}" -f $t, $dev, $src) -ForegroundColor Black -BackgroundColor Magenta }
        "MANUAL_RESET" { Write-Host ("{0} [RELAY     ] {1} MANUAL RESET -> dong dien lai  nguon: {2}" -f $t, $dev, $src) -ForegroundColor Black -BackgroundColor Green }
        default        { Write-Host ("{0} [RELAY     ] {1} {2}  nguon: {3}" -f $t, $dev, $cmd, $src) -ForegroundColor Green }
    }
    if ($reason) { Write-Host ("            -> " + $reason) -ForegroundColor DarkGray }
}
function Show-NewEvents {
    $a = Invoke-Psql ("SELECT log_id, to_char(detected_at + interval '7 hours','HH24:MI:SS'), device_id, severity, detection_layer, action_taken, left(COALESCE(detail,''),120) " +
                      "FROM anomaly_logs WHERE log_id > $($script:lastAlert) ORDER BY log_id;")
    foreach ($row in $a) {
        $p = $row -split "\|", 2
        $script:lastAlert = [int]$p[0]
        Show-Alert $p[1]
    }
    $r = Invoke-Psql ("SELECT event_id, to_char(event_at + interval '7 hours','HH24:MI:SS'), device_id, command, source, left(COALESCE(reason,''),110) " +
                      "FROM relay_events WHERE event_id > $($script:lastRelay) ORDER BY event_id;")
    foreach ($row in $r) {
        $p = $row -split "\|", 2
        $script:lastRelay = [int]$p[0]
        Show-RelayEvent $p[1]
    }
}

$script:lastAlert = Get-MaxId "anomaly_logs" "log_id"
$script:lastRelay = Get-MaxId "relay_events" "event_id"
if (-not $Once) {
    Write-Host ""
    Write-Host "=== LUONG SU KIEN TRUC TIEP: tiem loi o cua so khac, su co se hien o day ngay lap tuc ===" -ForegroundColor Cyan
    Write-Host "    DO = ngat/khoa relay | VANG = AI canh bao | TIM = cat tai | XANH = reset | Dashboard: http://localhost:3000/d/industrial-energy-ai" -ForegroundColor DarkGray
    Write-Host ""
}

$lastCheck = Get-Date "2000-01-01"
$lastBeat = Get-Date
$wasBad = $false
do {
    if (((Get-Date) - $lastCheck).TotalSeconds -ge $Interval -or $Once) {
        $lastCheck = Get-Date
        $p = @(Invoke-Check (-not $Once))
        if ($p.Count -eq 0) {
            if ($Once -or $wasBad) { Say "OK" "Docker, 6 container, simulator, relay, token InfluxDB, du lieu moi: TAT CA BINH THUONG" Green }
            elseif (((Get-Date) - $lastBeat).TotalSeconds -ge 60) { Say "OK" "he thong binh thuong (kiem tra moi $Interval giay)" DarkGreen; $lastBeat = Get-Date }
            $wasBad = $false
        } else {
            Say "VAN DE" ($p -join " | ") Red
            $wasBad = $true
        }
    }
    if ($Once) { break }
    Show-NewEvents
    Start-Sleep -Seconds 1
} while ($true)

if ($Once) {
    Write-Host ""
    Write-Host "Dashboard chinh : http://localhost:3000/d/industrial-energy-ai"
    Write-Host "Dashboard that  : http://localhost:3000/d/real-data-ai"
    Write-Host "Bang tiem loi   : $py scripts\fault_injector.py"
}
