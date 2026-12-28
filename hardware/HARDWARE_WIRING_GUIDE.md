# Hướng dẫn đấu nối & kích hoạt Phương án 2 (Phần cứng thật: ESP32 + Relay + PZEM-004T / SDM630)

Hệ thống của bạn được thiết kế theo kiến trúc **tách lớp Driver phần cứng**, vì vậy **Phương án 1 (Digital Twin 0 đồng)** chạy mặc định ngay trên PC/Docker, đồng thời **Phương án 2 (Phần cứng thật)** đã được tích hợp sẵn trong code và có thể bật bất cứ lúc nào.

---

## 1. Cấu hình Phương án 2A: ESP32 + Module Relay 5V + PZEM-004T v3.0 (Bàn Demo ~450k VNĐ)

### Sơ đồ đấu nối chân ESP32
| Linh kiện | Chân linh kiện | Chân ESP32 | Ghi chú an toàn |
| :--- | :--- | :--- | :--- |
| **Module Relay 5V** | `VCC` / `GND` / `IN` | `VIN (5V)` / `GND` / `GPIO 26` | Tiếp điểm `COM` – `NO` mắc nối tiếp dây pha `L` của tải demo (bóng đèn / máy sấy tóc) |
| **Nút nhấn Manual Reset** | 2 chân nút nhấn | `GPIO 4` & `GND` | Chuẩn **IEC 60204-1**: mở khóa sau khi Relay bị `LATCHED_TRIP` |
| **LED báo sự cố (đỏ)** | Anode (+ qua R 220Ω) / Cathode | `GPIO 27` / `GND` | Sáng liên tục khi Relay đang bị khóa `LATCHED_TRIP` |
| **PZEM-004T v3.0** | `5V` / `GND` / `TX` / `RX` | `VIN` / `GND` / `GPIO 16 (RX2)` / `GPIO 17 (TX2)` | **CẢNH BÁO:** Phía AC 220V của PZEM có điện áp nguy hiểm, chỉ thao tác khi đã rút phích cắm! |

### Các bước kích hoạt ESP32
1. Xem IP mạng LAN của máy tính chạy Docker bằng lệnh `ipconfig` (ví dụ `192.168.1.100`).
2. Mở file [.env](../.env), sửa dòng:
   ```ini
   HARDWARE_MODE=HYBRID_REAL
   LAN_BROKER_IP=192.168.1.100
   ```
3. Chạy lại chứng chỉ TLS để gắn IP LAN vào SAN:
   ```powershell
   .\venv\Scripts\python.exe scripts\generate_certs.py
   docker compose restart mosquitto
   ```
4. Mở file [esp32_relay_pzem.ino](./esp32_iot_relay/esp32_relay_pzem.ino), điền `WIFI_SSID`, `WIFI_PASS`, `MQTT_HOST` và dán nội dung file `./certs/ca.crt` vào `EDGE_ROOT_CA`, sau đó nạp code cho ESP32 bằng Arduino IDE.
5. Khi ESP32 kết nối Wi-Fi thành công, dữ liệu `DEV_003` sẽ tự động hiển thị trực tiếp trên Grafana song song với `DEV_001` (CNC) và `DEV_002` (HVAC)!

---

### Cho AI học lại từ số đo thật (làm sau khi `DEV_003` đã lên Grafana)

Model chung học theo máy CNC mô phỏng nên sẽ báo nhầm với tải khác. Phải cho AI học số đo của chính tải này.

1. Để tải chạy **bình thường**, không tạo lỗi, máy tính không ngủ. Tối thiểu 1 giờ, nên từ 1 ngày trở lên và đủ các chế độ (ví dụ quạt số 1, 2, 3).
2. Xem thử kết quả, chưa lưu gì:
   ```powershell
   .\venv\Scripts\python.exe scripts\train_ai_device.py --hours 24 --chi-thu
   ```
3. Học và lưu model:
   ```powershell
   .\venv\Scripts\python.exe scripts\train_ai_device.py --hours 24
   ```
   Muốn chọn đúng khoảng giờ máy chạy tốt: `--tu "2027-01-05 08:00" --den "2027-01-07 17:00"`.
4. Cho AI dùng model mới:
   ```powershell
   docker compose restart ai_engine
   docker compose logs ai_engine | Select-String "RIENG"
   ```

Cần biết:
- Script tự bỏ mẫu lúc tắt máy, lúc vừa bật, lúc vượt ngưỡng. Nó **không** biết bạn đã tiêm lỗi cos φ hay chạy không tải, nên đừng tiêm lỗi lúc thu.
- Nếu báo nhầm trên 2 % thì script không lưu model. Hãy thu thêm số đo.
- Số đo của `esp32_sim.py` được đánh dấu mô phỏng và bị bỏ qua. Muốn tập trước khi có mạch thì thêm `--mo-phong`; kết quả khi đó **không** được gọi là số đo thật.
- PZEM-004T không đo sóng hài và dòng rò, nên AI không học được hai đại lượng này.
- Isolation Forest bắt kém lỗi chỉ sụt áp; lỗi đó do luật IEC ở lớp 1 lo.
- Quay về model chung: xóa `ai-service/models/devices/DEV_003.joblib` rồi restart `ai_engine`.

---

## 2. Cấu hình Phương án 2B: Đọc đồng hồ Modbus RTU thật (PZEM-004T / SDM630 qua USB-to-RS485)

Nếu bạn cắm trực tiếp đồng hồ **PZEM-004T** hoặc **Eastron SDM630 (3 pha)** vào máy tính Windows qua mạch chuyển **USB-to-RS485** (ví dụ cổng `COM3`):
1. Trong file [.env](../.env), cấu hình:
   ```ini
   HARDWARE_MODE=HYBRID_REAL
   REAL_METER_ENABLED=true
   REAL_METER_DRIVER=PZEM004T_RTU   # Hoac SDM630_RTU / PAC3200_TCP
   REAL_METER_SERIAL_PORT=COM3
   REAL_METER_BAUDRATE=9600
   REAL_METER_SLAVE_ID=1
   ```
2. Chạy Gateway đọc cổng COM trên Windows (vì Docker Desktop Windows không map trực tiếp cổng `COMx`):
   ```powershell
   .\venv\Scripts\python.exe scripts\modbus_to_mqtt.py
   ```

---

## 3. Lưu ý chuyển đổi sang tủ điện 3 pha nhà máy thật (Phương án 3)
* **Tuyệt đối không dùng Relay 5V 10A để cắt trực tiếp tải động lực 3 pha 380V.**
* Đấu tiếp điểm Relay 5V vào **mạch cuộn hút A1–A2 của Contactor 3 pha (Khởi động từ)** hoặc **cuộn cắt Shunt Trip (MX) của MCCB** (IEC 60947-2 / IEC 60947-4-1).
* Dùng đồng hồ **Siemens SENTRON PAC3200** (đặt `REAL_METER_DRIVER=PAC3200_TCP` + `REAL_METER_TCP_HOST=<IP đồng hồ>`) hoặc **Eastron SDM630** (`REAL_METER_DRIVER=SDM630_RTU`).
