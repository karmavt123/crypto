# v2 Report — Nến 1 giờ

> Ngày: 2026-12-05 · Phạm vi: v2 theo `SPEC.md` mục 8.1.1 và mục 16 (nến 1 giờ, 5 đồng, chỉ backtest) · Code: commit `1f25a89`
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
- 81 test, tất cả qua.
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

Cả hai chiến lược theo xu hướng đều chọn cấu hình có `band`. Các cấu hình tốt nhất đều là chu kỳ dài (khoảng 1 đến 7 tuần), không phải giao dịch ngắn trong ngày.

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
| Vào lệnh trễ 1 và 2 nến | +57.1%, +60.1% (không xấu đi) |
| Dời điểm bắt đầu 1 giờ và 12 giờ | +46.1%, +46.2% |
| Đóng góp từng đồng | XRP +29.8 điểm phần trăm, ETH +12.6, BTC +9.6, SOL +2.2, BNB −7.3 |
| Bỏ đồng tốt nhất (XRP) | +21.3%, so với B&H cũng bỏ XRP là +13.0% |
| Tham số lệch ±20% | Không sụp đổ ở danh mục; chỉ BNB sụp đổ |

### 2.3 Đọc kết quả

- **`donchian` trên nến giờ là kết quả tốt nhất từ đầu dự án.** Qua 4/5 đồng, danh mục thỏa điều kiện 1 đến 4, sụt tối đa chỉ bằng một nửa B&H.
  - Kết quả không dựa vào một đồng: bỏ XRP vẫn hơn B&H.
  - Không nhạy với giờ thực thi hay mốc cắt.
  - Vẫn còn lãi khi chi phí tăng gấp 3.
- **Nhưng chưa có bằng chứng thống kê:**
  - DSR 0.10 sau khi tính 85 cấu hình đã thử.
  - Khoảng tin cậy rất rộng.
  - SPA không bác được giả thuyết "không cấu hình nào hơn B&H".
- **Vì sao SPA cho p = 1.00.** SPA so **lợi suất trung bình theo ngày**. B&H dao động gấp đôi (độ lệch chuẩn theo ngày 3.0% so với 1.45% của `donchian`), nên trung bình cộng theo ngày của B&H cao hơn mọi cấu hình, dù lợi nhuận gộp thấp hơn. Vậy phần hơn của các chiến lược nằm ở **giảm rủi ro**, không ở lợi suất trung bình. Điều này khớp với `PAPERS.md` và với v1.
- **Lưu ý về tập Validation:** giai đoạn 2024 đến 2026-06 đã bị nhìn ở mức nến ngày khi chạy Test của v1 (SPEC 8.1.1). Kết quả ở đây chỉ là chẩn đoán, không phải bằng chứng độc lập.
- `sma_cross`: PBO 70%, tức cấu hình tốt nhất trên Train rất có thể chỉ đẹp nhờ khớp quá mức. Chỉ qua 2/5 đồng.
- `rsi_mr`: chỉ 7 lệnh. Cấu hình tốt nhất trên Train vừa đủ 20 lệnh, nên trên Validation gần như không giao dịch.

**Kết luận v2 (trên Validation):** `donchian` (480h/168h, band 0.3%) đáng đưa sang Holdout mềm. Chưa có chiến lược nào có bằng chứng thống kê.

---

## 3. Đề xuất bước tiếp theo

1. **Chạy Holdout mềm cho `donchian` (480/168, band 0.3%).** Đây là cấu hình duy nhất qua mục 10 trên Validation.
   - Theo SPEC 8.1.1, chỉ cấu hình qua cả Validation và Holdout mới được sang Forward test.
   - Holdout chỉ dài khoảng 5 tháng, nên chỉ dùng để loại bớt, không để khẳng định.
   - Chạy một lần duy nhất và đã khóa tham số. Mục 4 có câu hỏi cho Khoa.
2. **Nếu `donchian` qua Holdout:** ghi tiêu chí Forward test vào SPEC trước khi bắt đầu (độ dài tối thiểu, số lệnh tối thiểu, điều kiện qua). Đề xuất trong SPEC là ít nhất 3 tháng.
3. **Không chỉnh lại tham số dựa trên kết quả Validation ở mục 2.2.** Nếu chỉnh, Validation thành tập Train thứ hai.
4. **Cân nhắc cho SPA:** SPA đang so lợi suất trung bình, nên luôn thiên về B&H vì B&H dao động mạnh. Nếu muốn kiểm định đúng lợi thế "giảm rủi ro", có thể so trên lợi suất đã chuẩn hóa theo biến động. Phải ghi vào SPEC trước khi dùng, và không dùng cho dữ liệu đã thấy.

---

## 4. Những việc đang chờ Khoa quyết định

| # | Việc | Ghi chú |
|---|---|---|
| 1 | **Có chạy Holdout mềm cho `donchian` không** | `validate --strategy donchian --params '{"band":0.003,"n_entry":480,"n_exit":168}' --split holdout --config configs/v2_1h.yaml --i-know-test-runs-once`. Chạy được **một lần**, trên code đã commit. Đề xuất chỉ chạy `donchian`. `sma_cross` và `rsi_mr` đã không qua Validation; chạy thêm chỉ tốn lượt Holdout. |
| 2 | **Tiêu chí Forward test** | Phải ghi vào SPEC trước khi bắt đầu (SPEC 8.1.1, quy tắc 3). |
| 3 | **Có đổi cách kiểm định SPA không** (mục 3, ý 4) | Chỉ áp dụng cho dữ liệu chưa thấy. |
| 4 | **Các câu hỏi mở cũ trong SPEC mục 15** | Vẫn còn từ v1. |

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
