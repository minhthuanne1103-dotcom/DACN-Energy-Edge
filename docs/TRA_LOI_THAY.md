# Trả lời các câu hỏi của thầy

Mỗi mục có câu trả lời ngắn để nói, sau đó là chỗ mở ra cho thầy xem.

## 1. "Có thống kê RAM chưa?"

**Trả lời:** Dạ có. Hệ thống đo RAM và CPU của cả 6 container mỗi 5 giây, vẽ lên Grafana và xuất bảng nhỏ nhất, trung bình, lớn nhất. Cả hạ tầng dùng khoảng 770 MB, riêng container AI khoảng 133 MB.

| Container | Giới hạn (MB) | RAM trung bình (MB) | RAM lớn nhất (MB) |
|---|---|---|---|
| edge_grafana | 640 | 494 | 498 |
| edge_ai_engine | 512 | 133 | 133 |
| edge_influxdb | 512 | 91 | 94 |
| edge_postgres | 256 | 29 | 29 |
| edge_modbus_gateway | 192 | 21 | 22 |
| edge_mosquitto | 128 | 2 | 3 |
| **Tổng** | **2240** | **769** | **772** (cùng một thời điểm) |

Đo 55 giây ngày 27/12/2026 trên PC Windows (Docker Desktop), vài phút sau khi khởi động. Lúc mới khởi động Grafana có thể lên 519 MB (81 % giới hạn). Số này trùng với Bảng 3.8 trong báo cáo và slide 13.

**Cho thầy xem:**
- Dashboard: http://localhost:3000/d/ha-tang-edge
- Đo lại tại chỗ trong 1 phút: `python scripts/resource_monitor.py --seconds 60`, kết quả ở `benchmark/THONG_KE_RAM.md`
- RAM lúc AI bị ép chạy tối đa (khoảng 250 MB), độ trễ, độ chính xác: `benchmark/BAO_CAO_BENCHMARK.md`

**Nếu thầy hỏi "đo rồi dùng làm gì?":** Nhờ đo mới biết Grafana đã dùng 83 % giới hạn cũ 384 MB, có nguy cơ bị Docker tắt vì hết bộ nhớ, nên nhóm nâng lên 640 MB.

**Nếu thầy hỏi vì sao hai số RAM của AI khác nhau:** 133 MB là số Docker tính cho container. Biểu đồ "RAM của riêng tiến trình" ghi 178 MB vì nó tính cả phần file thư viện nạp vào bộ nhớ.

## 2. "Thiết lập hạ tầng gì trong đó?"

**Trả lời:** Dạ hạ tầng gồm 6 container do Docker Compose dựng, chạy trên một máy đặt tại xưởng (máy Edge).

```
Đồng hồ điện --Modbus--> Gateway --MQTT/TLS--> Mosquitto --> AI Engine --> InfluxDB, PostgreSQL --> Grafana
                                                                 |
                              Relay <------ lệnh ngắt / cắt tải -+
```

| Container | Làm gì | Vì sao cần |
|---|---|---|
| Gateway | Đọc 36 thanh ghi Modbus mỗi giây, đổi sang JSON | Đồng hồ điện chỉ nói Modbus. Mất kết nối MQTT thì lưu tạm vào SQLite |
| Mosquitto | Chuyển tin MQTT | Có TLS, mật khẩu và phân quyền từng tài khoản |
| AI Engine | Kiểm tra an toàn, chạy AI, tối ưu điện | Nơi ra quyết định |
| InfluxDB | Lưu số đo mỗi giây | Chuyên cho dữ liệu theo thời gian |
| PostgreSQL | Lưu nhật ký sự cố, lịch sử relay | Dữ liệu dạng bảng có quan hệ |
| Grafana | Vẽ dashboard | Người vận hành theo dõi |

Mỗi container có giới hạn RAM riêng và tự khởi động lại khi lỗi. Đồng hồ điện và relay hiện là **chương trình mô phỏng**.

## 3. "Giám sát gì?"

**Trả lời:** Dạ giám sát hai phần: thiết bị điện và chính hạ tầng.

| Phần | Giám sát | Khi vượt ngưỡng |
|---|---|---|
| An toàn điện | Điện áp, lệch pha, dòng, nhiệt động cơ, dòng rò | Ngắt relay và khóa, phải reset bằng tay |
| Dấu hiệu sớm | Điểm bất thường của AI | Chỉ cảnh báo, không ngắt |
| Tiết kiệm điện | Công suất đỉnh, cos φ, sóng hài, chạy không tải, tiền điện | Cắt tải phụ HVAC hoặc khuyến nghị |
| Hạ tầng | RAM, CPU từng container, thời gian suy luận của AI | Bộ đo in cảnh báo từ 80 % RAM |

## 4. "Xài model gì?"

**Trả lời:** Dạ model **Isolation Forest** của thư viện scikit-learn, thuộc loại phát hiện bất thường. Đây **không phải** ChatGPT hay mô hình ngôn ngữ.

| | |
|---|---|
| Cấu hình | 150 cây, mỗi cây 256 mẫu, `contamination` 0,015 |
| Đầu vào | 10 đặc trưng tính từ điện áp, dòng, cos φ, sóng hài, công suất |
| Đầu ra | Một điểm số; dưới 0 là bất thường |
| Kích thước | 2,7 MB, không cần GPU |
| Tốc độ | Khoảng 10 đến 12 ms một mẫu |
| Trên tập kiểm thử mô phỏng | Recall 100 %, precision 73,9 %, báo nhầm 3,48 %, ROC-AUC 0,998 |

**Cách nó hoạt động:** Mô hình chia dữ liệu bằng các câu hỏi ngẫu nhiên, ví dụ "cos φ dưới 0,85 không?". Điểm bình thường nằm giữa đám đông nên phải hỏi nhiều lần mới tách riêng được. Điểm bất thường nằm lẻ loi nên vài câu là tách ra. Tách càng nhanh thì càng bất thường.

**Vì sao chọn nó:** Chỉ cần dữ liệu lúc máy chạy bình thường để học, vì dữ liệu máy hỏng rất hiếm. Nó cũng nhẹ, chạy được trên máy không có GPU.

## 5. "AI local là gì, chưa hiểu rõ"

**Trả lời:** Dạ "local" nghĩa là model nằm trong file ngay trên máy tại xưởng và được tính toán tại đó. Khi chạy không gọi Internet, không gửi số liệu điện ra ngoài.

Trình tự mỗi giây:
1. Nhận số đo từ Gateway.
2. Luật an toàn IEC kiểm tra trước. Vượt ngưỡng nguy hiểm thì ngắt ngay, không chờ AI.
3. Đổi số đo thành 10 đặc trưng rồi đưa vào model `iso_forest.joblib` đã nạp sẵn trong RAM.
4. Điểm dưới 0 trong 3 giây liên tiếp thì cảnh báo, **kèm lý do**.

**Vì sao đã có luật mà còn cần AI:** Luật chỉ bắt lỗi đã vượt ngưỡng. Khi kẹt ổ bi, dòng trung bình vẫn dưới 18 A nên rơ le không ngắt, nhưng dòng giật và cos φ tụt. AI nhìn nhiều đại lượng cùng lúc nên thấy được.

Cảnh báo thật ghi được khi thử kịch bản 6 (kẹt ổ bi):

> AI phat hien bat thuong. Ly do chinh: cos(phi) (-10.3 sigma), Dong thay doi dot ngot (+19.3 sigma), Do giat dong 5s (+23.0 sigma)

"-10,3 sigma" nghĩa là cos φ thấp hơn mức bình thường 10,3 lần độ dao động thường ngày. Lý do được tìm bằng cách trả từng đặc trưng về mức bình thường rồi chấm lại, xem cái nào làm điểm tăng nhiều nhất (`ai-service/ai_explain.py`). Nó cho biết **đại lượng nào lạ**, chưa kết luận bộ phận nào hỏng.

**Chứng minh cho thầy:** chạy AI trong container bị cắt mạng:

```powershell
docker run --rm --network none -v "${PWD}/scripts:/s:ro" dacn-energy-edge-ai_engine python /s/thu_offline.py
```

Kết quả: báo không có mạng nhưng vẫn chấm được mẫu bình thường (+0,088) và mẫu kẹt ổ bi (-0,108).

## 6. "Tại sao dữ liệu có sẵn?"

**Trả lời:** Dạ nhóm chưa có máy CNC và đồng hồ điện thật, nên dữ liệu là mô phỏng. Có hai loại, khác nhau:

| | Dữ liệu để học | Dữ liệu lúc chạy |
|---|---|---|
| Ở đâu | File `dataset/energy_training_data.csv`, 6000 mẫu | Không có file; bộ mô phỏng tạo mới mỗi giây, gửi qua Modbus |
| Để làm gì | 3600 mẫu bình thường để học, 2400 mẫu khác có chèn sự cố để kiểm tra | Giám sát trực tiếp |
| Tạo bởi | `scripts/train_ai_model.py` | `scripts/modbus_sim_server.py` |

Phải có dữ liệu trước vì AI cần học "bình thường" rồi mới nhận ra "bất thường".

**Nói thẳng hạn chế:** tập học và tập kiểm tra cùng do một chương trình sinh ra nên kết quả đẹp hơn thực tế. Nhóm đã thử thêm một model riêng trên số đo thật (bộ UCI, điện một hộ gia đình ở Pháp): ROC-AUC 0,951, recall 59,4 % với sự cố do nhóm chèn vào. Có đồng hồ thật thì thu số đo máy đó rồi chạy `scripts/train_ai_device.py` để AI học lại; script đã viết và thử bằng ESP32 giả lập, chưa thử trên mạch thật.

## 7. "Ngưỡng lấy ở đâu?"

Bảng 12 nguồn ở [NGUON_GOC_THONG_SO.md](NGUON_GOC_THONG_SO.md). Ba điểm cần nói đúng:

- **Hệ số nhiệt** (2,2 và 8 trong công thức I²t) do nhóm chọn để mô phỏng đặc tính "dòng càng lớn ngắt càng nhanh", không phải số chép từ IEC.
- **ISO 50001** chỉ yêu cầu quản lý và cải tiến việc dùng điện. Mức 19,5 kW và việc cắt HVAC là thiết kế của nhóm.
- **Cửa sổ công suất đỉnh** trong demo là 60 giây, không phải 15 phút.

## 8. Demo 3 phút theo câu hỏi của thầy

| Bước | Làm | Nói |
|---|---|---|
| 1 | Mở dashboard `ha-tang-edge` | RAM từng container (câu 1, 2) |
| 2 | Phím **6** | Relay vẫn xanh nhưng AI báo, đọc phần "Lý do chính" (câu 4, 5) |
| 3 | Phím **5**, rồi **10** | Dòng rò: luật IEC ngắt ngay, phải reset bằng tay (câu 3) |
| 4 | Chạy `thu_offline.py` | Cắt mạng AI vẫn chạy (câu 5) |

Các phím còn lại xem [CAM_NANG_DEMO.md](CAM_NANG_DEMO.md).
