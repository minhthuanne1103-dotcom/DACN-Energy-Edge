# AI Local Anomaly Detection: giải thích chi tiết

Tài liệu này trả lời câu hỏi "AI Local là gì, chạy ở đâu, học từ dữ liệu nào, kết quả đo được ra sao" cho phần tuần 5, 6, 7 của phiếu tiến độ. Mọi con số trong tài liệu là **số đo thật** từ `scripts/benchmark_ai.py` (lịch sử từng lần ở `benchmark/ai_benchmark_runs.csv`) và từ `scripts/train_ai_model.py`.

## 1. "Local" nghĩa là gì

| | AI trên đám mây (Cloud) | AI Local của đồ án |
|---|---|---|
| Chạy ở đâu | Máy chủ ngoài Internet | Container `edge_ai_engine` trên chính máy Edge đặt tại nhà máy |
| Dữ liệu | Phải gửi số liệu điện ra ngoài | Số liệu **không rời** khỏi mạng nhà máy |
| Khi mất Internet | Ngừng phát hiện | **Vẫn chạy bình thường** (không có lời gọi mạng ngoài nào) |
| Độ trễ | Phụ thuộc đường truyền | Khoảng 10 ms cho một mẫu, đo trong container |
| Chi phí | Trả theo lượt gọi | Không tốn phí; mô hình nặng 2.7 MB, container dùng khoảng 133 MB RAM |

Cụ thể trong đồ án: mô hình Isolation Forest được nạp thẳng vào tiến trình Python của `ai-service/app.py` (thư viện scikit-learn). Không có API ngoài, không có mô hình ngôn ngữ, không tải gì từ mạng lúc chạy. Container giao tiếp với Mosquitto, InfluxDB, PostgreSQL qua mạng nội bộ của Docker.

## 2. Vì sao đã có luật IEC mà vẫn cần AI

Lớp 1 (`IEC_SAFETY`) là các luật cứng: quá tải nhiệt, sụt áp, lệch pha, dòng rò. Luật cứng chỉ bắt được lỗi **đã vượt ngưỡng**.

Lỗi tinh vi như **mòn ổ trục** thì khác: dòng trung bình vẫn thấp hơn định mức (khoảng 14.8 A so với Ie = 18 A) nên rơ le nhiệt không cắt, nhưng dòng dao động giật mạnh, hệ số công suất tụt và sóng hài tăng. Chỉ khi nhìn **tổ hợp** nhiều đại lượng và **xu hướng theo thời gian** mới thấy bất thường. Đó là việc của lớp 2 (AI). AI ở đây chỉ **cảnh báo sớm** (`AI_EARLY_WARNING`) để bảo trì dự đoán, không tự ngắt thiết bị. Quyền ngắt thuộc về luật cứng IEC, vì luật cứng giải thích được và đúng tiêu chuẩn an toàn.

## 3. Luồng dữ liệu

```
Đồng hồ điện (Modbus TCP/RTU, mô phỏng)
   -> edge_gateway   (đọc thanh ghi, đóng gói JSON)
   -> Mosquitto      (MQTT over TLS 8883, có user/password + ACL)
   -> edge_ai_engine (1. luật IEC  2. AI Isolation Forest  3. tối ưu năng lượng)
        -> InfluxDB   (chuỗi thời gian, cho biểu đồ)
        -> PostgreSQL (nhật ký bất thường, lịch sử relay, benchmark)
        -> MQTT lệnh  -> IoT Relay (ngắt/đóng, khóa LATCH theo IEC 60204-1)
   -> Grafana (dashboard)
```

## 4. Tiền xử lý dữ liệu và chọn đặc trưng

Mỗi giây gateway đọc một bản ghi thô: điện áp 3 pha, dòng 3 pha, công suất, PF, sóng hài. AI **không** dùng số thô mà chuyển thành **10 đặc trưng tương đối** (chia cho định mức của máy), nhờ đó cùng một mô hình dùng được cho máy có công suất khác:

| # | Đặc trưng | Ý nghĩa | Bắt lỗi nào |
|---|---|---|---|
| 1 | `v_pu` | Điện áp trung bình / 220 V | Sụt áp, quá áp |
| 2 | `vuf_pct` | Độ lệch pha điện áp (%) | Mất pha, lệch pha |
| 3 | `i_load_ratio` | Dòng trung bình / Ie | Mức tải |
| 4 | `i_max_ratio` | Dòng pha lớn nhất / Ie | Quá tải, lệch tải |
| 5 | `pf` | Hệ số công suất | Hỏng tụ bù |
| 6 | `thd_v_pct` | Méo hài điện áp (%) | Sóng hài |
| 7 | `p_load_ratio` | Công suất / công suất định mức | Mức tải |
| 8 | `i_rolling_std` | Độ lệch chuẩn dòng trong cửa sổ 5 mẫu | **Mòn ổ trục** (dòng giật) |
| 9 | `pf_rolling_mean` | PF trung bình cửa sổ 5 mẫu | Xu hướng PF |
| 10 | `delta_i_ratio` | Thay đổi dòng so với mẫu trước | Biến động đột ngột |

Các bước xử lý:
1. **Cửa sổ trượt 5 mẫu** để tính các đặc trưng 8, 9, 10 (đưa yếu tố thời gian vào).
2. **Chuẩn hóa `StandardScaler`**: đưa mỗi đặc trưng về trung bình 0, độ lệch chuẩn 1. Scaler chỉ được `fit` trên **tập huấn luyện**, rồi áp dụng sang tập kiểm thử (không rò rỉ dữ liệu).
3. **Bỏ qua mẫu không đáng chấm điểm**: lúc máy đã ngắt điện (dòng gần 0), lúc đang khởi động hợp lệ (xem mục 6), và khi relay đang bị khóa sau sự cố.

## 5. Thuật toán và cách huấn luyện

**Isolation Forest** (Liu, Ting, Zhou, IEEE ICDM 2008). Ý tưởng: chọn ngẫu nhiên một đặc trưng và một giá trị cắt, chia dữ liệu liên tục. Điểm **bất thường nằm lẻ loi** nên bị tách ra sau rất ít lần cắt; điểm bình thường nằm trong đám đông nên cần nhiều lần cắt. Độ sâu trung bình càng nhỏ thì điểm càng bất thường.

| Tham số | Giá trị |
|---|---|
| Số cây | 150 |
| Mẫu mỗi cây | 256 |
| `contamination` | 0.015 (kỳ vọng khoảng 1.5 % mẫu bất thường) |
| Cách học | **Bán giám sát**: chỉ học từ dữ liệu vận hành **bình thường**, không cần nhãn lỗi |
| Đầu ra | `decision_function` (điểm, càng âm càng bất thường) và `predict` (-1 là bất thường) |

Vì sao chọn Isolation Forest mà không phải Autoencoder (phiếu tuần 6 ghi "Isolation Forest / Autoencoder", nghĩa là chọn một):
- Chỉ cần dữ liệu bình thường để học (nhà máy thật rất ít dữ liệu lỗi có nhãn).
- Nhẹ: 2.7 MB, không cần GPU, không cần thêm thư viện học sâu (container nhỏ, chạy được trên thiết bị biên yếu).
- Nhanh và ổn định, huấn luyện trong vài giây.
- Autoencoder là hướng mở rộng nếu sau này có nhiều dữ liệu thật; hiện **chưa được cài đặt** trong đồ án.

**Quy tắc quyết định trong `app.py`:** AI chỉ báo `AI_EARLY_WARNING` khi mô hình gắn nhãn bất thường **3 mẫu liên tiếp** (3 giây). Quy tắc này lọc nhiễu: một mẫu lệch đơn lẻ sẽ không gây báo động.

**Dữ liệu:** do đồ án chưa có máy thật, dữ liệu là **mô phỏng** vận hành CNC 3 pha 380 V (Ie = 18 A), tạo bởi `scripts/train_ai_model.py` với seed cố định nên tái lập được.

| Tập | Số mẫu | Nội dung |
|---|---|---|
| Huấn luyện | 3600 | Chỉ vận hành bình thường (chu kỳ gia công nhẹ, vừa, nặng) |
| Kiểm thử độc lập | 2400 | Bình thường + 11 đoạn sự cố: quá tải, sụt áp, lệch pha, PF thấp kèm sóng hài, mòn ổ trục, 2 lần khởi động hợp lệ |

Hai tập được chia **theo thời gian** (train trước, test sau) và mô hình chưa từng thấy tập kiểm thử khi học.

## 6. Kết quả đo được

### 6.1. Độ chính xác (tập kiểm thử 2400 mẫu, kết quả giống nhau cả 4 lần đo)

| | Dự đoán bình thường | Dự đoán bất thường |
|---|---|---|
| Thực tế bình thường (2185) | 2109 | 76 |
| Thực tế bất thường (215) | 0 | 215 |

| Chỉ số | Giá trị |
|---|---|
| Accuracy | 96.83 % |
| Recall (tỉ lệ bắt được lỗi) | 100 % |
| Precision | 73.88 % |
| F1 | 84.98 % |
| Tỉ lệ báo động giả (FPR) | 3.48 % (76/2185 mẫu bình thường) |
| ROC-AUC | 0.9983 |

Tỉ lệ phát hiện theo từng loại sự cố: quá tải 100 %, lệch pha 100 %, sóng hài kèm PF thấp 100 %, sụt áp 100 %, **mòn ổ trục 100 %**.

**Cách đọc cho đúng:** mô hình ưu tiên **không bỏ sót lỗi** (recall 100 %), đổi lại có báo động giả (precision khoảng 74 %, nghĩa là cứ 4 cảnh báo có khoảng 1 cảnh báo nhầm tính theo từng mẫu). Quy tắc "3 mẫu liên tiếp" ở mục 5 giảm bớt báo nhầm trong vận hành thật.

**Lưu ý về khởi động động cơ (INRUSH):** mô hình thô gắn nhãn bất thường cho các mẫu dòng khởi động 4.2 lần Ie (vì chúng trông khác vận hành bình thường). Đồ án xử lý việc này ở lớp 1: nếu dòng vọt cao nhưng tích lũy nhiệt chưa đủ lớn thì ghi `INRUSH_ABSORBED` và **không chạy AI** cho mẫu đó. Vì vậy báo động giả do khởi động không xảy ra ở hệ thống, nhưng đó là nhờ luật bổ sung, không phải nhờ riêng mô hình.

### 6.2. Tài nguyên và tốc độ của container AI

Ba pha đo, mỗi lần chạy lưu 1 dòng vào CSV, PostgreSQL và Grafana:
- **Pha nền:** container nhận dữ liệu thật từ MQTT (2 thiết bị, mỗi giây 1 mẫu mỗi thiết bị).
- **Pha tải nặng:** chạy vòng lặp suy luận liên tục trong container để tìm giới hạn.
- Tiến trình thăm dò đo riêng RAM từng giai đoạn nạp.

| Lần | Ghi chú | RAM nền TB (MB) | RAM tải nặng tối đa (MB) | CPU nền (%) | CPU tải nặng TB (%) | Độ trễ TB / p95 (ms) | Mẫu/giây |
|---|---|---|---|---|---|---|---|
| 1 | Cơ sở | 136.0 | 249.6 | 2.6 | 91.6 | 11.24 / 14.84 | 89 |
| 2 | Đo lại, kiểm tra ổn định | 137.3 | 252.0 | 2.5 | 91.2 | 10.00 / 11.65 | 100 |
| 3 | Sau khi ghim phiên bản, model nạp sẵn | 133.4 | 244.6 | 2.4 | 90.8 | 9.92 / 11.91 | 101 |
| 4 | Tải nặng 30 giây | 133.5 | 245.8 | 2.4 | 98.3 | 9.75 / 11.40 | 103 |

Diễn giải:
- **RAM:** nền khoảng 133 MB trên giới hạn 512 MB của container (khoảng 26 %). Khi suy luận liên tục lên tối đa khoảng 250 MB (49 %). Nạp mô hình chỉ thêm khoảng 17 MB.
- **CPU:** ở tải thật, container chỉ dùng khoảng **2.4 %** của một nhân. Con số 90 % trở lên chỉ xuất hiện trong bài thử cố tình suy luận liên tục không nghỉ.
- **Tốc độ:** khoảng 10 ms cho một mẫu (gồm chuẩn hóa, dự đoán và chấm điểm), tức khoảng 100 mẫu/giây trên **một** nhân. Hệ thống hiện chỉ cần 2 mẫu/giây (2 thiết bị, 1 Hz), dư năng lực hơn 40 lần.
- Khi xử lý theo lô, tốc độ lên khoảng 130 000 mẫu/giây. Phần lớn 10 ms/mẫu là chi phí gọi hàm của scikit-learn cho từng mẫu đơn lẻ, không phải do mô hình nặng.
- Các lần đo ổn định: RAM nền lệch dưới 4 MB, độ trễ lệch khoảng 15 % giữa lần nhanh nhất và chậm nhất, độ chính xác giống hệt.

Cách chạy lại và so sánh các lần:

```powershell
C:\Users\Admin\DACN-Energy-Edge\venv\Scripts\python.exe scripts/benchmark_ai.py --label "Ghi chu cua lan nay"
```

Kết quả xuất ra `benchmark/BAO_CAO_BENCHMARK.md` (bảng so sánh với lần trước), `benchmark/ai_benchmark_runs.csv`, bảng PostgreSQL `ai_benchmark_runs`, và 2 ô cuối của dashboard Grafana.

## 7. Thử nghiệm đầu cuối đã làm

Chạy bằng `scripts/fault_injector.py` trên hệ thống thật (Docker + giả lập Modbus + IoT Relay):

| Kịch bản | Kết quả quan sát |
|---|---|
| Quá tải nhiệt kéo dài (mục 2) | AI cảnh báo sớm trước, rồi luật IEC ngắt và **khóa** relay 2 giây sau; ghi `TRIP_OFF` vào PostgreSQL |
| MANUAL RESET (mục 10) | Relay đóng lại, ghi `MANUAL_RESET` |
| Mòn ổ trục (mục 6) | Chỉ AI cảnh báo (`AI_EARLY_WARNING`), **relay không bị ngắt**, đúng thiết kế |

## 8. Chạy khi không có mạng Internet

Rà soát mã nguồn: không có URL Internet nào trong lúc chạy; các container nói chuyện qua mạng nội bộ Docker (đã kiểm tra Mosquitto, InfluxDB, PostgreSQL đều thông từ container AI); MQTT TLS dùng chứng chỉ tự ký nội bộ. Điều kiện: image Docker đã được tải/build sẵn lúc có mạng. `run_all.bat` có đoạn tự chạy lại không build nếu build lỗi vì mất mạng. Đã thử phần AI trong container bị cắt mạng (`--network none`, `scripts/thu_offline.py`): vẫn chấm điểm đúng. Chưa thử ngắt Wi-Fi cho toàn hệ thống.

## 9. Lỗi đã gặp và đã sửa: model không nạp được

Trước đây log báo `Khong the tai model san co ...` rồi tự huấn luyện lại mỗi lần khởi động container. Nguyên nhân: `ai-service/requirements.txt` không ghim phiên bản, container cài scikit-learn mới nhất (1.10.0) trong khi model được lưu bằng 1.9.1; file `.joblib` không đọc được giữa hai phiên bản. Đã sửa: ghim phiên bản (scikit-learn 1.10.0, numpy 2.5.5, pandas 3.1.2, scipy 1.18.1, joblib 1.6.0) và huấn luyện lại model ngay trong môi trường container. Log hiện báo `Da tai thanh cong IsolationForest + StandardScaler (10 features)`. Nếu sau này đổi phiên bản thư viện, chạy lại huấn luyện:

```powershell
docker run --rm -v "${PWD}:/work" -w /work dacn-energy-edge-v4-ai_engine python scripts/train_ai_model.py
```

## 10. Hạn chế (nên nêu trong báo cáo)

- Dữ liệu huấn luyện và kiểm thử đều là **mô phỏng**, do cùng một bộ sinh tạo ra, nên độ chính xác cao (ROC-AUC 0.9983) chưa chứng minh được kết quả trên máy thật. Cần thử với số liệu đo thật (ví dụ ESP32 + PZEM trong phương án 2).
- Báo động giả 3.48 % tính theo mẫu; cần tinh chỉnh `contamination` và quy tắc 3 mẫu theo thực tế nhà máy.
- Mô hình học một trạng thái "bình thường" cố định. Máy đổi chế độ gia công hợp lệ có thể bị báo nhầm; cần huấn luyện lại định kỳ hoặc theo từng chế độ.
- Benchmark chạy trên PC Windows (Docker Desktop, WSL 2), không phải thiết bị biên thật (Raspberry Pi, gateway công nghiệp). Số đo là tương đối; nên đo lại trên phần cứng đích.
- Isolation Forest cho biết "có bất thường" và `ai_explain.py` nêu **đại lượng nào lệch nhiều nhất**, nhưng chưa chẩn đoán được bộ phận nào hỏng. Khi nhiều đại lượng cùng lệch (như quá tải), thứ tự lý do chỉ mang tính tham khảo.

## 11. Huấn luyện bằng dữ liệu đo thật (UCI Household Power Consumption)

Theo yêu cầu của thầy, AI được huấn luyện thêm bằng **số đo thật**: bộ dữ liệu công khai *Individual household electric power consumption* (Hebrail & Berard, EDF R&D, Pháp, 2006 đến 2010; tải từ UCI Machine Learning Repository). Script: `scripts/train_ai_real.py`. Kết quả chi tiết: `benchmark/KET_QUA_DU_LIEU_THAT.json`. Mô hình lưu **riêng** (`iso_forest_real.joblib`, `scaler_real.joblib`, `model_meta_real.json`), không thay mô hình đang chạy trong hệ thống.

### 11.1. Dữ liệu và cách chia

| | |
|---|---|
| Nguồn | Một hộ gia đình, 1 pha 230 V, đo mỗi **1 phút** |
| Quy mô | 2 075 259 dòng; bỏ 25 979 dòng thiếu (`?`) còn 2 049 280 |
| Huấn luyện | 2007 đến 2008: 1 048 421 mẫu |
| Kiểm thử độc lập | 2009 đến 2010: 978 714 mẫu (mô hình chưa từng thấy) |
| Giá trị tham chiếu | `I_ref` = 14.6 A, `P_ref` = 3.45 kW, lấy từ phân vị 95 % của **tập huấn luyện** (không rò rỉ dữ liệu) |

Đặc trưng còn **8** (bỏ `vuf_pct` và `thd_v_pct` vì dữ liệu 1 pha, không đo lệch pha, không đo sóng hài): `v_pu`, `i_load_ratio`, `i_max_ratio`, `pf` (tính từ công suất tác dụng và phản kháng), `p_load_ratio`, `i_rolling_std`, `pf_rolling_mean`, `delta_i_ratio`. Các cửa sổ 5 mẫu chỉ tính trên đoạn dữ liệu liên tục (không có khoảng trống thời gian). Tham số: 150 cây, mỗi cây 4096 mẫu, ngưỡng 3 %.

### 11.2. Cách đo độ chính xác (điểm cần nói rõ khi báo cáo)

Dữ liệu gốc **không có nhãn sự cố**. Vì vậy có hai phép đo khác nhau:

1. **Dữ liệu thật nguyên bản** (không chèn gì): đo tỉ lệ mô hình báo bất thường. Đây là mức báo động thực tế khi chạy trên số đo thật.
2. **Chèn sự cố giả vào dữ liệu thật** của tập kiểm thử: 160 đoạn 15 phút (40 đoạn mỗi loại), rồi xem mô hình có bắt được không. Nền là số đo thật, **sự cố là do nhóm chèn thêm**, nên không được nói "AI đã phát hiện sự cố thật".

### 11.3. Kết quả

| Phép đo | Kết quả |
|---|---|
| Báo động trên dữ liệu thật 2009 đến 2010 | 2.09 % số mẫu; còn **0.97 %** sau quy tắc "3 mẫu liên tiếp" |
| ROC-AUC (sự cố chèn so với dữ liệu thật) | **0.9506** |
| Recall (tỉ lệ bắt được sự cố chèn) | 59.4 % |
| Precision | 6.5 % (thấp vì sự cố chỉ chiếm 0.25 % số mẫu kiểm thử; không so được với bảng 6.1) |

Recall theo loại sự cố chèn:

| Sự cố | Recall |
|---|---|
| Quá tải (dòng 2 đến 2.5 lần định mức) | 100 % |
| Hỏng tụ bù (PF thấp, phản kháng tăng) | 98.8 % |
| Sụt áp 20 đến 28 % | 22.2 % |
| Dòng giật kiểu mòn ổ trục | 16.7 % |

Bảng chọn ngưỡng (ngưỡng lấy từ tập huấn luyện):

| Báo động mong muốn | Recall sự cố chèn | Báo động trên dữ liệu thật |
|---|---|---|
| 1 % | 47.4 % | 0.40 % |
| 2 % | 54.5 % | 0.95 % |
| 3 % (đang dùng) | 57.0 % | 1.54 % |
| 5 % | 63.2 % | 2.87 % |
| 8 % | 76.3 % | 5.53 % |

### 11.4. So sánh với mô hình mô phỏng và nhận xét trung thực

| | Mô phỏng (mục 6) | Dữ liệu thật (mục 11) |
|---|---|---|
| ROC-AUC | 0.9983 | 0.9506 |
| Recall sự cố tinh vi (mòn ổ trục) | 100 % | 16.7 % |
| Kích thước file mô hình | 2.7 MB | 13.0 MB |
| RAM tiến trình (đo cùng điều kiện) | 157 MB | 179 MB |
| Độ trễ mỗi mẫu | 10.5 ms | 13.4 ms |

- **Vì sao kém hơn mô phỏng:** số đo thật nhiễu hơn nhiều. Tải gia đình tự bật tắt liên tục (ấm đun, máy giặt, điều hòa) nên dòng điện vốn đã giật mạnh; "dòng giật do mòn ổ trục" gần như lẫn vào nhiễu tự nhiên. Dữ liệu mô phỏng quá sạch nên cho điểm cao hơn thực tế. Đây chính là lý do cần thử bằng dữ liệu thật.
- **Sụt áp thấp (22 %)** không phải vấn đề ở hệ thống thật: sụt áp được bắt bởi **luật cứng IEC** (lớp 1), AI không chịu trách nhiệm loại này. Isolation Forest yếu với trường hợp chỉ lệch ở một đại lượng trong nhiều đại lượng.
- **Phân biệt phạm vi:** mô hình thật được huấn luyện cho tải **gia đình 1 pha, 1 mẫu/phút**; không dùng được trực tiếp cho máy CNC 3 pha 1 mẫu/giây của hệ thống (khác thang đo, thiếu lệch pha và sóng hài). Vì vậy mô hình thật dùng để **chứng minh phương pháp trên số đo thật**, còn hệ thống Edge đang chạy vẫn dùng mô hình mô phỏng cho máy CNC. Để dùng được ở nhà máy cần thu số đo thật của chính máy đó (ví dụ ESP32 + PZEM, hoặc đồng hồ Modbus) rồi huấn luyện lại bằng đúng quy trình này.
- Sự cố được chèn bằng công thức do nhóm tự đặt, nên recall chỉ có ý nghĩa tương đối.

Chạy lại:

```powershell
docker run --rm -v "${PWD}:/work" -w /work dacn-energy-edge-v4-ai_engine python scripts/train_ai_real.py
```

(Cần tải bộ dữ liệu về `dataset/real/household_power_consumption.txt`; thư mục này không đưa lên git vì nặng 127 MB.)

### 11.5. Xem trên Grafana

Dashboard riêng: http://localhost:3000/d/real-data-ai (khoảng thời gian cố định 02 đến 09/03/2009, UTC). Gồm: 4 ô số liệu (ROC-AUC, recall, báo động trên số đo thật, số mẫu huấn luyện), biểu đồ công suất và điện áp **thật** trong 7 ngày (chấm đỏ là AI báo động, chấm cam là sự cố do nhóm chèn thêm), biểu đồ điểm AI, recall theo loại sự cố, bảng chọn ngưỡng, bảng so sánh mô hình mô phỏng với mô hình dữ liệu thật. Nạp dữ liệu lên Grafana (sau khi đã huấn luyện ở mục 11.3):

```powershell
powershell -File scripts\nap_du_lieu_that.ps1
```
