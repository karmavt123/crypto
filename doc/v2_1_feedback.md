# v2.1 Feedback — những chỗ còn lại sau khi xử lý v2_feedback

> Ngày: 2026-12-07 · Phạm vi: v2.1 (nến 1 giờ) tại commit `2c185f3` (code ở `6419157`, báo cáo ở `f5ffe8a`, news logger ở `2c185f3`)
> Đi kèm: `v2_report.md`, `v2_feedback.md`, `SPEC.md` (mục 8.1.1, 8.1.2 và 16)
> Mục đích: ghi lại kết quả đọc và chạy lại v2.1, kèm các điểm còn lại. **Chưa sửa gì trong code hay SPEC.** Các mục đều là đề xuất để Khoa duyệt.

---

## 1. Đã kiểm tra và ổn

- **108 test qua** (chạy trên bản sao riêng của repo, không đụng repo thật).
- **Tái lập được kết quả Validation.** Chạy lại `donchian(720, 336, band 0)` và `sma_cross(24, 1200, band 1%)` nến giờ trên Validation: chỉ số danh mục giống hệt các run trong `runs/` (donchian +50.69%, Sharpe 0.657, 62 lệnh; sma_cross +34.44%, Sharpe 0.506, 100 lệnh).
- **Số trong `v2_report.md` khớp code và run.** Report khuyến nghị không chạy Holdout và không có chiến lược nào pass: kết luận này đúng với số liệu.
- **Các mục 3.1 đến 3.10 của `v2_feedback.md` đã được xử lý:** Holdout có cổng riêng (SPEC 8.1.2: h1 đến h4), ngày cuối Holdout đóng băng ở 2026-12-04, SPA/Holm so với buy and hold cùng độ biến động, `min_trades_select` 30, lưới rộng hơn và chọn lại, test look-ahead cho `band`, lệnh không khớp trên nến bị lấp, độ trễ 3 và 6 nến.
- **Holdout chưa chạy.** Không có `runs/holdout_lock.json`; git tree sạch.
- **News logger chạy ổn.** 7 trên 7 nguồn trả dữ liệu (kể cả Fed và BBC, trước đó SPEC ghi là chưa kiểm), 232 tin, 21 trên 22 lần chạy thành công.

---

## 2. Bảng tổng hợp

| # | Vấn đề | Mức | Sửa ở đâu | Ảnh hưởng kế hoạch? |
|---|---|---|---|---|
| 1 | Manifest của 3 run Validation v2.1 ghi `git_dirty = True` | Thấp | chạy lại trên commit sạch | Chỉ ảnh hưởng dấu vết kiểm toán |
| 2 | Khóa Holdout ghi sha256 cả file dữ liệu, nhưng không dùng để kiểm tra | Thấp | `cli.py` (`record_holdout_lock`) | Nên làm trước khi chạy Holdout |
| 3 | SPA/Holm ước lượng hệ số độ biến động một lần trên toàn mẫu | Thấp | ghi vào giới hạn, hoặc ước lượng theo cửa sổ | Không |
| 4 | Số coin "pass" (1/5, 2/5) nhảy theo ngưỡng cứng | Thấp | cách đọc kết quả | Không |
| 5 | Config tốt trên Train chỉ giữ được một phần trên Validation | Thông tin | không cần sửa | Cho thấy nên đổi hướng, không tối ưu thêm |
| 6 | News logger: khoảng trống do laptop ngủ, SPEC chưa ghi nguồn Fed/BBC đã kiểm | Thấp | `SPEC.md` mục 16 | Khi dùng tin làm feature |

---

## 3. Chi tiết và hướng sửa

### 3.1 Manifest "dirty" của các run Validation (Thấp)

Ba run Validation của v2.1 (donchian, sma_cross, rsi_mr) có `git_dirty = True` trong manifest, commit ghi là `6419157`. Nhiều khả năng do trong lúc chạy, các file doc và newslog đang được sửa song song. **Số liệu không bị ảnh hưởng**: mình chạy lại hai trong ba run trên bản sạch và ra kết quả giống từng chữ số.

Hướng sửa: nếu muốn đường dẫn kiểm toán sạch, chạy lại ba run `validate` trên commit `2c185f3` hoặc sau đó, khi tree sạch, rồi cập nhật tên run trong report. Không gấp, nhưng nên làm trước khi coi report là bản chính thức. Không cần chạy lại sweep Train.

### 3.2 Khóa Holdout ghi hash cả file nhưng không dùng (Thấp)

`record_holdout_lock` lưu `sha256` của **cả file** dữ liệu. `check_holdout_lock` chỉ kiểm tra khóa theo `chiến lược@khung`, **không so hash**. Hệ quả:

- Không có chuyện khóa báo lệch khi tải thêm nến (điều này mình đã nói nhầm trong chat; code không làm vậy).
- Vì ngày cuối Holdout đã đóng băng (2026-12-04), nến tải thêm sau đó không lọt vào Holdout. Phần này ổn.
- Nhưng hash cả file khiến sau này không kiểm lại được "đoạn dữ liệu Holdout lúc chạy có giống bây giờ không", vì file đã dài ra.

Hướng sửa: khi ghi khóa, hash thêm riêng đoạn từ ngày bắt đầu Holdout đến `holdout_end` (từng symbol), bên cạnh hash cả file. Vài dòng code, và phải làm **trước** khi chạy Holdout (sau đó không bổ sung được).

### 3.3 SPA ước lượng hệ số độ biến động trên toàn mẫu (Thấp)

Trong `validation.py`, `vol_matched_excess` có comment "shortcut: vol scaling is estimated once on the full sample". Nghĩa là benchmark buy and hold được nhân hệ số để khớp độ biến động chiến lược, và hệ số đó tính bằng toàn bộ mẫu, tức có dùng thông tin của cả tương lai so với từng thời điểm. Mình chưa đo mức ảnh hưởng của việc này; nhiều khả năng nhỏ, nhưng đáng ghi.

Hướng sửa: thêm một dòng vào mục giới hạn của report. Chỉ cần làm theo cửa sổ trượt nếu SPA trở thành tiêu chí quyết định.

### 3.4 Số coin "pass" rất nhạy với ngưỡng cứng (Thấp)

Report đếm số coin vượt ngưỡng (sma 2/5, donchian 2/5, rsi 1/5). Mỗi coin là một lần qua hoặc trượt ngưỡng cứng, nên chỉ cần một coin lệch nhẹ là đổi 1/5 thành 2/5. Với donchian, XRP đóng góp +46.5 điểm trong +50.7% tổng, tức kết quả gần như một coin.

Hướng đọc: "không có chiến lược nào pass" nghĩa là **không có bằng chứng**, không có nghĩa là "có edge nhưng mong manh". Hai điều đó khác nhau và report nên giữ cách nói thứ nhất.

### 3.5 Train và Validation: config tốt trên Train có giữ được không (thông tin)

Mình chạy thêm `sweep --split validation` cho donchian và sma_cross trên bản sao riêng, rồi so Sharpe danh mục của cùng một config giữa Train và Validation (hạng Spearman):

| Chiến lược | Số config | Spearman (Train, Validation) | Ghi chú |
|---|---|---|---|
| donchian | 51 | **+0.46** | Top 5 Train có Sharpe khoảng 1.5, xuống khoảng 0.5 đến 0.8 ở Validation |
| sma_cross | 57 | **−0.37** | Top 5 Train (khoảng 1.55) xuống 0.34 đến 0.51; hạng đảo nhẹ |

Cách đọc:

- donchian còn giữ được một phần thứ hạng, hướng đúng nhưng yếu đi nhiều. Đây là chiến lược duy nhất có dấu hiệu tín hiệu.
- sma_cross: tối ưu trên Train hầu như không mang lại gì trên Validation.
- Sharpe Validation của các config trải từ −0.63 đến 1.0 (donchian) và 0.03 đến 0.71 (sma_cross), trung vị khoảng 0.55 đến 0.59. Phần lớn lưới vẫn dương: nhiều dấu hiệu của hiệu ứng xu hướng chung của giai đoạn đó hơn là một tham số đặc biệt.
- **Đây là chẩn đoán, không phải căn cứ chọn config.** Validation đã bị nhìn nhiều lần. Kết quả sweep này nằm trong bản sao đã xóa, không có trong `runs/`. Muốn đưa vào report thì chạy lại trong repo và ghi rõ là chẩn đoán.

### 3.6 News logger (Thấp)

- Có một lần chạy hourly thất bại do mất mạng và vài khoảng trống khi laptop ngủ. Bình thường, nhưng khi dùng tin làm feature phải coi khoảng trống là "thiếu dữ liệu" chứ không phải "không có tin".
- `SPEC.md` mục 16 vẫn ghi nguồn Fed và BBC là chưa kiểm; giờ đã xác nhận cả 7 nguồn chạy. Sửa một dòng.
- Nhắc lại luật: chỉ tin `fetched_at_utc`; không được dùng tin ghi trước khi logger bắt đầu chạy để backtest.

---

## 4. Thứ tự đề xuất

**Trước khi chạy Holdout** (nếu vẫn muốn chạy cho một chiến lược nào đó sau này):
1. **3.2** hash đoạn Holdout vào khóa.
2. **3.1** chạy lại ba run Validation trên commit sạch.

**Gộp vào lần sửa tài liệu sau:** 3.3 và 3.4 (thêm câu giới hạn và cách đọc), 3.6 (sửa dòng trong SPEC).

**Không cần làm gì:** 3.5, chỉ để tham khảo.

Điều mình vẫn không khuyên: chạy Holdout cho v2.1 bây giờ. Report đã nói đúng, chưa có chiến lược nào đạt ngưỡng để đáng đốt lượt.
