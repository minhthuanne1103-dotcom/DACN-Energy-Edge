# Hạ tầng Giám sát & Tối ưu Năng lượng Công nghiệp tích hợp AI Local Anomaly Detection trên Docker Edge

Đồ án chuyên ngành Mạng máy tính. Toàn bộ hạ tầng chạy bằng Docker Compose; thiết bị hiện trường (đồng hồ điện Modbus, relay) được mô phỏng.

Tài liệu chi tiết về AI: [docs/AI_LOCAL.md](docs/AI_LOCAL.md) (AI Local là gì, đặc trưng, huấn luyện, kết quả đo, hạn chế).

## Yêu cầu

Docker Desktop (đang ở trạng thái *Engine running*), Python 3.11 trở lên, Git.

## Chạy nhanh

```powershell
copy .env.example .env
.\run_all.bat
```

`run_all.bat` tự tạo chứng chỉ TLS, file mật khẩu MQTT, huấn luyện model nếu thiếu, dựng 6 container, cài Grafana và mở các cửa sổ mô phỏng. Grafana: http://localhost:3000/d/industrial-energy-ai (xem không cần đăng nhập; muốn sửa thì vào `/login`, tài khoản `admin` / `admin`).

## Chạy thủ công (từng bước)

```powershell
docker compose up -d --build
python scripts/setup_grafana.py
python scripts/modbus_sim_server.py      # cửa sổ riêng
python scripts/iot_relay_actuator.py     # cửa sổ riêng
python scripts/fault_injector.py         # cửa sổ riêng, menu tiêm lỗi demo
docker logs -f edge_ai_engine
```

Tắt: `docker compose stop` (hoặc `stop_all.bat`).

## Thống kê RAM, CPU, tốc độ, độ chính xác của container AI (từng lần chạy)

```powershell
python scripts/benchmark_ai.py --label "Ghi chu cua lan nay"
```

Mỗi lần chạy thêm một dòng vào `benchmark/ai_benchmark_runs.csv` và bảng PostgreSQL `ai_benchmark_runs`, đồng thời vẽ lại `benchmark/BAO_CAO_BENCHMARK.md` (có so sánh với lần trước) và 2 ô cuối của dashboard. Cần hệ thống Docker đang chạy.

## Huấn luyện lại model AI

Làm trong môi trường giống container để tránh lệch phiên bản thư viện:

```powershell
docker run --rm -v "${PWD}:/work" -w /work dacn-energy-edge-v4-ai_engine python scripts/train_ai_model.py
docker compose up -d --build ai_engine
```

## AI huấn luyện bằng dữ liệu đo thật

Dashboard: http://localhost:3000/d/real-data-ai. Huấn luyện: `scripts/train_ai_real.py`. Nạp lên Grafana: `powershell -File scripts\nap_du_lieu_that.ps1`. Chi tiết: mục 11 của docs/AI_LOCAL.md.

## Chạy demo ổn định (không bị "No data")

```powershell
powershell -ExecutionPolicy Bypass -File scripts\demo.ps1
```

Script bật Docker Desktop nếu tắt, bật 6 container, bật Modbus simulator và IoT relay chạy ngầm, cài Grafana, rồi cứ 10 giây kiểm tra và tự sửa: container chết, simulator/relay chết, lỗi token InfluxDB, dữ liệu ngừng chạy. Chỉ kiểm tra một lần: thêm `-Once`. Bảng tiêm lỗi chạy riêng: `python scripts\fault_injector.py`.

## Cách trình bày khi demo cho thầy cô

1. Cửa sổ trái (terminal): `powershell -ExecutionPolicy Bypass -File scripts\demo.ps1` — vừa giám sát vừa **hiện sự cố trực tiếp** (đỏ = ngắt relay, vàng = AI cảnh báo, tím = cắt tải, xanh = reset).
2. Cửa sổ phải (terminal): `powershell -ExecutionPolicy Bypass -File scripts\tiem.ps1 <1..10>` — tiêm lỗi (10 = reset).
3. Trình duyệt: http://localhost:3000/d/industrial-energy-ai — hàng ô trạng thái và 2 bảng nhật ký ở màn hình đầu đổi màu ngay.
