# v1 Report — Crypto Strategy Backtester

> Ngày: 2026-12-05 · Phạm vi: v1 theo `SPEC.md` (nến ngày, 5 đồng, chỉ backtest) · Đi kèm: `PROJECT.md`, `SPEC.md`, `PAPERS.md`
> Cách làm: Claude lập kế hoạch và review, Gemini (Antigravity CLI `agy`) review kế hoạch và viết code, Claude đọc lại toàn bộ code, chạy test và chạy thật.

---

## 1. Trạng thái hiện tại và những việc đã làm

**Trạng thái:** v1 đã xong mọi cột mốc M1 đến M5. M6 (chạy tập Test một lần) **chưa chạy**, vì Khoa quyết định coi kết quả trên tập Validation là kết quả của v1 (mục 4).

| Cột mốc (SPEC mục 14) | Trạng thái | Nằm ở đâu |
|---|---|---|
| M1 Data: tải, kiểm tra, cache nến 1d của 5 cặp | Xong | `src/crypto_bt/data.py` |
| M2 Engine + bộ test mục 13 | Xong | `engine.py`, `tests/` |
| M3 Baseline buy & hold, metrics, báo cáo, danh mục tổng hợp | Xong | `metrics.py`, `portfolio.py`, `report.py` |
| M4 Chiến lược `sma_cross`, `donchian`, `rsi_mr`, `random` | Xong | `strategies/`, `validation.py` (random) |
| M5 Kiểm chứng: chia tập, độ nhạy chi phí và tham số, bootstrap, DSR, PBO, theo năm | Xong | `validation.py`, lệnh `validate` |
| M6 Chạy Test một lần, kết luận | Chưa chạy (chờ quyết định) | Lệnh `validate --split test` đã sẵn sàng |

**Đã làm thêm ngoài spec (để giữ đúng tinh thần spec):**
- Sổ ghi mọi cấu hình đã thử `runs/trials.jsonl`, dùng cho Deflated Sharpe (SPEC 8.3).
- Khóa tập Test `runs/test_lock.json`: mỗi chiến lược chỉ được chạy Test một lần, và chỉ qua lệnh `validate`.
- Mô phỏng cầu dao ở ngưỡng 20/30/40% sụt từ đỉnh (chỉ tham khảo, theo `PROJECT.md` mục 5.4).

**Cách dùng:**

```powershell
pip install -e .
python -m crypto_bt download
python -m crypto_bt sweep --strategy sma_cross --split train
python -m crypto_bt validate --strategy sma_cross --params '{"fast":10,"slow":50}' --split validation
```

Kết quả nằm trong `runs/` (không đưa lên git). Mỗi lần chạy có `report.md`, `validation.json`, `manifest.json`, CSV và biểu đồ.

**Kiểm thử:** 59 test, tất cả qua (`python -m pytest -q`). Test dùng dữ liệu giả, không cần mạng.

**Dữ liệu đã tải (Binance, nến ngày, đến hết 2026-12-03, không thiếu ngày nào):** BTC và ETH từ 2017-08-17, BNB từ 2017-11-06, XRP từ 2018-05-04, SOL từ 2020-08-11.

---

## 2. Kết quả

### 2.1 Chọn tham số trên Train (đến 2021-12-31)
Quét lưới nhỏ theo SPEC 6.3, xếp theo Sharpe của danh mục. Tổng cộng 56 cấu hình đã thử (kể cả buy & hold).

| Chiến lược | Số cấu hình | Tốt nhất trên Train | Sharpe danh mục (Train) |
|---|---:|---|---:|
| `sma_cross` | 19 | fast 10, slow 50 | 1.76 |
| `donchian` | 9 | n_entry 30, n_exit 20 | 1.76 |
| `rsi_mr` | 27 | period 21, buy 30, sell 70 | 1.24 |

### 2.2 Kiểm chứng trên Validation (2022-01-01 đến 2023-12-31), danh mục 5 đồng, sau phí và trượt giá

| | Lợi nhuận | Sharpe | Sụt tối đa | Số đồng qua (mục 10) | DSR | PBO |
|---|---:|---:|---:|---:|---:|---:|
| Buy & hold | −32.6% | −0.00 | −68.5% | — | — | — |
| `sma_cross` | +12.7% | 0.35 | −41.0% | 0/5 | 0.11 | 26% |
| `donchian` | +31.3% | 0.56 | −39.9% | 0/5 | 0.18 | 86% |
| `rsi_mr` | −17.9% | −0.03 | −59.3% | 0/5 | 0.04 | 40% |

### 2.3 Kết luận v1
- **Không chiến lược nào qua tiêu chí mục 10.** Lý do chính: mọi đồng đều "không đủ mẫu", chỉ 1 đến 10 lệnh mỗi đồng trong 2 năm, so với yêu cầu tối thiểu 30.
- **Tầng thống kê: "chưa đủ bằng chứng"** cho cả 3. DSR thấp hơn nhiều so với ngưỡng 0.95, và khoảng tin cậy bootstrap của chênh lệch Sharpe so với buy & hold đều chứa 0.
- `sma_cross` và `donchian` **giảm rủi ro rõ rệt** so với buy & hold trong giai đoạn 2022–2023 (sụt tối đa khoảng −40% thay vì −68%). Điều này khớp với `PAPERS.md`: lợi thế của luật kỹ thuật chủ yếu nằm ở giảm rủi ro, không phải lãi cao hơn. Nhưng chỉ với vài lệnh mỗi đồng thì chưa thể phân biệt với may rủi.
- `donchian` có PBO 86%: cấu hình tốt nhất trên Train rất có thể chỉ đẹp nhờ khớp quá mức với dữ liệu cũ.
- `rsi_mr` yếu nhất, đúng như tài liệu đã đọc.

**Kết luận v1 (Khoa chốt): "chưa tìm thấy lợi thế đủ tin cậy với các họ chiến lược này trên nến ngày".** Đây là kết quả hợp lệ theo `PROJECT.md` mục 8.

---

## 3. Đề xuất bước tiếp theo

1. **Sang v2 (nến 1 giờ)** theo SPEC mục 16. Lý do: nến ngày cho quá ít lệnh để kết luận. Nến giờ cho nhiều lệnh hơn, nhưng chi phí ăn mòn mạnh hơn. Cần làm kèm:
   - vùng không giao dịch dựa trên chi phí,
   - hệ số Sharpe $\sqrt{24 \cdot 365}$,
   - hiệu chỉnh nhiều phép thử.
   Phần lớn code v1 dùng lại được: engine, metrics, kiểm chứng.
2. **Trước v2, sửa ngưỡng số lệnh trong SPEC mục 10** cho hợp với khung thời gian, hoặc đánh giá theo danh mục. Đây là quyết định của Khoa (mục 4).
3. **v1.1 nếu muốn ở lại nến ngày:** thêm luật OBV + trung bình động và walk-forward chọn lại tham số hằng tháng (SPEC 16). Không kỳ vọng giải quyết được vấn đề cỡ mẫu.
4. **Không dùng kết quả Validation để chọn lại tham số rồi chạy Test**, vì như vậy tập Validation thành tập Train thứ hai.

---

## 4. Những việc đang chờ Khoa quyết định

| # | Việc | Ghi chú |
|---|---|---|
| 1 | **Có chạy tập Test (M6) cho v1 không** | Chạy được một lần cho mỗi chiến lược (`validate --split test --i-know-test-runs-once`). Với cỡ mẫu hiện tại, gần như chắc chắn ra "không đủ mẫu". Khoa đã chọn coi kết quả Validation là kết quả v1, nên mặc định là **không chạy**. |
| 2 | **Ngưỡng 30 lệnh mỗi đồng (SPEC mục 10, điều kiện 4)** cho v2 | Giữ nguyên, hạ ngưỡng, hoặc tính theo danh mục. |
| 3 | **Có sang v2 (nến 1 giờ) không** | Xem mục 3. |
| 4 | **Các câu hỏi mở cũ trong SPEC mục 15** | A1–A6, mốc chia Train/Validation/Test, danh sách 5 đồng, ngưỡng 3/5. v1 đang dùng các giá trị mặc định của spec. |
| 5 | **Phân vai viết code** | `PROJECT.md` mục 6 ghi Khoa tự viết code để học. v1 do Gemini viết, Claude review. Nên cập nhật `PROJECT.md` nếu giữ cách làm này. |

---

## 5. Những bẫy và lỗi đã gặp, kèm giải pháp và lý do

| # | Bẫy hoặc lỗi | Hậu quả nếu bỏ qua | Giải pháp | Vì sao làm vậy |
|---|---|---|---|---|
| 1 | **Đồng niêm yết muộn làm danh mục "nhảy" tiền giả.** Cộng equity 5 đồng khi SOL (2020) xuất hiện sau BTC (2017) thì danh mục tự tăng thêm 1,000 USDT. | Lợi nhuận, Sharpe và sụt giảm của danh mục trên Train bị sai. | Trước ngày có dữ liệu, mỗi đồng được tính là 1,000 USDT tiền mặt nằm yên (`portfolio.combine`). | Đúng với SPEC A9 (5 tài khoản độc lập), không tạo dòng tiền giả. Có test riêng. |
| 2 | **Chỉ báo chưa "khởi động" ở đầu mỗi tập.** Cắt dữ liệu trước rồi mới tính SMA200 thì 200 ngày đầu của Validation và Test trống tín hiệu. | Chiến lược đứng ngoài vô cớ ở đầu mỗi tập, kết quả bị lệch. | Tính tín hiệu trên toàn bộ lịch sử đến hết tập đang xét, rồi mới cắt (`cli.split`). | Không rò rỉ tương lai (chỉ dùng dữ liệu đến hết tập) mà chỉ báo vẫn đầy đủ. |
| 3 | **Bẫy Donchian:** so `close` với đỉnh N ngày tính cả ngày hôm nay thì không bao giờ phá đỉnh. | Chiến lược không bao giờ vào lệnh. | Dùng đỉnh và đáy của các ngày **trước** (`rolling().shift(1)`). | Có test giả lập breakout. |
| 4 | **Test look-ahead "đỗ suông".** Chuỗi giả 30 ngày ngắn hơn SMA50 nên tín hiệu toàn 0, test luôn qua. | Không phát hiện được rò rỉ dữ liệu tương lai. | Chuỗi giả 300 ngày, và kiểm tra thêm tín hiệu phải có cả 0 lẫn 1. | SPEC 13 yêu cầu kiểm tra ở mọi điểm cắt. Test phải có khả năng thất bại thì mới có giá trị. |
| 5 | **Kiểm tra tổng tiền sai khi còn vị thế mở.** "Vốn cuối = vốn đầu + lãi lỗ các lệnh" không đúng với buy & hold (lệnh chưa đóng). | Test báo sai hoặc bị nới lỏng. | Cộng thêm lãi lỗ chưa chốt của vị thế đang mở. | Đúng với SPEC 13 mà không bỏ qua trường hợp buy & hold. |
| 6 | **Baseline ngẫu nhiên làm sai số lệnh.** Xáo trộn chung các đoạn "giữ" và "đứng ngoài" làm các đoạn cùng loại dính nhau, và tín hiệu ngày cuối không bao giờ được khớp. | So sánh với ngẫu nhiên không công bằng (khác số lệnh và thời gian giữ). | Xáo riêng độ dài đoạn 1 và đoạn 0 rồi xếp xen kẽ, bỏ qua tín hiệu ngày cuối. | Giữ đúng số lệnh và tỷ lệ giữ vị thế theo SPEC 6.2. |
| 7 | **Tập Test có thể bị chạy nhiều lần**, hoặc bị khóa bởi `run` mà không có đánh giá đầy đủ. | Vi phạm SPEC 3.3 ("Test chạy một lần"), hoặc mất cơ hội chạy Test có tiêu chí. | Chỉ `validate` được chạy Test, phải có cờ `--i-know-test-runs-once`, và khóa theo từng chiến lược trong `runs/test_lock.json`. | Lần chạy Test duy nhất phải ra kết luận theo mục 10. |
| 8 | **Đếm thiếu số cấu hình đã thử.** Nếu chỉ đếm lần chạy hiện tại thì Deflated Sharpe quá lạc quan. | Kết quả "đẹp do may" trông như có ý nghĩa. | Sổ `runs/trials.jsonl` ghi mọi cấu hình, đếm không trùng, gồm mọi chiến lược. Các lần thử độ nhạy ±20% không tính. | SPEC 8.3: ghi cả cấu hình đã bỏ đi. |
| 9 | **Công thức DSR:** phải dùng kurtosis Pearson (chuẩn = 3), không phải kurtosis dư, và Sharpe theo ngày (chưa năm hóa). | DSR sai lệch. | Dùng `kurt() + 3` và Sharpe theo ngày. Có test so với bảng SPEC 8.3. | Đúng công thức của Bailey và López de Prado (2014). |
| 10 | **Ma trận PBO bị đứt ở ranh giới Train/Validation** nếu ghép hai lần chạy riêng (vốn reset, vị thế bị đóng). | PBO sai. | Chạy liền một mạch từ đầu đến hết Validation (tập nội bộ `trainval`). | CSCV cần một chuỗi lợi suất liên tục. |
| 11 | **Gemini (`agy -p`) không chạy được lệnh.** Ở chế độ không tương tác, `agy` tự chặn mọi lệnh shell và dừng cả lượt. | Lần đầu Gemini dừng ngay, không viết được file nào. | Dặn Gemini chỉ đọc và ghi file. Claude tự chạy test, cài đặt và tải dữ liệu. | Không dùng `--dangerously-skip-permissions` để tránh agent tự chạy lệnh tùy ý trên máy. |
| 12 | **Gemini hết giờ (10 phút) giữa Phase 3b.** | Code có thể làm dở. | Kiểm tra từng hạng mục, đọc toàn bộ diff, chạy test. Lần này đã đủ, không phải làm lại. | Một lượt không đủ dài thì không tin báo cáo của nó, phải tự kiểm. |
| 13 | **Tên model của Gemini không thấy trong lệnh chạy.** | Không biết đang dùng model nào. | `agy models` liệt kê model; mặc định là `gemini-4-neon-high`, giữ nguyên. | Ghi lại để lần sau không phải tìm. |
| 14 | **Tiêu chí 30 lệnh mỗi đồng không khớp với nến ngày.** | Mọi chiến lược trên nến ngày đều ra "không đủ mẫu", bất kể tốt hay dở. | Giữ nguyên spec cho v1 và ghi kết quả là "không đủ mẫu". Đưa vào mục 4 để quyết cho v2. | Đổi tiêu chí sau khi đã thấy kết quả là tự lừa mình. |
