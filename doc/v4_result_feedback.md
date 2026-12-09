# Feedback kết quả v4 (SPEC mục 21, `doc/v4_report.md`, commit `1305369`)

> Ngày: 2026-12-09 · Người xem: Claude · Đã đọc: `doc/v4_report.md`, diff SPEC mục 21, `v4.py` (các hàm lõi: ensemble, $\hat\sigma$ 15 phút, $\sigma^\ast_t$, `exec_open`, trượt giá ngầm, `holdout_run`), `risk.py` (phần đổi), `cli.py` (lệnh mới). Chưa đọc từng dòng của toàn bộ 2295 dòng `v4.py` và 1255 dòng test.

## 1. Kết luận

**Kết quả của v4 đúng và có thể tin dùng: không cấu hình nào qua 21.6, v4 kết thúc ở "chưa có bằng chứng".** Mình tự tính lại các số chính bằng code riêng và khớp báo cáo. Có **1 chỗ cần sửa trong code** (rào `v4-holdout`), **1 chỗ báo cáo nói sai về độ tin cậy** (mục 6.2) và **1 chỗ nên bổ sung để đọc kết quả cho đúng** (khác biệt Sharpe nằm trong nhiễu). Không cái nào làm đổi kết luận.

## 2. Đã kiểm, ổn

| Việc | Cách kiểm | Kết quả |
|---|---|---|
| Toàn bộ test | Chạy lại trong môi trường mới (Python 3.12): 26 test ML, 135 test còn lại, 11 test v4 | **172 qua**, khớp báo cáo |
| Không đụng file đóng băng 18.9 | `git diff 14db872..HEAD` | Chỉ thêm `v4.py`, `tests/test_v4.py`, `scripts/check_15m.py`, `configs/v4.yaml`, lệnh mới trong `cli.py`, và 13 dòng trong `risk.py` (thêm tham số `exec_open=None`, mặc định giữ nguyên hành vi) |
| Tính lại E0, E1 | Code riêng của mình: dùng `donchian.signals` và `engine_frac.run_weights` có sẵn, nhưng tự viết phần ghép ensemble, $\hat\sigma$ 15 phút, $\sigma^\ast_t$, giá khớp, phí và các chỉ số | Khớp tới hai chữ số thập phân ở cả bốn ô: Validation `E0` 33.53% / 0.50 / −29.00%, `E1` 33.53% / 0.54 / −25.83%; Train `E0` 2588.94% / 1.44 / −46.94%, `E1` 2292.45% / 1.60 / −47.14% |
| `L15` | Cùng code riêng, giá khớp = giá mở nến 15 phút thứ hai | Khớp: Validation `E0` 33.69% (MDD −29.30%), `E1` 32.82% (MDD −26.18%) |
| Lớp phủ E1 bật bao nhiêu (báo cáo 5.5) | Tính lại $\hat\sigma$ và $\sigma^\ast_t$ bằng pandas | BTC Validation: bật 63% số giờ, hệ số trung bình khi có vị thế 0.928; XRP Validation 40% và 0.900; BTC Train 30% và 0.934. Khớp (lệch tối đa 2 điểm phần trăm ở cột "bật khi đang có vị thế", do cách định nghĩa) |
| 51 nến 2017 lệch (SPEC 21.2) | So giá mở nến 15 phút đầu giờ với nến 1 giờ, loại giờ có nến lấp | BTC 7, ETH 20, BNB 24, SOL 0, XRP 0, **tất cả năm 2017**; giá đóng lệch **0** giờ ở cả 5 đồng. Khớp báo cáo |
| Holdout chưa chạy | `runs/` | Không có `holdout_lock.json`; chỉ có `test_lock.json` của v1 |
| Tiếp thu feedback trước (`doc/v4_feedback.md`) | Đọc diff SPEC và code | Đủ 8 mục: V5a, rào holdout/test, phán quyết E1 so với E0, khởi động, `ignore_na=True`, nến lấp, tách lệnh do mục tiêu/trôi tỉ trọng, sửa câu chữ 21.1 |

**Chưa kiểm được:** `scripts/forward_check.py` (cần gọi Binance, môi trường của mình không có mạng ra ngoài) và cờ `git_dirty` của lần chạy chính thức (báo cáo ghi sạch; mình không mở `v4.json` đến tầng đó). Các bảng `L30`, bảng theo năm, bootstrap MDD, DSR cũng chưa tính lại độc lập.

## 3. Các việc cần xử lý

| # | Việc | Mức | Sửa ở |
|---|---|---|---|
| 3.1 | `v4-holdout` không kiểm cấu hình đã qua 21.6 | Vừa | `v4.py` (`holdout_run`) |
| 3.2 | Báo cáo mục 6.2: sai số chuẩn và lời giải thích của +15 bps | Vừa | `doc/v4_report.md` |
| 3.3 | Khác biệt Sharpe ở q2 nằm trong nhiễu, báo cáo chưa nói | Vừa | `doc/v4_report.md` (thêm một đoạn) |
| 3.4 | SPEC 21.4 còn câu dự đoán "một nửa thời gian" đã bị đo bác | Nhỏ | `doc/SPEC.md` |

### 3.1 `v4-holdout` không kiểm điều kiện đủ

`holdout_run` kiểm: cấu hình là `E0`/`E1`, cây git sạch, có `holdout_end`, khóa một lần (`v4_E0@1h+15m`), dữ liệu 1h và 15 phút phủ tới hết Holdout. Nó **không** kiểm cấu hình đã qua 21.6. Hiện tại lệnh

```
python -m crypto_bt v4-holdout --config configs/v4.yaml --config-id E0 --i-know-holdout-runs-once
```

sẽ chạy bình thường cho `E0` dù `E0` đã trượt q2, và khóa một lần sau đó chặn luôn lần chạy hợp lệ (nếu sau này có phiên bản được đăng ký lại). Cờ `--i-know-holdout-runs-once` chỉ chặn lỡ tay, không chặn chạy sai đối tượng.

Đề xuất: trong `holdout_run`, tự tính lại phán quyết trên Train và Validation (`evaluate` rồi `verdict`, mất khoảng một phút) và **từ chối nếu `eligible` sai**, kèm thông báo nêu điều kiện trượt. Không tin vào một file kết quả có sẵn. Test: với dữ liệu mẫu làm cấu hình không đủ điều kiện, lệnh bị từ chối **và không ghi `holdout_lock.json`**.

Không gấp (v4 không dùng Holdout nữa), nhưng nên sửa trước khi ai đó chạy nó.

### 3.2 Báo cáo mục 6.2: +15 bps của `donchian_v21` trên Train

Số liệu của báo cáo đúng. Mình tính lại độc lập: 234 lệnh, trung bình **+15.2 bps** (mua +17.6 với 119 lệnh, bán +12.8 với 115 lệnh), khớp. Nhưng hai chỗ diễn giải cần sửa:

- **Sai số chuẩn.** Báo cáo ghi sai số chuẩn khoảng 6 bps, nên "cách 0 khoảng 2 sai số chuẩn". Mình tính được sai số chuẩn **9.3 bps** (độ phân tán thật khoảng 140 bps, không phải 80), tức **1.6 sai số chuẩn**. Bootstrap theo tháng (để tính cả chuyện lệnh của 5 đồng đi cùng nhau) cho khoảng tin cậy 95% **[−4.2, +36.5] bps**, chứa 0. Trên Validation: −4.2 bps, khoảng [−15.5, +8.9] (khớp báo cáo).
- **Lời giải thích.** Báo cáo nói "lệnh của Donchian vào đúng lúc giá phá đỉnh/đáy nên giá thường đi tiếp vài phút đầu giờ". Dữ liệu không ủng hộ: trong 51 cấu hình Donchian của lưới v2.1 (đủ ít nhất 30 lệnh), trung vị trượt giá có hướng ở `L15` trên Train là **−1.4 bps**, chỉ **37%** cấu hình dương; `donchian_v21` đứng thứ 6/51 về mức bất lợi. Trên Validation, trung vị −5.4 bps, 18% dương, `donchian_v21` hạng 19/51. Nếu "phá đỉnh thì giá đi tiếp" là cơ chế chung, cả họ phải lệch về phía bất lợi. Cách giải thích thuận lý hơn: `donchian_v21` được **chọn vì tốt nhất trên Train** với giá khớp `L0`, nên trên Train nó có thể may mắn ở `L0`, còn `L15` chỉ là lấy lại phần may đó (chưa kiểm, chỉ là giả thuyết), hoặc đơn giản là nhiễu.

Kết luận thực tế của báo cáo vẫn đúng: không có gì bác bỏ giả định trượt giá 5 bps mỗi chiều, và nên theo dõi bằng giá khớp thật ở v5. Chỉ cần sửa số sai số chuẩn, nói rõ khoảng tin cậy chứa 0, và bỏ hoặc hạ cấp lời giải thích.

### 3.3 Khác biệt Sharpe ở q2 nằm trong nhiễu

q2 là tiêu chí đã đăng ký trước nên v4 dừng đúng. Nhưng cách đọc "ensemble kém `donchian_v21`" dễ bị hiểu quá. Mình ước lượng khác biệt Sharpe ngày bằng bootstrap khối có ghép cặp (khối trung bình 20 ngày, 2000 lần, seed 42):

| Tập | So sánh | Khác biệt | Khoảng tin cậy 95% | $P(\text{khác biệt} > 0)$ |
|---|---|---:|---|---:|
| Validation (911 ngày) | `E0` − `donchian_v21` | −0.16 | [−0.75, +0.53] | 0.32 |
| Validation | `E1` − `donchian_v21` | −0.12 | [−0.72, +0.58] | 0.37 |
| Validation | `E1` − `E0` | +0.04 | [−0.13, +0.19] | 0.69 |
| Train (2327 ngày) | `E0` − `donchian_v21` | −0.12 | [−0.49, +0.21] | 0.25 |
| Train | `E1` − `E0` | +0.16 | [−0.01, +0.31] | 0.97 |

Cách nói chính xác: **không có bằng chứng `E0` kém hơn `donchian_v21`, và cũng không có bằng chứng ngược lại.** Khoảng tin cậy rộng hơn ±0.5, nên một ngưỡng "Sharpe ≥" gần như là tung đồng xu ở cỡ mẫu này (nhất quán với SPA p = 0.76 ở v2.1). Đề xuất thêm một đoạn ngắn với bảng này vào mục 4 của báo cáo. Không đổi kết luận 21.6, và theo 17.2 **không** nhìn Train `E1` − `E0` = +0.16 (P = 0.97) để đổi tiêu chí.

### 3.4 SPEC 21.4 còn câu dự đoán bị đo bác

21.4 vẫn viết "lớp phủ bật khoảng một nửa thời gian ở mọi giai đoạn". Số đo thật là 26–32% trên Train và 37–70% trên Validation (báo cáo 5.5 đã nói). Sửa một dòng thành "bật theo thị trường (đo được 26–70% số giờ tùy đồng và giai đoạn, báo cáo v4 mục 5.5)" để tài liệu không giữ một dự đoán đã sai.

## 4. Ý nghĩa cho dự án

- **v4 xong, không thêm gì vào Forward.** Registry hiện tại giữ nguyên, đồng hồ Forward không đổi. Theo luật đã đăng ký, `E0`/`E1` không được vào Forward.
- **Giá trị còn lại của v4** (đúng như báo cáo ghi): dữ liệu 15 phút kèm `scripts/check_15m.py`, đường chạy `engine_frac` với giá khớp tùy ý, và số đo khớp lệnh trễ 15–30 phút (theo bảng 6.1 của báo cáo, Sharpe lệch tối đa 0.03 trên Train; trên Validation tối đa 0.01 ở `L15` và 0.06 ở `L30`, và ở `L30` lệch về phía **tốt hơn** `L0`; không thấy chi phí khớp lệnh có hệ thống).
- **Điều mới học về E1:** lớp định cỡ theo $\sigma^\ast_t$ trượt có bật thật (khác mục 19) nhưng chỉ cắt 6–10% tỉ trọng, nên không giảm nổi MDD toàn kỳ; nó cải thiện các số đuôi (30 ngày tệ nhất, CVaR) và nhích Sharpe. Đó là kết quả trung thực về một lớp rủi ro yếu, không phải lỗi.
- Hiện **không chiến lược nào có bằng chứng**, và cũng không còn ý tưởng tín hiệu nào đang chờ đăng ký. Con đường bằng chứng vẫn là Forward (khoảng 2/92 ngày). Các việc không phụ thuộc kết quả chiến lược có thể làm song song: R5 (ngưỡng cầu dao và mô phỏng cầu dao) và thiết kế hạ tầng bot kiểm thử (Testnet) cho v5.

## 5. Prompt cho AI (sửa nhỏ)

```
v4 đã xong (doc/v4_report.md). Review (doc/v4_result_feedback.md) kết luận số liệu đúng và không đổi kết luận, nhưng có 4 việc nhỏ. Làm đúng các việc dưới đây, không đổi gì khác (không chạy lại Holdout, không đổi configs/v4.yaml, không đổi tiêu chí 21.6, không đụng file đóng băng ở SPEC 18.9).

1. src/crypto_bt/v4.py, hàm holdout_run (và test trong tests/test_v4.py): trước khi chạy, tự tính lại phán quyết trên Train và Validation bằng evaluate rồi verdict, và từ chối (RuntimeError hoặc ValueError, thông báo nêu điều kiện trượt) nếu config_id không eligible theo 21.6 (với E1 gồm cả phán quyết E1 so với E0). Việc kiểm phải xảy ra TRƯỚC khi ghi holdout_lock.json. Test bắt buộc: với dữ liệu mẫu làm cấu hình không đủ điều kiện thì bị từ chối và không có holdout_lock.json; với dữ liệu mẫu làm cấu hình đủ điều kiện thì chạy được như cũ. Toàn bộ test cũ vẫn qua.

2. doc/v4_report.md mục 6.2: sửa sai số chuẩn của +15 bps (donchian_v21, Train, L15, 234 lệnh) thành 9.3 bps (khoảng 1.6 sai số chuẩn) và ghi khoảng tin cậy bootstrap theo tháng 95% là [-4.2, +36.5] bps (chứa 0); Validation -4.2 bps, [-15.5, +8.9]. Bỏ hoặc hạ cấp lời giải thích "giá đi tiếp sau phá đỉnh" xuống thành giả thuyết chưa kiểm, và ghi rằng trong 51 cấu hình Donchian của lưới v2.1 trung vị trượt giá có hướng ở L15 trên Train là -1.4 bps (37% dương), donchian_v21 đứng thứ 6/51 về mức bất lợi; trên Validation trung vị -5.4 bps (18% dương), hạng 19/51.

3. doc/v4_report.md mục 4: thêm một đoạn ngắn với bảng khác biệt Sharpe (bootstrap khối có ghép cặp, khối trung bình 20 ngày, 2000 lần, seed 42) lấy từ doc/v4_result_feedback.md mục 3.3, và câu: không có bằng chứng E0 kém hơn donchian_v21 và cũng không có bằng chứng ngược lại. Không đổi kết luận 21.6 và không dùng bảng này để đổi tiêu chí (luật dừng 17.2).

4. doc/SPEC.md mục 21.4: sửa câu "lớp phủ bật khoảng một nửa thời gian ở mọi giai đoạn" thành "bật theo thị trường (đo được 26 đến 70% số giờ tùy đồng và giai đoạn, xem doc/v4_report.md mục 5.5)". File SPEC dùng CRLF: giữ nguyên xuống dòng.

Khi xong: liệt kê từng chỗ đã sửa, chạy toàn bộ test, chạy git diff --ignore-space-at-eol để xác nhận chỉ các file ở trên đổi, và nêu chỗ nào không chắc.
```
