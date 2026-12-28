# Thống kê RAM/CPU của hạ tầng Edge

Đo từ 2026-12-27 23:54:58 đến 23:55:53 bằng `docker stats` (sinh tự động bởi `scripts/resource_monitor.py`). CPU 100 % = dùng hết 1 nhân.

| Container | Giới hạn (MB) | RAM nhỏ nhất | RAM trung bình | RAM lớn nhất | Lớn nhất / giới hạn | CPU TB (%) | CPU max (%) | Số mẫu |
|---|---|---|---|---|---|---|---|---|
| edge_grafana | 640 | 492.6 | 493.8 | 498.0 | 77.8 % | 3.03 | 21.5 | 11 |
| edge_ai_engine | 512 | 132.4 | 132.9 | 133.4 | 26.1 % | 1.48 | 1.73 | 11 |
| edge_influxdb | 512 | 85.1 | 90.5 | 93.7 | 18.3 % | 3.72 | 26.58 | 11 |
| edge_postgres | 256 | 27.9 | 28.5 | 29.0 | 11.3 % | 0.0 | 0.01 | 11 |
| edge_modbus_gateway | 192 | 20.8 | 21.1 | 21.6 | 11.2 % | 0.15 | 0.17 | 11 |
| edge_mosquitto | 128 | 2.1 | 2.4 | 2.6 | 2.1 % | 0.06 | 0.08 | 11 |

Tổng RAM trung bình: **769 MB** trên tổng giới hạn 2240 MB.
Tổng RAM cao nhất tại một thời điểm: **772 MB**.

⚠ = đỉnh RAM từ 80 % giới hạn trở lên, nên tăng `mem_limit`.
