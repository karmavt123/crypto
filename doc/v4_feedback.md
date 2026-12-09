# Feedback v4 (SPEC mục 21, nến 15 phút để đo và khớp lệnh, ensemble Donchian E0/E1)

> Ngày: 2026-12-09 · Người xem: Claude · Phạm vi: chỉ đọc SPEC mục 21 (commit `14db872`) và đối chiếu với repo. **Chưa có code v4 và chưa tải dữ liệu 15 phút**, nên phần dữ liệu (số khoảng trống, giá đóng/mở khớp nến giờ) chưa kiểm được; đó là việc của bước V1.

## 1. Đã kiểm, ổn

- Hướng đi đúng với kết quả của dự án: nến 15 phút chỉ để đo biến động và khớp lệnh, tín hiệu vẫn tần suất thấp. Khớp với ghi chú nghiên cứu (`research_notes/.../crypto_trend_evidence.md`, dòng 60): với 5 đồng, thứ đáng thử là ensemble nhiều cửa sổ có định cỡ theo biến động.
- Kỷ luật tốt: không chọn tham số trên dữ liệu (21.3), có ghi chú trung thực rằng E1 được thiết kế sau khi đã biết Validation, Train và Validation chỉ là chẩn đoán, luật dừng 17.2 được nhắc lại.
- Bot Forward chạy lúc phút :10 (`data/forward/update_log.jsonl`, `run_utc` 03:10), nên `L15` (trễ 15 phút) là mô hình khớp hợp lý.
- N toàn dự án: 136 (v2.1) + 8 (v3) + 4 (mục 19) = 148, cộng 2 = 150. Khớp sổ.
- `data.download_symbol(symbol, interval="15m")` có sẵn, có `fill_gaps` và `validate` cho khung khác 1d. Gọi hàm cũ với tham số mới đúng 18.9.
- Dữ liệu Forward (`data/forward/candles/*_1h.parquet`) có lịch sử từ 2017 (BTC, ETH), 2017-11 (BNB), 2018-05 (XRP), 2020-08 (SOL), đủ cho cửa sổ 320 ngày.
- Tiêu chí q1 đến q5 khớp 8.1.2 (h1 đến h4) và m5 (60 lệnh mỗi đồng mỗi năm).

## 2. Bảng tóm tắt

| # | Việc | Mức | Cần sửa ở |
|---|---|---|---|
| 3.1 | V5 (Forward cho v4) chưa làm được với `forward.py` hiện tại | Quan trọng | SPEC 21.8 |
| 3.2 | Thiếu rào Holdout/Test cho lệnh `v4-backtest` và khóa Holdout cho cấu hình mới | Quan trọng | SPEC 21.7, 21.8 (V2, V4) |
| 3.3 | Tiêu chí 21.6 không đo mục đích của E1 (giảm rủi ro so với E0) | Quan trọng | SPEC 21.6 |
| 3.4 | Khởi động tín hiệu con và $\sigma^\ast_t$ chưa nói rõ | Vừa | SPEC 21.4 |
| 3.5 | EWMA với nến bị lấp chưa chốt cách xử lý | Vừa | SPEC 21.2, 21.4, 21.7 |
| 3.6 | `L15`/`L30` khi nến 15 phút mục tiêu bị lấp | Nhỏ | SPEC 21.5 |
| 3.7 | Lệnh do trôi tỉ trọng lẫn với lệnh do tín hiệu | Nhỏ | SPEC 21.6 (báo cáo) |
| 3.8 | Trích dẫn ở 21.1 nói mạnh hơn nguồn đã đọc | Nhỏ (câu chữ) | SPEC 21.1 |

## 3. Chi tiết

### 3.1 V5 chưa làm được với `forward.py` hiện tại (quan trọng)

`forward.py` đọc **một** khung giờ cho mỗi registry (`market.interval`), tải nến khung đó, và mô phỏng bằng `engine.run` (chỉ vị thế 0/1). E0 và E1 cần trọng số từng phần (`engine_frac.run_weights`), và E1 cần thêm nến 15 phút. File `forward.py` lại nằm trong danh sách đóng băng 18.9, nên không sửa hành vi được. Câu "chạy cùng tác vụ mỗi giờ" ở V5 vì vậy chưa có đường thực hiện.

Đề xuất: thêm một bước **V5a** trước V5, viết `forward_v4.py` ở **file mới**, import và dùng lại hàm của `forward.py` mà không sửa; nến 15 phút lưu ở thư mục riêng `data/forward_v4/`. Test bắt buộc: (a) mô phỏng Forward trên một đoạn lịch sử cắt tại thời điểm $T$ cho kết quả **bằng hệt** `v4-backtest` trên cùng đoạn; (b) không look-ahead; (c) `scripts/forward_check.py` và toàn bộ test Forward vẫn qua; (d) `git diff` không đụng file đóng băng.

### 3.2 Rào Holdout/Test (quan trọng)

`risk-backtest` từ chối `holdout` và `test` (và có test cho việc đó). 21.7 chưa yêu cầu điều tương tự cho `v4-backtest`. Thêm:

- Test: `v4-backtest` với `--split holdout` hoặc `test` bị từ chối.
- V4 chạy Holdout **qua một lệnh riêng** có khóa (`runs/holdout_lock.json`), khóa theo tên cấu hình kèm khung giờ `1h+15m`, và khóa băm cả lát dữ liệu Holdout của nến 1h lẫn nến 15 phút theo từng đồng (như 4c2b1f7).
- Ghi rõ Holdout chạy **một lần cho mỗi cấu hình**, và E0/E1 được tính là hai cấu hình.

### 3.3 Tiêu chí 21.6 không đo mục đích của E1 (quan trọng)

E1 sinh ra để giảm rủi ro, nhưng q1 đến q5 chỉ so với `donchian_v21`, không so E1 với E0. E1 có thể qua chỉ vì "yếu hơn E0 một chút" mà không chứng minh được lớp định cỡ có tác dụng. Đề xuất thêm một phán quyết riêng, theo mẫu 19.4, **E1 so với E0 trên cả Train và Validation**: MDD giảm ít nhất 20% tương đối, Sharpe giảm không quá 0.1, lợi nhuận dương ở phí 2×. Quy tắc: nếu E1 không đạt thì **chỉ E0** vào Forward. Phán quyết này không đổi N.

### 3.4 Khởi động tín hiệu con và $\sigma^\ast_t$ (vừa)

- Cửa sổ 320 ngày = 7680 nến giờ. Khi tín hiệu con chưa đủ lịch sử thì **bằng 0** (đứng ngoài), và test phải kiểm. Hệ quả cần ghi: trên SOL (từ 2020-08), $e$ không thể bằng 1 cho tới khoảng giữa 2021; phần đầu đó là một chiến lược khác (ít cửa sổ hơn).
- "Cần ít nhất 180 ngày" của $\sigma^\ast_t$: ghi rõ là 180 ngày giá trị $\hat\sigma$ **hợp lệ**, tức tính sau 30 ngày khởi động riêng của EWMA. Trước đó hệ số là 1.

### 3.5 EWMA với nến bị lấp (vừa)

21.2 nói lợi suất chạm nến bị lấp là "thiếu", nhưng chưa nói cách tính EWMA khi thiếu. Với pandas, `ewm(adjust=False)` có `ignore_na` và `min_periods`, hai lựa chọn cho số khác nhau (thời gian có trôi qua chỗ thiếu hay không). Chốt một cách, ghi vào 21.4, và thêm test: chuỗi có chỗ thiếu cho $\hat\sigma$ đúng với cách tính tay trên dữ liệu nhỏ.

### 3.6 `L15`/`L30` khi nến mục tiêu bị lấp (nhỏ)

21.2 nói lệnh rơi vào nến bị lấp dời sang nến thật kế tiếp. Ghi rõ áp dụng cho **cả lệnh vào lẫn lệnh ra**, và với `L15`/`L30` thì dùng giá mở của nến 15 phút thật đầu tiên không bị lấp tính từ vị trí mục tiêu trong giờ $t+1$; nếu cả giờ bị lấp thì lệnh khớp ở nến thật đầu tiên sau đó (như `L0`).

### 3.7 Lệnh do trôi tỉ trọng (nhỏ)

Dải 0.1 đo trên **tỉ trọng thực** (`qty × giá / equity`), nên giá biến động cũng kích hoạt cân lại dù tín hiệu không đổi. E0 ("chỉ tín hiệu") vì vậy vẫn có lệnh do giá. q5 đếm cả hai loại. Báo cáo nên tách **lệnh do mục tiêu đổi** và **lệnh do trôi tỉ trọng**, để biết phí đến từ đâu. Không đổi tiêu chí.

### 3.8 Câu chữ ở 21.1 (nhỏ)

- **Zarattini, Pagani & Barbon (2025):** ghi chú nghiên cứu chỉ đọc abstract, đây là preprint của tác giả có công ty bán chiến lược, độ tin cậy xếp "trung bình-yếu". Kết quả của họ là danh mục xoay top-20 có định cỡ theo biến động, không phải 5 đồng long/flat. Câu "phủ khoảng Zarattini et al. dùng (vài ngày đến khoảng một năm)" **không có trong những gì đã đọc**: abstract không nêu các cửa sổ. "Có cơ sở nhất" và "gần với CTREND" cũng nói hơi quá (CTREND là cross-section). Nên viết: ý tưởng ít bị bác nhất trong tài liệu đã đọc, bằng chứng yếu; các cửa sổ nhân đôi là lựa chọn của dự án, không lấy từ bài báo.
- **Cohen (2023):** chỉ có abstract và không rõ có tính phí. Khi dùng "nến 60–120 phút tốt hơn 5–15 phút" làm luận cứ, ghi kèm caveat đó.
- **Mroziewicz & Ślepaczuk (2026):** "thua buy & hold" nên là "không thắng buy & hold về Sharpe" (EMA long/short, một lần chia ngoài mẫu).

## 4. Không phải lỗi, nhưng cần nhớ khi đọc kết quả

- $\sigma^\ast_t$ là trung vị trượt 365 ngày, nên E1 bảo vệ khỏi cú tăng biến động **so với một năm gần nhất**, không phải biến động cao tuyệt đối. Trong năm bão kéo dài kiểu 2022, $\sigma^\ast_t$ tự nâng lên và lớp phủ bảo vệ ít dần.
- Theo cách đặt này, lớp phủ giảm vị thế khoảng một nửa số giờ ở **mọi** giai đoạn, nên lợi nhuận bị giảm đều và Sharpe không chắc tăng. Nếu E1 không hơn E0 thì đó là kết quả bình thường, không phải lỗi code.
- q2, q3 so với `donchian_v21` trên Validation, nhưng E1 được thiết kế khi đã biết Validation. Qua 21.6 chỉ là vé vào Holdout/Forward, đúng như spec đã viết, không phải bằng chứng.
- Ensemble đo ở nến giờ nhưng cửa sổ tính theo ngày: tín hiệu con 10 ngày có thể đổi trạng thái ở bất kỳ giờ nào, nhiều lần hơn Donchian tính trên nến ngày. Chưa cần sửa; q5 và số lệnh sẽ cho thấy có thành vấn đề hay không.

## 5. Thứ tự làm

1. Sửa SPEC theo 3.1 đến 3.8 (chỉ sửa tài liệu, chưa đụng code). Không đổi các quyết định ở 21.9 và không đổi N = 2.
2. V1 (tải 15 phút, kiểm 21.2) rồi mới V2. Số khoảng trống và độ khớp với nến giờ có thể đổi mô tả ở 21.2.
3. V2 đến V3 như 21.8, cộng V5a nếu muốn đưa vào Forward.
4. Đồng hồ Forward là nút thắt: càng quyết sớm V5/V5a thì đồng hồ của E0/E1 càng bắt đầu sớm. Việc này không phụ thuộc kết quả backtest 15 phút.

## 6. Prompt cho AI (sửa SPEC, không viết code)

```
Mục 21 của doc/SPEC.md (thiết kế v4) đã được duyệt, nhưng review (doc/v4_feedback.md) tìm ra một số chỗ cần sửa. Hãy sửa CHỈ doc/SPEC.md mục 21 theo mục 3.1 đến 3.8 của doc/v4_feedback.md, và không đổi gì khác.

Ràng buộc:
- Không đổi các quyết định ở 21.9, không đổi N = 2, không đổi tham số ở 21.4 (cửa sổ, K = 6, dải 0.1, half-life 2880 nến 15 phút, cửa sổ trượt 365 ngày).
- File trong Windows dùng CRLF: giữ nguyên kiểu xuống dòng của file, không làm cả file đổi trong git diff.
- Không viết code. Không sửa các file đóng băng ở 18.9.
- Viết bằng tiếng Việt như phần còn lại của SPEC; công thức dùng $...$.

Việc cần làm:
1. 21.8: thêm bước V5a (viết forward_v4.py ở file mới, dùng lại hàm của forward.py bằng import, không sửa; dữ liệu ở data/forward_v4/; test theo 3.1) và sửa V5 để tham chiếu nó.
2. 21.7 và 21.8: thêm test v4-backtest từ chối holdout/test; V4 chạy Holdout qua lệnh riêng có khóa, khóa theo "1h+15m" và băm cả lát Holdout của nến 1h lẫn 15 phút (3.2).
3. 21.6: thêm phán quyết E1 so với E0 trên Train và Validation (MDD giảm ít nhất 20% tương đối, Sharpe giảm không quá 0.1, dương ở phí 2×); nếu E1 không đạt thì chỉ E0 vào Forward (3.3).
4. 21.4: ghi tín hiệu con chưa đủ lịch sử bằng 0; làm rõ "180 ngày" là giá trị sigma hợp lệ; thêm test (3.4).
5. 21.2, 21.4, 21.7: chốt cách EWMA xử lý nến bị lấp (ignore_na, min_periods) và thêm test (3.5).
6. 21.5: làm rõ cách chọn giá cho L15/L30 khi nến mục tiêu bị lấp (3.6).
7. 21.6: báo cáo tách lệnh do mục tiêu đổi và lệnh do trôi tỉ trọng (3.7).
8. 21.1: sửa câu chữ về Zarattini et al., Cohen và Mroziewicz theo 3.8 (đừng nói mạnh hơn nguồn đã đọc).

Khi xong: liệt kê từng chỗ đã sửa (mục, nội dung), chạy git diff --ignore-space-at-eol doc/SPEC.md để xác nhận chỉ mục 21 đổi, và nêu chỗ nào không chắc.
```
