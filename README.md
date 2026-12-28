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

**Trả lời câu hỏi của thầy (RAM, hạ tầng, giám sát gì, model gì, AI local, dữ liệu):** [docs/TRA_LOI_THAY.md](docs/TRA_LOI_THAY.md)

## Thống kê RAM, CPU liên tục cho cả 6 container

`run_all.bat` tự bật bộ đo. Dashboard: http://localhost:3000/d/ha-tang-edge. Đo riêng 1 phút và xuất `benchmark/THONG_KE_RAM.md`:

```powershell
python scripts/resource_monitor.py --seconds 60
```

Kiểm thử: `python -m unittest discover -s tests`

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

## Cho AI học lại từ số đo của một thiết bị

```powershell
.\venv\Scripts\python.exe scripts\train_ai_device.py --device DEV_003 --hours 24
docker compose restart ai_engine
```

Script lấy số đo từ InfluxDB, học 80 % đầu, kiểm tra 20 % cuối và lưu model riêng cho thiết bị đó. Các máy khác vẫn dùng model chung. Hướng dẫn đầy đủ: [hardware/HARDWARE_WIRING_GUIDE.md](hardware/HARDWARE_WIRING_GUIDE.md).

## AI huấn luyện bằng dữ liệu đo thật

Dashboard: http://localhost:3000/d/real-data-ai. Huấn luyện: `scripts/train_ai_real.py`. Nạp lên Grafana: `powershell -File scripts\nap_du_lieu_that.ps1`. Chi tiết: mục 11 của docs/AI_LOCAL.md.

## Chạy demo (hướng chính, theo cẩm nang)
1. Mở Docker Desktop, rồi chạy `.\run_all.bat` (hoặc task VS Code `1. Khoi dong toan bo he thong`). Hệ thống mở 3 cửa sổ (simulator, relay, bảng điều khiển) và Grafana.
2. Ở cửa sổ **3. BANG DIEU KHIEN DEMO** gõ phím 1–12 để tiêm lỗi; 10/11 là MANUAL RESET, 12 xóa lỗi.
3. Chi tiết từng phím, thứ tự trình diễn 5 phút và bảng ngưỡng: [docs/CAM_NANG_DEMO.md](docs/CAM_NANG_DEMO.md). Nguồn tiêu chuẩn của từng ngưỡng: [docs/NGUON_GOC_THONG_SO.md](docs/NGUON_GOC_THONG_SO.md).
4. VS Code: `Terminal > Run Task` có sẵn các task khởi động, bảng điều khiển, tiêm lỗi nhanh, benchmark, dừng hệ thống.
5. Dữ liệu vận hành là **mô phỏng**; dữ liệu UCI chỉ dùng cho mô hình phụ và chế độ `demo.ps1 -Real`.

Chế độ thay thế (tự phục hồi, một cửa sổ có luồng sự cố trực tiếp) ở mục dưới.

## Chạy demo ổn định (không bị "No data")

```powershell
powershell -ExecutionPolicy Bypass -File scripts\demo.ps1
```

Script bật Docker Desktop nếu tắt, bật 6 container, bật Modbus simulator và IoT relay chạy ngầm, cài Grafana, rồi cứ 10 giây kiểm tra và tự sửa: container chết, simulator/relay chết, lỗi token InfluxDB, dữ liệu ngừng chạy. Chỉ kiểm tra một lần: thêm `-Once`. Bảng tiêm lỗi chạy riêng: `python scripts\fault_injector.py`.

## Cách trình bày khi demo cho thầy cô

1. Cửa sổ trái (terminal): `powershell -ExecutionPolicy Bypass -File scripts\demo.ps1` — vừa giám sát vừa **hiện sự cố trực tiếp** (đỏ = ngắt relay, vàng = AI cảnh báo, tím = cắt tải, xanh = reset).
2. Cửa sổ phải (terminal): `powershell -ExecutionPolicy Bypass -File scripts\tiem.ps1 <1..10>` — tiêm lỗi (10 = reset).
3. Trình duyệt: http://localhost:3000/d/industrial-energy-ai — hàng ô trạng thái và 2 bảng nhật ký ở màn hình đầu đổi màu ngay.
