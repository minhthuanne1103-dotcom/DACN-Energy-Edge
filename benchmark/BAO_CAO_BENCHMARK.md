# Báo cáo benchmark AI Local (Anomaly Engine Service)

File này được **tự sinh lại sau mỗi lần chạy** `scripts/benchmark_ai.py`; dữ liệu gốc từng lần nằm ở `benchmark/ai_benchmark_runs.csv` và bảng PostgreSQL `ai_benchmark_runs`.

- **RAM nền**: RAM container AI khi đang nhận dữ liệu thật từ MQTT (đo bằng `docker stats`).
- **RAM tải nặng**: RAM container khi bắt suy luận liên tục (probe chạy trong container).
- **CPU**: phần trăm của 1 nhân CPU (100 % = dùng hết 1 nhân).
- **Độ trễ**: thời gian xử lý 1 mẫu = chuẩn hóa + dự đoán + chấm điểm (đúng như AI engine).
- **Độ chính xác**: đo trên tập kiểm thử độc lập (mô hình chưa từng thấy khi huấn luyện).

## Lịch sử từng lần chạy

| Lần | Thời gian | Ghi chú | Commit | RAM nền TB (MB) | RAM tải nặng tối đa (MB) | CPU tải nặng TB (%) | Độ trễ TB (ms) | p95 (ms) | Mẫu/giây | ROC-AUC | Báo động giả (%) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 2026-12-26 23:09:29 | Lan 1 - co so (Isolation Forest, 2 thiet bi) | 669b4f3 | 136.0 | 249.6 | 91.6 | 11.242 | 14.839 | 89 | 0.9983 | 3.48 |
| 2 | 2026-12-26 23:10:06 | Lan 2 - do lai de kiem tra do on dinh | 669b4f3 | 137.3 | 252.0 | 91.2 | 9.998 | 11.654 | 100 | 0.9983 | 3.48 |
| 3 | 2026-12-26 23:40:46 | Lan 3 - sau khi ghim phien ban, model nap san (khong tu train lai) | 669b4f3 | 133.4 | 244.6 | 90.8 | 9.919 | 11.914 | 101 | 0.9983 | 3.48 |
| 4 | 2026-12-26 23:41:30 | Lan 4 - tai nang 30s de kiem tra on dinh | 669b4f3 | 133.5 | 245.8 | 98.3 | 9.746 | 11.403 | 103 | 0.9983 | 3.48 |

## Chi tiết lần chạy gần nhất (lần 4)

### Bộ nhớ

| Thời điểm | RAM (MB) |
|---|---|
| Tiến trình probe sau khi nạp thư viện | 139.9 |
| Sau khi nạp mô hình Isolation Forest (2732.0 KB, 150 cây) | 157.3 |
| Đỉnh của tiến trình probe | 160.9 |
| Container, nền, trung bình / tối đa | 133.5 / 133.6 |
| Container, tải nặng, trung bình / tối đa | 238.4 / 245.8 |
| Giới hạn RAM của container | 512 |

### Độ chính xác theo từng loại sự cố (tập kiểm thử độc lập)

| Sự cố | Tỉ lệ phát hiện (recall) |
|---|---|
| Quá tải động cơ (OVERLOAD) | 100.0 % |
| Lệch pha áp/dòng (PHASE_UNBALANCE) | 100.0 % |
| Sóng hài cao + PF thấp (LOW_PF_HARMONIC) | 100.0 % |
| Sụt áp (VOLTAGE_SAG) | 100.0 % |
| Mòn ổ trục, lỗi tinh vi (BEARING_WEAR) | 100.0 % |
| Khởi động động cơ hợp lệ, báo nhầm (INRUSH_NORMAL) | 100.0 % |

### So với lần 3

| Chỉ số | Lần trước | Lần này | Chênh lệch |
|---|---|---|---|
| RAM nền TB (MB) | 133.4 | 133.5 | +0.1 |
| RAM tải nặng tối đa (MB) | 244.6 | 245.8 | +1.2 |
| CPU tải nặng TB (%) | 90.8 | 98.3 | +7.5 |
| Độ trễ TB (ms) | 9.919 | 9.746 | -0.173 |
| Mẫu/giây | 101 | 103 | +2 |
| ROC-AUC | 0.9983 | 0.9983 | +0.0000 |

