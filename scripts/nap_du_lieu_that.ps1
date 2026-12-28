# Nap ket qua mo hinh AI (huan luyen bang du lieu that) vao PostgreSQL, roi cap nhat Grafana.
# Can: Docker dang chay (docker compose up -d), da huan luyen bang scripts/train_ai_real.py
# Chay: powershell -File scripts\nap_du_lieu_that.ps1   (tu thu muc goc cua du an)
$ErrorActionPreference = "Stop"
$env:PYTHONIOENCODING = "utf-8"
$py = if (Test-Path ".\venv\Scripts\python.exe") { ".\venv\Scripts\python.exe" } else { "python" }
$pgArgs = @("-U", "edge_admin", "-d", "energy_management", "-q", "-v", "ON_ERROR_STOP=1")

Write-Host "[1/4] Tinh diem AI tren 7 ngay do that (trong moi truong container)..."
docker run --rm -v "${PWD}:/work" -w /work dacn-energy-edge-v4-ai_engine python scripts/export_real_to_db.py
Write-Host "[2/4] Tao bang trong PostgreSQL..."
Get-Content benchmark\real_data_load.sql -Raw | docker exec -i edge_postgres psql @pgArgs 2>$null
Write-Host "[3/4] Nap du lieu..."
Get-Content benchmark\real_data_scores.csv | docker exec -i edge_postgres psql @pgArgs -c "\copy real_data_scores FROM STDIN CSV HEADER"
Get-Content benchmark\real_data_eval.csv   | docker exec -i edge_postgres psql @pgArgs -c "\copy real_data_eval FROM STDIN CSV HEADER"
Write-Host "[4/4] Cap nhat Grafana..."
& $py scripts/setup_grafana.py
Write-Host "Xong. Mo: http://localhost:3000/d/real-data-ai"
