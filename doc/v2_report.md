# v2 Report — Nến 1 giờ

> Ngày: 2026-12-05 · Phạm vi: v2 theo `SPEC.md` mục 8.1.1 và mục 16 (nến 1 giờ, 5 đồng, chỉ backtest) · Code: commit `1f25a89` (v2), `6419157` (v2.1)
> **Bản v2.1** áp dụng `v2_feedback.md`. Mục 2.1 đến 2.3 giữ số của v2 (lưới cũ) để đối chiếu, đã sửa lời cho đúng mức; kết quả hiện hành nằm ở mục 2.4.
> Cách làm: Claude lập kế hoạch và review. Gemini (Antigravity CLI `agy`) góp ý kế hoạch và viết code, chia hai phần A và B. Claude đọc lại toàn bộ diff, chạy test và chạy với dữ liệu thật.

---

## 1. Trạng thái hiện tại và những việc đã làm

**Trạng thái:**
- Đã xong code v2.
- Đã quét tham số trên Train và kiểm chứng trên Validation.
- **Holdout mềm chưa chạy.** Mỗi cấu hình chỉ được chạy một lần, nên đây là việc Khoa quyết (mục 4).
- **Forward test chưa làm**, vì cần dữ liệu thời gian thực và tiêu chí phải ghi vào SPEC trước khi bắt đầu.

| Yêu cầu v2 trong SPEC | Đã làm |
|---|---|
| Chia dữ liệu theo mục 8.1.1 | Train đến 2023-12-31, Validation từ 2024-01-01 đến 2026-06-30, Holdout mềm từ 2026-07-01. Config `configs/v2_1h.yaml`, có `final_split: holdout`. |
| Holdout chạy một lần, khóa commit, tham số và config | Lệnh `validate --split holdout --i-know-test-runs-once`. Khóa riêng nằm ở `runs/holdout_lock.json`, khóa theo `chiến lược@1h` và ghi commit, tham số, hash config. Không chạy được khi code chưa commit. |
| Vùng không giao dịch dựa trên chi phí | Tham số `band`: chỉ vào lệnh khi tín hiệu vượt ngưỡng `band`. `sma_cross` có trễ hai chiều, `donchian` lọc lúc vào lệnh. Lưới gồm 0, 0.3% (≈ chi phí một vòng mua bán) và 1%. `band = 0` cho kết quả y hệt v1. |
| Báo cáo vòng quay vị thế và số lệnh | Thêm cột "Lệnh/năm" và "Vòng quay/năm" vào mọi báo cáo. |
| Loại cấu hình dưới 20 lệnh khỏi suy luận thống kê | Không chọn làm "tốt nhất" khi quét. Loại khỏi PBO, SPA/Holm và phương sai Sharpe dùng cho DSR. |
| Độ nhạy với mốc cắt và ranh giới thời gian | Mục mới "Timing Sensitivity": vào lệnh trễ 1 và 2 nến, dời điểm bắt đầu tập 1 giờ và 12 giờ. |
| Hiệu chỉnh nhiều phép thử | Kiểm định SPA của Hansen (2005) và Holm, dùng bootstrap khối dừng trên toàn bộ lưới tham số, so với buy & hold. |
| Hệ số Sharpe $\sqrt{24 \cdot 365}$ | Sharpe trong các bảng tính theo nến giờ, nhân $\sqrt{8760}$. Phần suy luận thống kê (bootstrap, DSR, PBO, SPA) tính trên lợi suất gộp theo ngày để giữ đơn vị giống v1 (ghi rõ trong báo cáo). |

**Sửa thêm:**
- **Lỗi cắt mốc ngày.** Code cũ lấy Train là `<= 2021-12-31 00:00`, nên với nến giờ sẽ mất 23 giờ ở mỗi ranh giới. Nay đổi sang `< ngày + 1`. Kết quả nến ngày không đổi.
- **Thiếu giờ trong dữ liệu Binance.** Mỗi đồng thiếu từ 20 đến 128 giờ, khoảng 0.2%, phần lớn trong các đợt bảo trì, đợt dài nhất 34 giờ. Các giờ thiếu được lấp bằng nến phẳng (giá bằng giá đóng cửa trước, khối lượng 0), có cột `filled`, và số giờ đã lấp ghi vào manifest. Nến ngày vẫn kiểm tra chặt như cũ.
- **Sổ ghi cấu hình đã thử tách theo khung thời gian**: `runs/trials_1h.jsonl`. Mỗi dòng ghi thêm số lệnh.

**Kiểm thử:**
- 81 test ở v2; 93 test ở v2.1 (thêm test Holdout, cổng loại bớt, SPA khớp biến động, look-ahead cho `band`), tất cả qua.
- Chạy lại `sma_cross` và `donchian` của v1 trên nến ngày: kết quả khớp từng số với trước khi đổi code.

**Cách dùng:**

```powershell
python -m crypto_bt download --config configs/v2_1h.yaml
python -m crypto_bt sweep --strategy donchian --split train --config configs/v2_1h.yaml
python -m crypto_bt validate --strategy donchian --params '{"band":0.003,"n_entry":480,"n_exit":168}' --split validation --config configs/v2_1h.yaml
```

**Dữ liệu:** Binance, nến 1 giờ, đến 2026-12-05.

| Đồng | Bắt đầu | Số nến |
|---|---|---:|
| BTC, ETH | 2017-08-17 | 81.5 nghìn |
| BNB | 2017-11-06 | 79.6 nghìn |
| XRP | 2018-05-04 | 75.3 nghìn |
| SOL | 2020-08-11 | 55.4 nghìn |

---

## 2. Kết quả

### 2.1 Chọn tham số trên Train (đến 2023-12-31)

Tổng cộng 85 cấu hình đã thử: 33 `sma_cross`, 24 `donchian`, 27 `rsi_mr`, cộng buy & hold. Mỗi chiến lược lấy cấu hình có Sharpe danh mục cao nhất trong số các cấu hình có ít nhất 20 lệnh.

| Chiến lược | Tốt nhất trên Train | Sharpe (Train) | Số lệnh |
|---|---|---:|---:|
| Buy & hold | | 1.16 | |
| `sma_cross` | nhanh 24h, chậm 1200h, band 1% | 1.56 | 175 |
| `donchian` | vào 480h, thoát 168h, band 0.3% | 1.43 | 181 |
| `rsi_mr` | chu kỳ 72h, mua 30, bán 70 | 0.78 | 20 (vừa đủ ngưỡng) |

Các cấu hình tốt nhất đều là chu kỳ dài, và nằm ở mép lưới (`slow` = 1200, `n_entry` = 480, `n_exit` = 168 đều là giá trị lớn nhất), nên lưới v2 chưa bao quát vùng tốt nhất (v2.1 mở rộng lưới, mục 2.4). Việc chọn ra `band` khác 0 không chứng tỏ `band` có ích: chênh Sharpe giữa các mức `band` chỉ cỡ 0.03, nằm trong nhiễu. Cấu hình v2 tương ứng gần đúng cấu hình v1 tính theo ngày (`sma_cross` 1/50 ngày, `donchian` 20/7 ngày).

### 2.2 Kiểm chứng trên Validation (2024-01-01 đến 2026-06-30), danh mục 5 đồng, sau phí và trượt giá

| | Lợi nhuận | Sharpe | Sụt tối đa | Lệnh | Lệnh/năm | Số đồng qua | Kết luận mục 10 | DSR | PBO |
|---|---:|---:|---:|---:|---:|---|---|---:|---:|
| Buy & hold | +24.1% | 0.45 | −63.0% | | | | | | |
| `sma_cross` | +34.4% | 0.51 | −40.6% | 100 | 40 | 2/5 (BTC, ETH) | không qua | 0.06 | 70% |
| `donchian` | +46.8% | 0.66 | −31.9% | 92 | 37 | 4/5 (trượt BNB) | **đáng xem xét tiếp** | 0.10 | 37% |
| `rsi_mr` | +29.8% | 0.57 | −24.5% | 7 | 3 | 2/5 | không đủ mẫu (7 < 30) | 0.08 | 16% |

**Kiểm định nhiều phép thử** (75 cấu hình có ít nhất 20 lệnh trên Validation; 9 cấu hình bị loại):
- SPA có p = 1.00.
- Holm không giữ lại cấu hình nào.

**Tầng thống kê:** "chưa đủ bằng chứng" cho cả 3. Khoảng tin cậy 95% của chênh lệch Sharpe so với buy & hold đều chứa 0, ví dụ `donchian` là [−0.87, 1.14]. DSR đều dưới 0.1, rất xa ngưỡng 0.95.

**Các kiểm tra độ bền của `donchian`:**

| Kiểm tra | Kết quả |
|---|---|
| Chi phí ×0 / ×1 / ×2 / ×3 | +54.7% / +46.8% / +39.3% / +32.3%. Hòa vốn ở khoảng 8.4 lần chi phí giả định. |
| Vào lệnh trễ 1 và 2 nến | +57.1%, +60.1%. Chỉ dời giờ khớp lệnh mà lợi nhuận đổi 10 đến 13 điểm, cỡ một nửa phần hơn B&H: đây là **ngưỡng nhiễu**, không phải bằng chứng bền |
| Dời điểm bắt đầu 1 giờ và 12 giờ | +46.1%, +46.2% |
| Đóng góp từng đồng | XRP +29.8 điểm phần trăm, ETH +12.6, BTC +9.6, SOL +2.2, BNB −7.3 |
| Bỏ đồng tốt nhất (XRP) | +21.3%, so với B&H cũng bỏ XRP là +13.0% |
| Tham số lệch ±20% | Không sụp đổ ở danh mục; chỉ BNB sụp đổ |

### 2.3 Đọc kết quả

- **`donchian` (v2) qua mục 10 trên Validation**: 4/5 đồng, danh mục thỏa điều kiện 1 đến 4, sụt tối đa bằng một nửa B&H, bỏ XRP vẫn hơn B&H, còn lãi khi chi phí gấp 3. Nhưng đây **gần như là bản lặp lại kết quả Test của v1** (cùng họ luật, cùng giai đoạn, `donchian` v1 trên Test được +41.7%), nên là một bằng chứng đọc hai lần, không phải bằng chứng mới.
  - Biến thể lệch giờ thực thi cho lợi nhuận dao động 10 đến 13 điểm; mọi chênh lệch cỡ đó là nhiễu.
- **Nhưng chưa có bằng chứng thống kê:**
  - DSR 0.10 sau khi tính 85 cấu hình đã thử.
  - Khoảng tin cậy rất rộng.
  - SPA không bác được giả thuyết "không cấu hình nào hơn B&H".
- **Vì sao SPA cho p = 1.00.** SPA so **lợi suất trung bình theo ngày**. B&H dao động gấp đôi (độ lệch chuẩn theo ngày 3.0% so với 1.45% của `donchian`), nên trung bình cộng theo ngày của B&H cao hơn mọi cấu hình, dù lợi nhuận gộp thấp hơn. Vậy phần hơn của các chiến lược nằm ở **giảm rủi ro**, không ở lợi suất trung bình. Điều này khớp với `PAPERS.md` và với v1.
- **Lưu ý về tập Validation:** giai đoạn 2024 đến 2026-06 đã bị nhìn ở mức nến ngày khi chạy Test của v1 (SPEC 8.1.1). Kết quả ở đây chỉ là chẩn đoán, không phải bằng chứng độc lập.
- `sma_cross`: PBO 70%, tức cấu hình tốt nhất trên Train rất có thể chỉ đẹp nhờ khớp quá mức. Chỉ qua 2/5 đồng.
- `rsi_mr`: chỉ 7 lệnh. Cấu hình tốt nhất trên Train vừa đủ 20 lệnh, nên trên Validation gần như không giao dịch.

**Kết luận v2 (lưới cũ):** `donchian` (480h/168h, band 0.3%) qua mục 10 trên Validation, chưa có bằng chứng thống kê. Kết luận này đã được thay bằng v2.1 (mục 2.4).

### 2.4 v2.1: lưới mở rộng, ngưỡng chọn 30 lệnh, SPA khớp biến động

**Thay đổi** (theo `v2_feedback.md`, chốt trong SPEC trước khi chạy lại):
- Lưới mở rộng chỉ trên Train: `slow` thêm 1800, 2400; `n_entry` thêm 720, 960; `n_exit` thêm 336. Tổng số cấu hình đã thử: **136** (57 `sma_cross`, 51 `donchian`, 27 `rsi_mr`, buy & hold).
- Chọn "tốt nhất" trên Train chỉ trong các cấu hình có ít nhất **30 lệnh** (SPEC 16, v2.1).
- SPA và Holm so với **buy & hold đã khớp biến động**, nên đo đúng "Sharpe cao hơn B&H".
- Holdout mềm đóng băng đến **2026-12-04**; khóa ghi ngày, số nến và hash dữ liệu. Holdout dùng cổng loại bớt riêng (SPEC 8.1.2: h1 lãi, h2 sụt không tệ hơn B&H, h3 còn lãi khi chi phí gấp đôi, h4 không đồng nào quá 70% phần lãi).
- Thêm test look-ahead cho `band > 0` (qua), thử trễ 3 và 6 nến, đếm lệnh khớp trên nến bị lấp.

**Chọn lại trên Train:**

| Chiến lược | Tốt nhất trên Train (v2.1) | Sharpe | Lệnh | So với v2 |
|---|---|---:|---:|---|
| `sma_cross` | nhanh 24h, chậm 1200h, band 1% | 1.56 | 175 | không đổi; `slow` 1200 nay nằm giữa lưới |
| `donchian` | vào 720h, thoát 336h, band 0 | 1.52 | 115 | **đổi** (v2: 480/168/0.3%); `n_exit` 336 lại ở mép lưới |
| `rsi_mr` | chu kỳ 24h, mua 25, bán 50 | 0.39 | 234 | đổi, vì cấu hình cũ chỉ có 20 lệnh |

Vùng tốt nhất của `donchian` rất phẳng: hơn chục cấu hình có Sharpe từ 1.42 đến 1.52, nên chênh lệch giữa chúng là nhiễu. `n_exit` vẫn ở mép, nhưng mình không mở rộng thêm lần nữa: đuổi theo mép trên một vùng phẳng chỉ làm tăng số cấu hình đã thử.

**Kiểm chứng trên Validation (2024-01-01 đến 2026-06-30), danh mục 5 đồng, sau phí và trượt giá:**

| | Lợi nhuận | Sharpe | Sụt tối đa | Lệnh | Lệnh/năm | Số đồng qua | Kết luận mục 10 | DSR | PBO |
|---|---:|---:|---:|---:|---:|---|---|---:|---:|
| Buy & hold | +24.1% | 0.44 | −63.0% | | | | | | |
| `sma_cross` | +34.4% | 0.51 | −40.6% | 100 | 40 | 2/5 (BTC, ETH) | không qua | 0.09 | 40% |
| `donchian` | +50.7% | 0.66 | −34.2% | 62 | 25 | 2/5 (ETH, XRP) | **không qua** | 0.15 | 64% |
| `rsi_mr` | +18.7% | 0.52 | −11.8% | 109 | 44 | 1/5 | không qua | 0.13 | 16% |

- **`donchian` mới không qua**: danh mục thỏa điều kiện 1 đến 4, nhưng chỉ 2/5 đồng qua. BTC và SOL lỗ, BNB không hơn B&H.
- **Phần lãi dồn vào XRP**: XRP đóng góp +46.5 điểm trên tổng +50.7 (khoảng 81% phần lãi của các đồng có lãi). Nếu đây là Holdout thì đã trượt h4.
- Độ nhạy: chi phí ×0/×1/×2/×3 cho +55.8% / +50.7% / +45.7% / +40.9%. Trễ 1, 2, 3, 6 nến cho +57.1%, +60.8%, +55.9%, +56.1%. Dời mốc bắt đầu 1h và 12h cho +50.2%, +50.6%. Tham số lệch ±20% không sụp đổ ở danh mục.
- **SPA khớp biến động:** p = 0.76 trên 126 cấu hình (9 bị loại vì dưới 20 lệnh). Holm không giữ lại cấu hình nào. Nay phép thử có thể bác bỏ, nhưng dữ liệu không đủ để bác bỏ. *Giới hạn:* hệ số khớp biến động tính một lần trên toàn mẫu Validation (dùng cả thông tin sau từng thời điểm). Chưa đo ảnh hưởng; chỉ cần ước lượng theo cửa sổ trượt nếu SPA trở thành tiêu chí quyết định (`v2_1_feedback.md` mục 3.3).
- **Tầng thống kê:** "chưa đủ bằng chứng" cho cả 3. Khoảng tin cậy 95% của chênh lệch Sharpe so với B&H: `donchian` [−0.88, 1.08], `sma_cross` [−0.82, 0.77], `rsi_mr` [−1.24, 1.62].

**So sánh `band`** (cùng chu kỳ, chỉ đổi `band`):

| Chiến lược | band | Sharpe Train | Lệnh Train | Lợi nhuận Val | Sharpe Val | Lệnh Val |
|---|---:|---:|---:|---:|---:|---:|
| `sma_cross` 24/1200 | 0 | 1.50 | 283 | +50.9% | 0.63 | 153 |
| | 0.3% | 1.52 | 238 | +50.7% | 0.63 | 128 |
| | 1% | 1.56 | 175 | +34.4% | 0.51 | 100 |
| `donchian` 720/336 | 0 | 1.52 | 115 | +50.7% | 0.66 | 62 |
| | 0.3% | 1.51 | 110 | +52.9% | 0.68 | 59 |
| | 1% | 1.49 | 101 | +64.2% | 0.79 | 46 |
| `donchian` 480/168 | 0 | 1.41 | 192 | +49.1% | 0.68 | 98 |
| | 0.3% | 1.43 | 181 | +46.8% | 0.66 | 92 |
| | 1% | 1.42 | 156 | +43.5% | 0.67 | 72 |

`band` không cho lợi ích nhất quán: hướng tốt xấu đổi chiều giữa Train và Validation, chênh Sharpe trên Train chỉ cỡ 0.03. Với các luật chậm này, `band` chủ yếu bớt lệnh chứ không thêm lợi thế. **Không được** chọn lại `band` theo bảng này, vì cột Validation đã bị nhìn.

**Kết luận v2.1:** **không chiến lược nào qua mục 10 trên Validation.** Kết quả "đáng xem xét tiếp" của v2 phụ thuộc vào cách chọn trong một lưới hẹp: khi lưới rộng hơn, cấu hình được chọn đổi và không còn qua. Đây là dấu hiệu kết quả v2 mong manh. Theo SPEC 8.1.1 quy tắc 2, không cấu hình nào đủ điều kiện sang Forward test.

**Cách đọc số đồng qua** (`v2_1_feedback.md` mục 3.4): mỗi đồng là một lần qua hoặc trượt ngưỡng cứng, nên 1/5 hay 2/5 có thể đổi chỉ vì một đồng lệch nhẹ; với `donchian`, XRP chiếm +46.5 trong +50.7 điểm, tức kết quả gần như của một đồng. "Không chiến lược nào qua" nghĩa là **không có bằng chứng**, không có nghĩa là "có edge nhưng mong manh".

**Run chính thức** (chạy lại trên commit sạch `4c2b1f7`, `git_dirty = False`, số giống hệt từng chữ số với các run trước đó vốn bị cờ dirty, `v2_1_feedback.md` mục 3.1): `runs/20261207T083214Z_donchian_validation_1h`, `runs/20261207T084902Z_sma_cross_validation_1h`, `runs/20261207T090429Z_rsi_mr_validation_1h`.

---

## 3. Đề xuất bước tiếp theo

1. **Không chạy Holdout mềm cho v2.** Không cấu hình nào qua Validation, nên dù qua Holdout cũng không được sang Forward test (SPEC 8.1.1 quy tắc 2). Để dành Holdout (đã đóng băng đến 2026-12-04) cho một ý tưởng mới qua được Validation.
2. **Không quay lại cấu hình v2 cũ (480/168/0.3%)** chỉ vì nó qua Validation. Chọn cấu hình theo Validation biến Validation thành tập Train thứ hai.
3. **Ghi kết luận v2 là "chưa tìm thấy edge ổn định trên nến giờ với 3 họ luật này"**, giống tinh thần mục 10 của v1.
4. Bước kế tiếp hợp lý: v4 (nến 15 phút) hoặc v3 (ML với walk-forward) theo SPEC 16 (đã đổi số hiệu 2026-12-07). Trước v4 nên đo thời gian chạy `validate` (nay khoảng 6 phút mỗi chiến lược với 136 cấu hình, `v2_feedback.md` mục 3.11).

---

## 4. Những việc đang chờ Khoa quyết định

| # | Việc | Ghi chú |
|---|---|---|
| 1 | **Chốt không chạy Holdout cho v2** (mục 3 ý 1) | Nếu Khoa vẫn muốn chạy cho `donchian` 720/336 để tham khảo: `validate --strategy donchian --params '{"band":0.0,"n_entry":720,"n_exit":336}' --split holdout --config configs/v2_1h.yaml --i-know-test-runs-once`. Chỉ chạy một lần, và kết quả không mở cửa sang Forward test. |
| 2 | **Bước tiếp theo: v3 (ML) hay v4 (15 phút)** | SPEC 16. |
| 3 | **Các câu hỏi mở cũ trong SPEC mục 15** | Vẫn còn từ v1. |

---

## 5. Những bẫy và lỗi đã gặp, kèm giải pháp và lý do

| # | Bẫy hoặc lỗi | Hậu quả nếu bỏ qua | Giải pháp | Vì sao làm vậy |
|---|---|---|---|---|
| 1 | **Mốc ngày cắt mất giờ.** Train tính đến `2023-12-31 00:00`, Validation bắt đầu `2024-01-01 00:00`. | Mất 23 giờ ở mỗi ranh giới; dữ liệu rơi vào khoảng trống giữa hai tập. | So sánh `< ngày + 1`. | Đúng với nến giờ và không đổi kết quả nến ngày. |
| 2 | **Dữ liệu giờ của Binance có lỗ** (bảo trì sàn). | Bước kiểm tra dữ liệu dừng chương trình, hoặc engine coi khoảng 34 giờ như 1 nến. | Lấp bằng nến phẳng, đánh dấu `filled`, ghi số giờ vào manifest. | Chỉ khoảng 0.2% số nến. Nến phẳng không tạo lãi lỗ giả, và vẫn truy vết được. |
| 3 | **Tham số số thực bị làm tròn về số nguyên** khi thử lệch ±20% (band 0.003 thành 0). | Phép thử độ nhạy của `band` vô nghĩa. | Số thực làm tròn đến 6 chữ số. | Gemini phát hiện khi review kế hoạch. |
| 4 | **Đơn vị Sharpe lẫn lộn** giữa nến giờ và nến ngày. Sổ ghi cấu hình dùng Sharpe theo ngày cho DSR. | DSR sai nếu trộn Sharpe theo giờ với phương sai theo ngày. | Bảng dùng Sharpe theo giờ ($\sqrt{8760}$); suy luận thống kê gộp lợi suất về ngày. | Giữ công thức DSR và PBO như v1 và so sánh được với v1. |
| 5 | **Sổ ghi cấu hình chung cho nến ngày và nến giờ.** | Số cấu hình đã thử của v2 bị cộng cả 56 cấu hình v1, và phương sai Sharpe bị trộn. | Tách thành `trials_1h.jsonl`. | Mỗi khung thời gian là một nghiên cứu riêng với dữ liệu riêng. |
| 6 | **Tập Test của v1 trùng giai đoạn với Validation và Holdout của v2.** | Chọn luật khi đã biết thị trường 2024–2026 đi thế nào. | SPEC 8.1.1: Validation chỉ là chẩn đoán, Holdout chạy một lần với khóa riêng, Forward test là cổng cuối. | Rò rỉ gián tiếp không sửa được bằng code, chỉ giảm được bằng quy trình. |
| 7 | **Cấu hình ít lệnh lọt vào làm "tốt nhất".** | Sharpe cao nhờ vài lệnh may. | Không chọn cấu hình dưới 20 lệnh. Loại chúng khỏi PBO, SPA và DSR. | SPEC mục 16. `rsi_mr` cho thấy rõ: 20 lệnh trên Train chỉ còn 7 trên Validation. |
| 8 | **SPA cho p = 1.00 với mọi chiến lược**, trông như lỗi. | Tưởng code sai, hoặc đọc nhầm là "chiến lược tệ". | Kiểm tra tay: lợi suất trung bình theo ngày của B&H cao hơn vì dao động mạnh, nên thống kê bằng 0 là đúng. | SPA đo lợi suất trung bình, không đo rủi ro. Phải đọc kết quả theo đúng thứ nó đo. |
| 9 | **Gemini hết giờ (10 phút) nếu giao cả v2 một lần.** | Code làm dở. | Chia hai phần (A: hạ tầng, B: kiểm chứng). Claude review và chạy test sau mỗi phần. | Mỗi phần vừa một lượt và review được trọn vẹn. |
| 10 | **Kết quả v1 có thể bị đổi ngầm** khi sửa code dùng chung. | Kết quả v1 không còn tái lập được. | Mặc định giữ hành vi v1 (`band = 0`, `min_trades_inference = 0`, nến ngày). Chạy lại v1 và so từng số. | Code v2 chạy trên cùng engine với v1, nên phải chứng minh v1 không đổi. |
| 11 | **Ngưỡng 20 lệnh để lọt cấu hình may** (`rsi_mr` 20 lệnh trên Train, 7 trên Validation). | Chọn đúng loại cấu hình mà bộ lọc định chặn. | v2.1: chọn trên Train cần ít nhất 30 lệnh; suy luận thống kê vẫn loại dưới 20. | Bằng ngưỡng điều kiện 4, chốt trong SPEC trước khi chạy lại. |
| 12 | **Tham số tốt nhất nằm ở mép lưới.** | Lưới chưa bao quát vùng tối ưu; "chu kỳ X là tốt nhất" không có cơ sở. | Mở rộng lưới chỉ trên Train và chọn lại. Cấu hình `donchian` đổi và không còn qua Validation. | Cho thấy kết quả v2 mong manh. Chỉ mở rộng một lần để không đuổi theo mép trên vùng phẳng. |
| 13 | **Holdout lấy "đến hết dữ liệu".** | Tải lại dữ liệu là Holdout đổi độ dài; không chứng minh được lượt chạy duy nhất dùng đoạn nào. | `split.holdout_end` cố định; khóa ghi ngày, số nến, hash dữ liệu; từ chối khi dữ liệu chưa phủ hết. | Holdout chỉ chạy một lần nên phải truy vết được. |
| 14 | **Holdout ngắn không thể đạt 30 lệnh.** | Đốt lượt Holdout duy nhất cho kết quả "không đủ mẫu". | Cổng loại bớt riêng h1 đến h4 (SPEC 8.1.2), chốt trước khi chạy. | Holdout ngắn chỉ để loại bớt; tiêu chí phải viết trước khi thấy kết quả. |
| 15 | **SPA so lợi suất trung bình thô** luôn nghiêng về B&H biến động mạnh. | p = 1.00 với mọi cấu hình; phép thử không bao giờ bác bỏ được. | So với B&H đã khớp biến động (lợi suất dư trung bình dương khi và chỉ khi Sharpe cao hơn). | Hỏi đúng câu "hơn B&H khi cùng rủi ro". Ghi chú trung thực: đổi sau khi thấy p = 1.00 trên Validation. |
