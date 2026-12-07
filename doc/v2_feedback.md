# v2 Feedback — những chỗ cần để ý và hướng sửa

> Ngày: 2026-12-05 · Phạm vi: v2 (nến 1 giờ) tại commit `f1f42d9` (code ở `1f25a89`, báo cáo `v2_report.md`)
> Đi kèm: `v2_report.md`, `SPEC.md` (mục 8.1.1 và 16), `v1_feedback.md`
> Mục đích: ghi lại những gì mình thấy khi đọc code và kết quả v2, kèm hướng sửa. **Chưa sửa gì trong code hay SPEC.** Các mục đều là đề xuất để Khoa duyệt. Mục 1 và 2 cần quyết **trước khi chạy Holdout mềm**, vì Holdout chỉ chạy được một lần.

---

## 1. Đã kiểm tra và ổn

- **81 test qua** (mình chạy trên bản sao, Python 3.12, pandas 3.0.1, numpy 2.4.2).
- **v1 không bị đổi ngầm.** Chạy lại `sma_cross(10,50)` nến ngày trên Validation: toàn bộ chỉ số danh mục giống hệt lần chạy v1.1, chỉ có thêm 2 trường mới (`trades_per_year`, `turnover_per_year`).
- **Tái lập được kết quả nến giờ.** Chạy lại `donchian` (480h, 168h, band 0.3%) trên Validation: lợi nhuận 46.817%, Sharpe 0.6618, sụt tối đa −31.94%, 92 lệnh, **khớp từng chữ số** với `runs/*_donchian_validation_1h`.
- **Không có look-ahead trong `band`.** Test cũ chưa phủ `band > 0` (xem mục 8), nên mình tự chạy bộ kiểm tra cắt cụt với 4 cấu hình có `band`: cả 4 qua.
- **Ranh giới tập chia đúng** (`< ngày + 1`, không mất 23 giờ ở mỗi ranh giới).
- **Nến cuối cùng đã đóng.** Dữ liệu tải lúc 11:12 đến 11:26 UTC, nến cuối là 10:00 (đóng lúc 11:00).
- **Khóa Holdout tách khỏi khóa Test của v1** (`holdout_lock.json`, khóa theo `chiến lược@khung`), và Holdout bị chặn khi code chưa commit.
- **Không có `holdout_lock.json`**: Holdout đúng là chưa chạy.
- Sharpe trong bảng (theo giờ) và Sharpe dùng cho DSR (gộp theo ngày) cùng thang: $0.0343 \times \sqrt{365} \approx 0.66$.
- Số trong `v2_report.md` khớp `validation.json` (đã đối chiếu các số chính: 46.8%, 0.66, 92 lệnh, DSR 0.095, PBO 36.8%, SPA p = 1.00).

---

## 2. Bảng tổng hợp

| # | Vấn đề | Mức | Sửa ở đâu | Ảnh hưởng kế hoạch? |
|---|---|---|---|---|
| 1 | Holdout (khoảng 5 tháng) sẽ cho khoảng 16 lệnh, nhưng điều kiện 4 đòi 30, nên gần như chắc chắn ra "không đủ mẫu" và đốt lượt chạy duy nhất | **Cao** | `SPEC.md` mục 8.1.1 và 10 | Có, chặn việc chạy Holdout |
| 2 | Holdout lấy "đến hết dữ liệu", không đóng băng ngày cuối, khóa không ghi dữ liệu | **Cao** | `config`, `cli.py` (khóa) | Có, nên làm cùng mục 1 |
| 3 | Kết quả v2 trên Validation gần như là bản lặp lại kết quả v1 (cùng họ luật, cùng giai đoạn), nhưng báo cáo gọi là "kết quả tốt nhất từ đầu dự án" | Trung bình | `v2_report.md` | Đổi cách đọc, không đổi số |
| 4 | Tham số tốt nhất nằm sát mép lưới ở mọi chiến lược | Trung bình | `configs/v2_1h.yaml` | Có thể đổi cấu hình được chọn |
| 5 | `band` gần như không tạo khác biệt ở các cấu hình được chọn, nhưng báo cáo viết như thể có ích | Trung bình | `v2_report.md`, config | Đổi cách đọc, có thể bỏ `band` |
| 6 | SPA và Holm cho p = 1.00 ở mọi chiến lược, không mang thông tin | Thấp | `SPEC.md`, `validation.py` | Không đổi verdict |
| 7 | Độ nhạy thời điểm cho thấy nhiễu cỡ ±10 đến 13 điểm phần trăm, nhưng báo cáo ghi "không xấu đi" | Thấp | `v2_report.md` | Đổi cách đọc |
| 8 | Test look-ahead chưa phủ `band > 0` | Thấp | `tests/test_lookahead.py` | Không |
| 9 | Nến bị lấp (maintenance) vẫn có thể được khớp lệnh | Thấp | `engine.py`, báo cáo | Gần như không |
| 10 | `rsi_mr` được chọn ở đúng ngưỡng tối thiểu 20 lệnh | Thấp | `configs/v2_1h.yaml` | Không (không phải ứng viên) |
| 11 | Lệnh `validate` trên nến giờ chạy lâu, sẽ nặng hơn ở v4 | Thấp | `validation.py` | Không |

---

## 3. Chi tiết và hướng sửa

### 3.1 Holdout sẽ gần như chắc chắn ra "không đủ mẫu" (Cao)

**Thấy gì.** `donchian` (480/168/0.3%) có 92 lệnh trong 911 ngày Validation, tức khoảng 0.101 lệnh mỗi ngày cho cả danh mục. Holdout chạy từ 2026-07-01 đến 2026-12-05, khoảng 158 ngày, nên kỳ vọng khoảng $0.101 \times 158 \approx 16$ lệnh. Điều kiện 4 ở mục 10 đòi tổng ít nhất 30 lệnh. Khi dưới 30, báo cáo ghi "không đủ mẫu để kết luận" (giống `rsi_mr` ở Test của v1).

**Vì sao đáng để ý.** Lượt chạy Holdout là **một lần duy nhất**. Nếu chạy ngay thì rất có thể mất lượt mà chỉ nhận được "không đủ mẫu". `v2_report.md` mục 3 nói Holdout "chỉ dùng để loại bớt", nhưng mục 10 hiện không có chế độ "loại bớt", chỉ có "qua / không qua / không đủ mẫu".

Câu trong SPEC 8.1.1, quy tắc 3, do mình viết ("đủ lệnh theo mục 8.3") cũng có vấn đề tương tự: Forward test 3 tháng sẽ chỉ có khoảng 8 lệnh với luật chậm như vậy. **Đây là lỗi của mình khi soạn quy tắc đó**, không phải lỗi của code v2.

**Hướng sửa (phải xong trước khi chạy Holdout).** Ghi vào SPEC tiêu chí riêng cho Holdout và Forward, **trước khi thấy kết quả**:
- Bỏ điều kiện 4 (30 lệnh) ở hai tập này, thay bằng việc **báo số lệnh** kèm cảnh báo mẫu nhỏ.
- Dùng điều kiện về hướng và rủi ro, ví dụ: lợi nhuận danh mục dương, sụt tối đa không tệ hơn buy & hold, không sụp đổ khi chi phí gấp đôi, và các lệnh không dồn vào một đồng. Đây chỉ là đề xuất, Khoa chốt.
- Ghi rõ: qua Holdout nghĩa là "chưa bị loại", không phải bằng chứng.

Lựa chọn khác: đợi thêm vài tháng dữ liệu cho Holdout dài hơn. Đổi lại là phải chờ, và vẫn nên có tiêu chí riêng.

### 3.2 Holdout không đóng băng ngày cuối, khóa không ghi dữ liệu (Cao)

**Thấy gì.** `split()` trong `cli.py` lấy Holdout là `df.index >= validation_end + 1d`, tức mọi thứ từ 2026-07-01 đến **dữ liệu mới nhất**. Khóa trong `record_holdout_lock` chỉ ghi `timestamp`, `params`, `git_commit`, `config_sha256`. Không ghi ngày cuối dữ liệu, hash dữ liệu hay số nến.

**Vì sao đáng để ý.** Nếu tải lại dữ liệu trước khi chạy (hoặc chạy ở hai máy với dữ liệu khác nhau), Holdout dài ngắn khác nhau mà khóa không cho biết. Sau này không chứng minh được lượt chạy duy nhất đã dùng đoạn dữ liệu nào.

**Hướng sửa.** Thêm `split.holdout_end` vào config và cắt theo đó. Ghi vào khóa và manifest: ngày đầu và cuối thực tế của Holdout, số nến, hash từng file dữ liệu. Từ chối chạy nếu dữ liệu cuối nhỏ hơn `holdout_end`.

### 3.3 Kết quả v2 trên Validation chủ yếu là bản lặp lại của v1 (Trung bình)

**Thấy gì.** Cấu hình được chọn trên Train đổi sang đơn vị giờ cho gần như cùng khoảng ngày với v1:
- `sma_cross` 24h / 1200h = 1 ngày / 50 ngày (v1 dùng 10 / 50 ngày).
- `donchian` 480h / 168h = 20 ngày / 7 ngày (v1 dùng 30 / 20 ngày).

Tập Validation của v2 (2024-01 đến 2026-06) trùng giai đoạn với Test của v1, mà kết quả Test của v1 đã được đọc. `donchian` v1 trên Test: +41.7%, Sharpe 0.52. `donchian` v2 trên Validation: +46.8%, Sharpe 0.66.

**Vì sao đáng để ý.** Với luật chậm như vậy, nến giờ gần như không thêm thông tin so với nến ngày. Việc "v2 xác nhận lại v1" không phải hai bằng chứng độc lập, mà là một bằng chứng đọc hai lần. `v2_report.md` mục 2.3 có ghi lưu ý về Validation, nhưng câu đầu "kết quả tốt nhất từ đầu dự án" dễ đọc thành bằng chứng mới.

**Hướng sửa.** Đổi lời trong báo cáo: nói rõ cấu hình v2 tương ứng cấu hình v1 và Validation chỉ là chẩn đoán. Bằng chứng mới thật sự chỉ nằm ở Holdout mềm (khoảng 5 tháng, đã bị nhìn một phần ở mức nến ngày) và Forward test.

### 3.4 Tham số tốt nhất nằm sát mép lưới (Trung bình)

**Thấy gì.** Từ `runs/trials_1h.jsonl` (Train):
- `sma_cross`: 5 trong 6 cấu hình đầu có `slow = 1200`, đúng giá trị lớn nhất của lưới (`[168, 480, 1200]`).
- `donchian`: 5 trong 6 cấu hình đầu có `n_entry = 480` và cấu hình tốt nhất có `n_exit = 168`, cả hai đều là giá trị lớn nhất của lưới.
- `rsi_mr`: `period = 72`, `buy_th = 30`, `sell_th = 70` đều là giá trị lớn nhất.

**Vì sao đáng để ý.** Khi mọi cấu hình tốt nhất ở mép, lưới chưa bao quát vùng tối ưu, và khẳng định "chu kỳ khoảng 1 đến 7 tuần là tốt nhất" chưa được lưới hỗ trợ (thật ra chỉ nói "chu kỳ dài hơn thì tốt hơn trong phạm vi đã thử"). Phép thử ±20% có chạm vài giá trị ngoài lưới (ví dụ `n_entry` 576), nhưng việc chọn không nhìn ra ngoài lưới.

**Hướng sửa.** Mở rộng lưới **chỉ trên Train**, ví dụ `slow` thêm 1800 và 2400, `n_entry` thêm 720 và 960, `n_exit` thêm 336, rồi quét lại và chọn lại. Đổi lại: số cấu hình đã thử tăng nên DSR bị phạt nhiều hơn, và Validation vốn đã bị nhìn nên chỉ còn là chẩn đoán. Làm việc này **trước** khi chạy Holdout là lúc phù hợp nhất, vì Holdout chưa bị đốt.

### 3.5 `band` gần như không tạo khác biệt ở cấu hình được chọn (Trung bình)

**Thấy gì.** Sharpe trên Train của `donchian` (480/168): band 0 là 1.42, band 0.3% là 1.45, band 1% là 1.42. Năm cấu hình `sma_cross` đầu bảng nằm ở band 0, 0.3% và 1% với Sharpe 1.57 đến 1.61. Chênh lệch cỡ 0.03, chắc chắn nằm trong nhiễu.

`v2_report.md` mục 2.1 viết "cả hai chiến lược theo xu hướng đều chọn cấu hình có band", đọc như thể `band` có ích. Thật ra các cấu hình chọn là luật rất chậm (vài chục đến vài trăm lệnh mỗi năm), nơi `band` ít có việc để làm. Các cấu hình nhanh, nơi `band` đáng kể theo SPEC mục 16, lại có Sharpe thấp hơn rõ (ví dụ `donchian` 168/48 chỉ 1.20).

**Hướng sửa.**
- Đổi lời báo cáo: `band` không cho thấy lợi ích ở các cấu hình được chọn.
- Thêm một bảng đối chứng: cùng `(n_entry, n_exit)` với `band` = 0, 0.3%, 1% trên Train và Validation, kèm số lệnh.
- Nếu không có lợi ích rõ, cân nhắc khóa tham số với `band = 0` để bớt một tham số tùy ý (0.3% chỉ nhỉnh hơn nhờ nhiễu), và thu nhỏ lưới để giảm số cấu hình đã thử.

### 3.6 SPA và Holm không mang thông tin (Thấp)

**Thấy gì.** Với `donchian` trên Validation: thống kê SPA bằng 0.0, p = 1.00 trên 75 cấu hình, và p thô của Holm nằm trong khoảng 0.50 đến 0.94. Báo cáo giải thích đúng nguyên nhân: SPA so lợi suất trung bình theo ngày, buy & hold dao động mạnh hơn nên trung bình cao hơn, trong khi lợi thế của luật nằm ở giảm rủi ro.

**Vì sao đáng để ý.** Phép kiểm định này không thể bác bỏ trong tình huống mà dự án đang gặp, nên nó không cung cấp hiệu chỉnh nhiều phép thử thật như SPEC 16 mong muốn. Báo cáo mục 3 ý 4 đề xuất đổi sang lợi suất chuẩn hóa theo biến động. Điều này hợp lý, nhưng nếu đổi **sau khi đã thấy** p = 1.00 thì đó là một lựa chọn nhìn thấy kết quả.

**Hướng sửa.** Chọn thống kê phù hợp ngay bây giờ và ghi vào SPEC trước khi có dữ liệu mới, ví dụ SPA trên chênh lệch Sharpe, hoặc so với một buy & hold đã khớp biến động. Trong lúc chờ, gắn nhãn "chỉ đo lợi suất trung bình" cạnh kết quả SPA trong báo cáo. Tầng thống kê hiện dựa trên bootstrap và DSR, không dựa trên SPA, nên không ảnh hưởng verdict.

### 3.7 Độ nhạy thời điểm cho thấy mức nhiễu (Thấp)

**Thấy gì.** `donchian` với vào lệnh trễ 1 nến: +57.1%. Trễ 2 nến: +60.1%. Gốc là +46.8%, cùng 92 lệnh. Hai bản trễ tốt hơn gốc 10.3 và 13.3 điểm phần trăm. Phần hơn buy & hold (+24.1%) chỉ là 22.7 điểm.

**Vì sao đáng để ý.** Báo cáo viết "không xấu đi" và dùng làm bằng chứng bền. Điều đúng hơn là: chỉ dời thời điểm khớp một hai giờ cũng làm lợi nhuận danh mục dao động cỡ 10 đến 13 điểm, tức khoảng một nửa phần hơn buy & hold. Mọi chênh lệch cỡ đó giữa các cấu hình hay giữa các tập đều là nhiễu. Đây cũng là lý do Holdout với khoảng 16 lệnh sẽ rất nhiễu.

**Hướng sửa.** Ghi con số này như "ngưỡng nhiễu" trong báo cáo. Không chọn biến thể trễ chỉ vì nó cao hơn. Có thể thêm trễ 3 và 6 nến để thấy phân bố rộng hơn.

### 3.8 Test look-ahead chưa phủ `band > 0` (Thấp)

**Thấy gì.** `tests/test_lookahead.py` chỉ tham số hóa `sma_cross`, `donchian` và `rsi_mr` không có `band`. Hai chiến lược có `band` dùng vòng lặp trạng thái (hysteresis), là kiểu code dễ chứa look-ahead nhất, và SPEC mục 13 coi bộ kiểm tra này là bắt buộc.

**Mình đã kiểm tay:** `sma_cross` với `band` 1% và 0.3%, `donchian` với `band` 1% và 0.3% đều qua `assert_no_lookahead` trên dữ liệu mô phỏng 600 nến, và các tín hiệu không hằng (có cả 0 và 1, khoảng 18 đến 19 lần đổi trạng thái). Đọc code thì cũng chỉ dùng giá trị tại $t$ và trạng thái trước đó.

**Hướng sửa.** Thêm 4 dòng vào danh sách tham số trong `test_strategies_no_lookahead_and_non_constant`.

### 3.9 Nến bị lấp vẫn có thể được khớp lệnh (Thấp)

**Thấy gì.** Mỗi đồng có 20 đến 128 nến bị lấp bằng nến phẳng (giá bằng giá đóng trước). Mình không thấy `engine.py` dùng cột `filled`, nên một tín hiệu có thể khớp ở giá của nến phẳng, tức khớp lệnh trong lúc sàn đang bảo trì.

**Vì sao ít quan trọng.** Chỉ khoảng 0.2% số nến, đợt dài nhất 34 giờ, và với luật chậm số lệnh bị ảnh hưởng rất ít.

**Hướng sửa.** Hoãn khớp lệnh đến nến thật đầu tiên sau khoảng thiếu, hoặc ít nhất đếm và báo số lệnh có khớp trên nến bị lấp. Hữu ích hơn khi đến v4 (15 phút) hoặc khi chạy thật.

### 3.10 `rsi_mr` được chọn ở đúng ngưỡng 20 lệnh (Thấp)

**Thấy gì.** Trên Train, cấu hình tốt nhất của `rsi_mr` (72h, 30, 70) chỉ có 20 lệnh, đúng ngưỡng `min_trades_inference`, và các cấu hình tiếp theo có Sharpe 0.42 trở xuống. Trên Validation chỉ còn 7 lệnh.

**Vì sao đáng để ý.** Ngưỡng lọc 20 lệnh cho cả danh mục trong 6 năm Train là rất thấp, nên bộ lọc để lọt đúng loại cấu hình "may mắn nhờ vài lệnh" mà nó định chặn. `rsi_mr` không phải ứng viên nên không ảnh hưởng gì lúc này.

**Hướng sửa.** Nâng ngưỡng chọn "tốt nhất" trên Train lên 30 (cùng ngưỡng với điều kiện 4), hoặc yêu cầu tối thiểu theo lệnh mỗi năm.

### 3.11 Thời gian chạy `validate` (Thấp)

Một lần `validate` nến giờ mất khoảng 4 đến 5 phút (dấu thời gian các run cách nhau chừng đó; bản chạy lại của mình vượt 3 phút trên VM). Nến 15 phút của v4 nhiều gấp 4 lần, nên có thể lên 20 phút trở lên. Nghi vấn chính là khối `random_runs` = 1000 và PBO trên chuỗi dài. Chưa cần làm gì ở v2; nên đo bằng profiler trước khi sang v4.

---

## 4. Thứ tự đề xuất

**Trước khi chạy Holdout mềm** (vì chỉ chạy một lần):
1. **3.1** viết tiêu chí riêng cho Holdout và Forward vào SPEC.
2. **3.2** đóng băng ngày cuối và ghi dữ liệu vào khóa.
3. **3.4 và 3.5** mở rộng lưới trên Train và đối chứng `band`, rồi **chọn lại** cấu hình nếu kết quả đổi. Phần này làm Validation thêm một lần "bị nhìn" nên chỉ còn là chẩn đoán; Holdout chưa bị đốt nên vẫn nguyên giá trị.
4. **3.8** thêm test look-ahead cho `band`. Cả hai việc 3.2 và 3.8 mất vài phút.

**Làm gộp, không gấp:** 3.3 (đổi lời báo cáo), 3.6, 3.7, 3.9, 3.10.

**Để v4:** 3.11.

Điều mình không khuyên: chạy Holdout ngay bây giờ. Rủi ro là mất lượt duy nhất cho một kết quả "không đủ mẫu".

Khi Khoa chọn mục nào, mình sẽ nêu cách làm trước rồi mới viết, và chạy lại test sau mỗi thay đổi.
