# Cẩm nang chạy demo (VS Code hoặc terminal)

## 1. Khởi động
1. Mở Docker Desktop, đợi báo **Engine running**.
2. VS Code: `Terminal > Run Task > 1. Khoi dong toan bo he thong` (hoặc chạy `.\run_all.bat`).
   `run_all.bat` dựng 6 container và mở 3 cửa sổ + trình duyệt:
   - **1. MODBUS 3-PHASE SIMULATOR**: giả lập đồng hồ điện (DEV_001 CNC cổng 5020, DEV_002 HVAC cổng 5021).
   - **2. IOT RELAY ACTUATOR**: giả lập contactor; in khung đỏ `[RELAY TRIP + LATCH]` khi ngắt.
   - **3. BANG DIEU KHIEN DEMO**: gõ phím 0–12 rồi Enter để tạo kịch bản.
   - **Trình duyệt Grafana**: http://localhost:3000/d/industrial-energy-ai (làm mới 5 s).
3. Cách khác: task `3. Demo tu phuc hoi...` (`scripts/demo.ps1`) — một cửa sổ vừa giám sát, tự sửa lỗi, vừa in sự cố trực tiếp có màu; tiêm lỗi bằng task `Tiem loi nhanh` hoặc `scripts\tiem.ps1 <1..10>`.

## 2. Bảng phím (cửa sổ 3 / `fault_injector.py`)
| Phím | Kịch bản | Thời gian | Kết quả mong đợi |
|---|---|---|---|
| 1 | Khởi động CNC có inrush ~4.2×Ie | 2 s | Nhiệt lên ~71 %, **không ngắt** (IEC 60947-4-1) |
| 2 | Quá tải nhiệt 2.3–2.6×Ie | 15 s | AI cảnh báo → THERMAL_WARNING → TRIP + LATCH sau ~6–10 s |
| 3 | Sụt áp sâu ~168 V | 10 s | TRIP + LATCH sau 4 s (IEEE 1159) |
| 4 | Lệch áp 3 pha > 5 % / mất pha | 8 s | TRIP + LATCH sau 2 s (NEMA MG1) |
| 5 | Dòng rò ~380 mA | 6 s | TRIP tức thời ~1 s (IEC 60364-4-42) |
| 6 | Kẹt ổ bi (lỗi tinh vi) | 15 s | **Không ngắt**, AI_EARLY_WARNING sau 3 s |
| 7 | Hỏng tụ bù cos φ ≈ 0.68 | 15 s | Không ngắt; khuyến nghị APFC + tính Qc |
| 8 | Chạy không tải | 15 s | IDLE_WASTE_ADVISORY sau 6 s (VNĐ/giờ) |
| 9 | Vượt đỉnh công suất | 75 s | SHED_LOAD cắt HVAC (DEV_002), giữ CNC |
| 10 | MANUAL RESET DEV_001 | – | Đóng điện lại CNC, xóa lỗi |
| 11 | MANUAL RESET DEV_002 và DEV_003 | – | Bật lại HVAC / ESP32 |
| 12 | Xóa kịch bản đang chạy | – | Về vận hành bình thường |
| 0 | Thoát | | |

Sau phím 2, 3, 4, 5 relay bị **khóa LATCH**: phải bấm **10** mới có dòng trở lại (IEC 60204-1). Sau phím 9 bấm **11**.

## 3. Thứ tự trình diễn ~5 phút
`1 → 2 → 10 → 3 → 10 → 4 → 10 → 5 → 10 → 6 (chờ 15 s hoặc 12) → 7 (12) → 8 (12) → 9 → 11 → 12`

Bản rút gọn 2–3 phút: `1 → 5 → 10 → 6 → 9 → 11`.

## 4. Ngưỡng (khớp `ai-service/app.py`)
| Thông số | Bình thường | Cảnh báo | Hành động |
|---|---|---|---|
| Điện áp | 209–231 V | < 198 V (0.90 pu) hoặc > 242 V (1.10 pu); hồi phục ≥ 0.92 / ≤ 1.08 pu | < 187 V (0.85 pu) hoặc > 253 V (1.15 pu) ≥ 4 s → TRIP + LATCH |
| VUF | < 2 % | 2–5 % DERATING_WARNING | > 5 % hoặc mất pha ≥ 2 s → TRIP + LATCH |
| Dòng / nhiệt I²t | < 1.15×Ie | nhiệt ≥ 75 % | nhiệt 100 % → TRIP; ≥ 8×Ie → TRIP tức thời |
| Dòng rò | vài mA | 100–299 mA | ≥ 300 mA (DEV_001/002) hoặc ≥ 30 mA (DEV_003) → TRIP |
| cos φ, THD_V | cos φ ≥ 0.90, THD_V ≤ 6.5 % | THD_V > 6.5 % | cos φ < 0.90 ≥ 4 s → khuyến nghị tụ bù (không cắt CNC) |
| Công suất đỉnh | < 19.5 kW | – | trung bình 60 s > 19.5 kW ≥ 4 s → SHED_LOAD HVAC |
| Điểm AI | > 0 | – | < 0 liên tục ≥ 3 s → AI_EARLY_WARNING (không ngắt) |

**Lưu ý trung thực:** cửa sổ công suất đỉnh trong code là **60 giây** (mô phỏng cho demo), không phải 15 phút như bảng giá điện thật; vì vậy phím 9 chạy 75 s. Số đo vận hành là **mô phỏng**; xem `docs/NGUON_GOC_THONG_SO.md` để biết nguồn của từng ngưỡng.

## 5. Thao tác sau demo
- Task `Dung he thong (stop_all.bat)` hoặc `.\stop_all.bat`.
- Phím 12 + 10 + 11 đưa mọi thứ về trạng thái ban đầu.
