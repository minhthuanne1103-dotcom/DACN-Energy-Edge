# TIEM LOI DEMO - mot lenh mot su co. Moi lan chay tu dong: xoa su co cu + MANUAL RESET relay (tranh bi khoa tu lan truoc)
# roi moi tiem su co moi.
#
#   powershell -ExecutionPolicy Bypass -File scripts\tiem.ps1 <so 1..10>
#
#   1 Khoi dong dong co (inrush)     5 Dong ro dat 380mA         9 Tang tai vuot Peak Demand
#   2 Qua tai nhiet dong co          6 Mon o bi (AI bat som)    10 MANUAL RESET + xoa moi su co
#   3 Sut ap luoi                    7 Hong tu bu, PF thap
#   4 Mat pha / lech ap 3 pha        8 Chay khong tai lang phi
param([Parameter(Mandatory = $true)][ValidateRange(1, 10)][int]$n)

$ErrorActionPreference = "Continue"
Set-Location (Split-Path -Parent $PSScriptRoot)
$env:PYTHONIOENCODING = "utf-8"
$py = @(".\venv\Scripts\python.exe", "C:\Users\Admin\DACN-Energy-Edge\venv\Scripts\python.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $py) { $py = "python" }

function Menu($choice) {
    # Truyen lua chon bang tham so --run (KHONG qua pipe: PowerShell them ky tu BOM lam Python doc sai so)
    & $py scripts\fault_injector.py --run $choice 2>&1 |
        Select-String "^\[OK\]|^\[LOI\]" -CaseSensitive | ForEach-Object { "   " + $_.Line }
}

# so | ten | menu cua fault_injector | giay | ket qua mong doi
$list = @{
    1 = @("Khoi dong dong co - dong vot 4.2 lan (inrush)", "1", 4, "KHONG cat nham. Log AI co dong INRUSH_ABSORBED, relay van xanh")
    2 = @("Qua tai nhiet dong co keo dai", "2", 17, "AI canh bao truoc (AI_EARLY_WARNING), sau ~10s relay NGAT + KHOA (o 'Trang thai Relay' do)")
    3 = @("Sut ap luoi duoi 168V", "3", 12, "Dien ap tut, relay NGAT + KHOA (IEEE 1159)")
    4 = @("Mat pha / lech ap 3 pha tren 5%", "4", 10, "O 'Lech ap 3 pha' do, relay NGAT + KHOA (NEMA MG1)")
    5 = @("Dong ro dat 380mA", "5", 8, "O 'Dong ro dat' do, relay NGAT NGAY (IEC 60364)")
    6 = @("Mon o bi truc chinh (loi tinh vi)", "6", 17, "CHI AI canh bao (AI_EARLY_WARNING), relay KHONG ngat. Day la cho khoe AI Local")
    7 = @("Hong tu bu - cos phi 0.68", "7", 17, "He so cong suat tut do, ghi APFC_COMPENSATE_ADVISORY, KHONG ngat")
    8 = @("Chay khong tai lang phi dien", "8", 17, "Canh bao lang phi (Idle Waste), KHONG ngat")
    9 = @("Tang tai vuot Peak Demand nha may (mat khoang 1 phut vi tinh trung binh 60s)", "9", 77, "Sau ~50-60s: tu dong CAT TAI HVAC (DEV_002, SHED_LOAD), GIU may CNC. Muon cho HVAC chay lai: lenh 10")
}

if ($n -eq 10) {
    Write-Host "[10] MANUAL RESET relay + xoa moi su co" -ForegroundColor Cyan
    Menu "12"; Menu "10"; Menu "11"
    Write-Host "Xong. Relay dong lai, dong dien tro ve binh thuong sau vai giay." -ForegroundColor Green
    return
}

$x = $list[$n]
Write-Host "[$n] $($x[0])" -ForegroundColor Cyan
Write-Host "  Don dep trang thai cu (xoa su co + MANUAL RESET)..." -ForegroundColor DarkGray
Menu "12" | Out-Null; Menu "10" | Out-Null; Menu "11" | Out-Null
Start-Sleep -Seconds 4

Write-Host "  TIEM LOI:" -ForegroundColor Yellow
Menu $x[1]
Write-Host "  Mong doi: $($x[3])" -ForegroundColor Yellow
Write-Host "  Xem o: Grafana http://localhost:3000/d/industrial-energy-ai  hoac  docker logs -f edge_ai_engine" -ForegroundColor DarkGray

$sec = [int]$x[2]
for ($i = $sec; $i -gt 0; $i--) { Write-Host ("`r  Su co dang chay... con {0,2}s " -f $i) -NoNewline; Start-Sleep -Seconds 1 }
Write-Host "`r  Het thoi gian tiem.                 "
if ($n -in 2, 3, 4, 5) { Write-Host "  Relay dang bi KHOA de ban xem. Muon cho chay lai: lenh so 10 (hoac cu chay lenh tiep theo, no tu reset)." -ForegroundColor Magenta }
