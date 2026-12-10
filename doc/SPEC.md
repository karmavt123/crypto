# SPEC v1 — Crypto Strategy Backtester

> Trạng thái: **DRAFT chờ Khoa duyệt** · Ngày: 2026-12-05 · Phạm vi: **chỉ backtest, không đặt lệnh nào (kể cả Testnet)** · Dữ liệu v1: **5 đồng, nến ngày**
> Tài liệu tham khảo: `PAPERS.md` (10 paper đã đọc). Chỗ nào ghi "theo PAPERS.md" là đã chỉnh theo kết quả đọc.
> Thư mục dự án: `D:\Projects\crypto` · Ngôn ngữ: Python (core engine tách module để sau này thay bằng C++ nếu cần)

---

## 1. Mục tiêu

Dựng một công cụ để **kiểm chứng bằng dữ liệu lịch sử** xem một chiến lược giao dịch crypto có thật sự thắng được phí, trượt giá và chiến lược "mua rồi giữ" (buy & hold) hay không, **trước khi** bỏ bất kỳ đồng tiền thật nào hay viết bot đặt lệnh.

Kết quả có thể là "chiến lược này không đủ tốt". Đó là một kết quả hợp lệ và đáng giá của v1.

### Không phải mục tiêu của v1 (non-goals)
- Không đặt lệnh, không kết nối tài khoản Binance, không cần API key (chỉ dùng dữ liệu công khai).
- Không đảm bảo lợi nhuận. Spec này không hứa và không được hiểu là hứa điều đó.
- Không short, không đòn bẩy, không futures.
- Không dữ liệu tick/orderbook, không HFT.
- Không giao diện web/dashboard. Đầu ra là file báo cáo và biểu đồ.

---

## 2. Các quyết định đã chốt

| Hạng mục | Quyết định |
|---|---|
| Phạm vi v1 | Chỉ backtest |
| Thị trường | 5 cặp spot trên Binance: `BTCUSDT`, `ETHUSDT`, `BNBUSDT`, `SOLUSDT`, `XRPUSDT` (danh sách là đề xuất, xem A7) |
| Khung thời gian | v1: nến ngày (`1d`), mốc giờ UTC. Các bản sau: nến 1 giờ rồi 15 phút để tiến gần giao dịch thực tế (mục 16) |
| Ngôn ngữ | Python trước; engine tách module để có thể thay bằng C++ sau |
| Họ chiến lược | Chưa chọn; v1 hỗ trợ cắm nhiều chiến lược và so sánh (mục 6) |

### Giả định mặc định do spec đề xuất (Khoa xác nhận hoặc đổi)
| # | Giả định | Lý do |
|---|---|---|
| A1 | Chỉ **long hoặc đứng ngoài** (không short) | Khớp với giao dịch spot, đơn giản, đúng với tài khoản nhỏ |
| A2 | Phí mỗi chiều = **0.10%** | Mức phí spot phổ biến của Binance; chỉnh trong config (xác minh lại biểu phí hiện tại của tài khoản) |
| A3 | Trượt giá mỗi chiều = **0.05%** | Ước lượng thận trọng cho các đồng thanh khoản cao (BTC, ETH có thể thấp hơn, đồng nhỏ hơn có thể cao hơn); đây là **giả định**, không phải số đo |
| A4 | Tín hiệu tính trên giá đóng cửa ngày $t$, **khớp lệnh ở giá mở cửa ngày $t+1$** | Tránh look-ahead bias |
| A5 | Vốn ban đầu = **1,000 USDT mỗi đồng** trong backtest, kết quả báo cáo theo % | Kết quả theo % không phụ thuộc vốn; vốn thật nhỏ (~200k VND) chỉ ảnh hưởng ngưỡng lệnh tối thiểu, ghi chú ở mục 12 |
| A6 | Lãi suất phi rủi ro = 0 khi tính Sharpe | Đơn giản hóa |
| A7 | 5 đồng gồm BTC, ETH, BNB, SOL, XRP | Đều là đồng vốn hóa lớn, thanh khoản cao, có cặp USDT trên Binance. Xem rủi ro thiên lệch người sống sót ở mục 15 |
| A8 | Mỗi đồng chạy **độc lập**, tài khoản riêng, **một bộ tham số chung** cho cả 5 đồng | Tham số riêng cho từng đồng dễ overfit hơn nhiều |
| A9 | Ngoài kết quả từng đồng, báo thêm **danh mục tổng hợp** = tổng equity của 5 tài khoản độc lập, không tái cân bằng | Cho cái nhìn tổng thể mà không phát sinh thêm lệnh |

---

## 3. Nguyên tắc thiết kế (bắt buộc)

1. **Không look-ahead:** tại thời điểm ra quyết định ở ngày $t$, chiến lược chỉ được thấy dữ liệu đến hết ngày $t$.
2. **Mọi kết quả đều sau phí và trượt giá.** Không có chế độ "bỏ phí" trong báo cáo chính.
3. **Chia dữ liệu theo thời gian, không xáo trộn.** Tập kiểm tra cuối (test) chỉ chạy **một lần** khi đã chốt tham số.
4. **Luôn có baseline:** buy & hold và (tùy chọn) vào lệnh ngẫu nhiên, để biết "thắng" so với cái gì.
5. **Báo cáo cả số lần thử.** Thử càng nhiều tham số thì càng dễ gặp kết quả đẹp do may; phải ghi lại số cấu hình đã thử.
6. **Tái lập được:** cùng dữ liệu + cùng config + cùng phiên bản mã nguồn thì ra cùng kết quả.
7. **Không tin kết quả đẹp bất thường.** Kết quả quá tốt coi là nghi lỗi (look-ahead, bug tính phí) cho đến khi chứng minh được ngược lại.

---

## 4. Kiến trúc

```
data  ->  signals (strategy)  ->  engine (portfolio sim)  ->  metrics  ->  report
```

| Module | Trách nhiệm | Không được làm |
|---|---|---|
| `data` | Tải, kiểm tra, cache nến | Không chứa logic chiến lược |
| `strategies` | Nhận dữ liệu quá khứ, trả về mục tiêu vị thế (0 hoặc 1) cho ngày kế tiếp | Không tự tính phí, không nhìn dữ liệu tương lai |
| `engine` | Mô phỏng khớp lệnh, phí, trượt giá, vốn, vị thế | Không biết chiến lược cụ thể |
| `metrics` | Tính chỉ số từ chuỗi equity và danh sách lệnh | Không đọc dữ liệu thô |
| `report` | Sinh `report.md`, biểu đồ, CSV | Không tính lại số liệu |

Với nhiều đồng, pipeline chạy **riêng cho từng đồng** (mỗi đồng một tài khoản độc lập), rồi một bước tổng hợp cộng equity thành danh mục (A9). `engine` không biết có bao nhiêu đồng.

Ranh giới `engine` nhận vào hai mảng giá và một mảng tín hiệu, trả ra chuỗi equity và danh sách lệnh. Chọn ranh giới này để sau này có thể viết lại `engine` bằng C++ mà không đụng phần còn lại.

---

## 5. Dữ liệu

### 5.1 Nguồn
- Nến `1d` của 5 cặp ở mục 2 từ **dữ liệu công khai của Binance** (kho dữ liệu lịch sử `data.binance.vision` hoặc endpoint REST klines). Khi triển khai, **xác minh endpoint, giới hạn số nến mỗi request và định dạng cột theo tài liệu chính thức của Binance**; spec không cố định chi tiết này.
- Không cần API key.

### 5.2 Schema chuẩn hóa (sau khi tải)
| Cột | Kiểu | Ghi chú |
|---|---|---|
| `open_time` | datetime64 UTC | Mốc 00:00 UTC, dùng làm index |
| `open`, `high`, `low`, `close` | float | USDT |
| `volume` | float | Số đồng cơ sở (base asset) |
| `quote_volume` | float | USDT |
| `trades` | int | Số giao dịch |

### 5.3 Kiểm tra chất lượng (bắt buộc, dừng chương trình nếu lỗi)
- Index tăng dần, không trùng.
- Không thiếu ngày liên tiếp (báo cáo mọi khoảng trống).
- `low <= open, close <= high`; giá và volume dương.
- Nến cuối cùng phải là **nến đã đóng**, loại bỏ nến của ngày đang diễn ra.
- Ghi lại hash của file dữ liệu và khoảng ngày vào manifest của mỗi lần chạy.
- Mỗi đồng có **ngày bắt đầu dữ liệu khác nhau** (đồng niêm yết muộn có lịch sử ngắn hơn). Ghi ngày bắt đầu từng đồng vào manifest; không điền bù hay nội suy phần thiếu.

### 5.4 Lưu trữ
`data/raw/` (bản tải về, không sửa tay) và `data/processed/` (đã kiểm tra, định dạng Parquet hoặc CSV). Thư mục `data/` không đưa vào git.

---

## 6. Chiến lược

### 6.1 Giao diện chung
Mỗi chiến lược, **chạy riêng trên từng đồng**, nhận chuỗi nến của đồng đó đến hết ngày $t$ và trả về vị thế mục tiêu cho ngày $t+1$: `1` (giữ đồng đó) hoặc `0` (giữ USDT). Vì dùng nến ngày nên mỗi đồng mỗi ngày có tối đa một thay đổi vị thế. Tham số khai báo trong config và dùng chung cho cả 5 đồng (A8).

### 6.2 Các họ chiến lược để so sánh trong v1
| ID | Chiến lược | Ý tưởng | Tham số chính | Rủi ro điển hình |
|---|---|---|---|---|
| `bh` | Buy & Hold | Baseline, mua ngày đầu, giữ đến hết | Không | Là thước đo, không phải ứng viên |
| `sma_cross` | Cắt nhau của hai SMA | Long khi SMA nhanh > SMA chậm | `fast`, `slow` | Nhiều tín hiệu giả khi thị trường đi ngang |
| `donchian` | Breakout kênh Donchian | Vào khi phá đỉnh $N$ ngày, thoát khi thủng đáy $M$ ngày | `n_entry`, `n_exit` | Vào trễ, giá quay đầu |
| `rsi_mr` | RSI hồi quy | Mua khi RSI quá bán, thoát khi hồi | `period`, `buy_th`, `sell_th` | Bắt dao rơi khi xu hướng giảm mạnh |
| `random` | Vào/thoát ngẫu nhiên | Baseline ngẫu nhiên có cùng số lệnh và tỷ lệ thời gian giữ vị thế | `seed`, `n_runs` | Chỉ để so sánh |

**Kỳ vọng từ tài liệu (theo PAPERS.md):** trong các luật kỹ thuật trên BTC, nhóm trung bình động và breakout có kết quả trung bình, RSI yếu nhất. Lợi thế chủ yếu nằm ở điều chỉnh rủi ro (rủi ro nhỏ hơn), không phải lợi nhuận tuyệt đối cao hơn buy & hold. Vì vậy hãy kỳ vọng nhiều cấu hình sẽ không qua, và coi đó là bình thường.

**Ngoài v1:** mô hình ML dự đoán lên/xuống (xem Roadmap). Lý do hoãn: dễ overfit và look-ahead hơn nhiều, nên chỉ đáng làm khi khung backtest đã đáng tin.

### 6.3 Giới hạn tham số
Mỗi chiến lược chỉ được quét lưới tham số **nhỏ** (ví dụ 5 đến 10 giá trị mỗi tham số). Tổng số cấu hình đã thử được ghi vào báo cáo.

---

## 7. Mô hình khớp lệnh

- **Thời điểm:** tín hiệu từ giá đóng cửa ngày $t$ thực thi ở **giá mở cửa ngày $t+1$**.
- **Chi phí khi mua:** $P_{\text{fill}} = P_{\text{open}} \cdot (1 + s)$, phí $f$ trừ vào lượng nhận được.
- **Chi phí khi bán:** $P_{\text{fill}} = P_{\text{open}} \cdot (1 - s)$, phí $f$ trừ vào tiền nhận được.
- $s$ = trượt giá mỗi chiều, $f$ = phí mỗi chiều (mặc định ở mục 2).
- **Quy mô vị thế:** mỗi đồng có tài khoản riêng. Khi tín hiệu là `1` thì đưa **toàn bộ vốn của tài khoản đó** vào đồng tương ứng; khi `0` thì bán hết về USDT. Không đòn bẩy, không giữ phần lẻ.
- **Không tính** funding, lãi vay, thuế, chênh lệch tỷ giá VND.
- Equity hằng ngày được mark-to-market theo giá đóng cửa.

---

## 8. Quy trình kiểm chứng

### 8.1 Chia dữ liệu theo thời gian
| Tập | Khoảng (mặc định, chỉnh trong config) | Dùng để |
|---|---|---|
| Train | đầu dữ liệu đến 2021-12-31 | Chọn tham số |
| Validation | 2022-01-01 đến 2023-12-31 | Kiểm tra tham số đã chọn có sống sót qua giai đoạn khác |
| Test | 2024-01-01 đến hết dữ liệu | **Chạy một lần duy nhất** sau khi khóa tham số |

Ba tập này cố tình rơi vào các chế độ thị trường khác nhau (tăng mạnh, giảm sâu, phục hồi) để lộ chiến lược chỉ hợp một giai đoạn.

Các đồng có ngày bắt đầu khác nhau nên tập Train dài ngắn khác nhau (ví dụ đồng niêm yết muộn có ít năm hơn BTC). Tập Validation và Test dùng **chung mốc ngày cho mọi đồng**.

### 8.1.1 Chia dữ liệu cho v2 và các bước sau (chốt 2026-12-05)

**Vì sao không dùng lại mốc của v1.** Tập Test của v1 (2024-01-01 đến 2026-12-03) đã chạy xong và đã được đọc kết quả. Nến giờ của giai đoạn đó là cùng đường giá với nến ngày, nên nếu v2 lại lấy 2024 đến nay làm Test thì người chọn luật đã biết trước thị trường đi thế nào (rò rỉ gián tiếp, không phải lỗi code).

| Tập (v2) | Khoảng | Trạng thái dữ liệu | Dùng để |
|---|---|---|---|
| Train | đầu dữ liệu giờ đến 2023-12-31 | chưa dùng cho nến giờ | Chọn tham số |
| Validation | 2024-01-01 đến 2026-06-30 | **đã bị nhìn** ở mức nến ngày (Test của v1) | Kiểm tra tham số sống sót, chạy lặp được. Coi là chẩn đoán, không phải bằng chứng độc lập |
| Holdout mềm | 2026-07-01 đến 2026-12-04 (đóng băng, v2.1) | **đã bị nhìn một phần**: số tổng và bảng theo năm của nến ngày trong v1 đã bao gồm đoạn này, nến giờ thì chưa | Chạy **một lần** mỗi cấu hình sau khi khóa tham số (khóa riêng cho v2, theo cặp chiến lược và khung thời gian) |
| Forward test | từ ngày khóa trở đi | **chưa tồn tại** lúc khóa | Cổng cuối trước khi nghĩ đến tiền thật, ghi tín hiệu (hoặc paper trading ở v5) trên dữ liệu thời gian thực |

Quy tắc:
1. **Khóa trước khi chạy Holdout mềm và Forward test:** commit hash, tham số, hash config. Đổi bất cứ thứ gì sau khi đã thấy kết quả Holdout mềm thì Holdout mềm coi như đã hỏng cho cấu hình đó, và Forward test phải bắt đầu lại.
2. **Chỉ cấu hình qua tiêu chí mục 10 trên Validation và qua cổng loại bớt (mục 8.1.2) trên Holdout mềm** mới được đưa vào Forward test. Kết quả nến ngày của v1 không dùng làm cổng cho v2.
3. **Forward test (chốt v2.1):** dài ít nhất 3 tháng, dùng cùng cổng loại bớt mục 8.1.2, không có số lệnh tối thiểu (chỉ báo số lệnh). Lý do: luật chậm chỉ có khoảng 8 lệnh trong 3 tháng, nên đòi đủ lệnh theo mục 8.3 là không thể đạt.
4. **Holdout mềm ngắn** (khoảng 5 tháng, kỳ vọng chừng 16 lệnh với `donchian`), nên tầng "bằng chứng thống kê" và điều kiện 4 (30 lệnh) gần như không thể đạt ở đây. Nó chỉ dùng để loại bớt, không để khẳng định.
5. **Ngày cuối Holdout mềm được đóng băng** bằng `split.holdout_end` trong config. Khóa Holdout ghi ngày đầu, ngày cuối thực tế, số nến và hash từng file dữ liệu. Không chạy nếu dữ liệu chưa phủ hết đến `holdout_end`.

### 8.1.2 Cổng loại bớt cho Holdout mềm và Forward test (chốt v2.1, 2026-12-05, trước khi chạy Holdout)

Ở hai tập này **không dùng** kết luận mục 10 (vì điều kiện 4 không thể đạt với mẫu ngắn). Thay vào đó, trên **danh mục**, sau phí và trượt giá:

- **h1.** Lợi nhuận ròng dương.
- **h2.** Max drawdown không tệ hơn buy & hold.
- **h3.** Vẫn dương khi phí và trượt giá gấp đôi.
- **h4.** Không đồng nào chiếm quá 70% phần lãi của danh mục (tính trên các đồng có lãi; chỉ xét khi h1 đúng).

Qua cả 4 thì ghi **"chưa bị loại"**, trượt bất kỳ điều kiện nào thì ghi **"bị loại"**. Luôn báo số lệnh, kèm cảnh báo "mẫu nhỏ" khi dưới 30. Qua cổng này **không phải bằng chứng**; các chỉ số khác (điều kiện mục 10 từng đồng, bootstrap, DSR) vẫn được báo cáo để tham khảo.

### 8.2 Kiểm tra độ bền
- **Độ nhạy tham số:** dịch tham số tốt nhất ±20%; kết quả phải suy giảm êm, không sụp đổ (tìm "cao nguyên", tránh "đỉnh nhọn").
- **Độ nhạy chi phí (theo PAPERS.md):** chạy lại với phí và trượt giá ở mức 0, 1×, 2× và 3× mặc định, và tính **chi phí hòa vốn** (mức chi phí mỗi chiều làm lợi nhuận ròng về 0). Tài liệu cho thấy lợi thế của luật kỹ thuật trên BTC mất đi khi chi phí tăng vài lần, và việc bỏ qua chi phí có thể làm CAGR phình gần gấp đôi.
- **So với ngẫu nhiên:** chiến lược phải nằm ở phần cao của phân phối kết quả của `random` cùng số lệnh.
- **Nhất quán giữa các đồng:** chiến lược tốt thật nên tốt ở nhiều đồng với **cùng** tham số, không chỉ một đồng. Lưu ý các đồng crypto thường đi cùng chiều nhau, nên 5 đồng **không** tương đương 5 phép thử độc lập.
- **Khoảng tin cậy:** bootstrap lợi suất theo ngày hoặc theo lệnh để có khoảng ước lượng cho Sharpe và tổng lợi nhuận.
- **Lưu ý cỡ mẫu:** dữ liệu ngày trong khoảng chín năm chỉ có chừng ba nghìn nến và thường chỉ vài chục lệnh. Báo cáo phải nêu rõ số lệnh; ít lệnh thì kết luận yếu.

### 8.3 Hiệu chỉnh cho số lần thử và độ dài mẫu (theo PAPERS.md)

Thử nhiều cấu hình rồi chọn cái tốt nhất sẽ cho kết quả đẹp ngay cả khi không có lợi thế thật, và mức "đẹp do may" tính được. Với dữ liệu ngày và $K$ cấu hình độc lập có Sharpe thật bằng 0, Sharpe năm hóa của cấu hình tốt nhất kỳ vọng xấp xỉ:

$$\mathbb{E}\big[\max \widehat{SR}\big] \approx \sigma_{SR}\Big[(1-\gamma)\,\Phi^{-1}\!\big(1-\tfrac{1}{K}\big)+\gamma\,\Phi^{-1}\!\big(1-\tfrac{1}{Ke}\big)\Big], \qquad \sigma_{SR}\approx\sqrt{\tfrac{1}{\text{số năm}}}$$

với $\gamma \approx 0.5772$ (hằng số Euler–Mascheroni). Bảng dưới do mình tính bằng code theo công thức này, giả định các cấu hình độc lập và lợi suất xấp xỉ phân phối chuẩn:

| Số cấu hình đã thử $K$ | Dữ liệu 9 năm | Dữ liệu 3 năm (cỡ tập Test) |
|---|---|---|
| 4 | 0.35 | 0.61 |
| 10 | 0.52 | 0.91 |
| 36 | 0.72 | 1.24 |
| 100 | 0.84 | 1.46 |
| 360 | 0.98 | 1.71 |

Cách đọc: thử 36 cấu hình trên 9 năm dữ liệu thì Sharpe năm hóa khoảng 0.7 xuất hiện chỉ do may. Một cấu hình đã khóa tham số chạy trên tập Test 3 năm cần Sharpe năm hóa khoảng $1.645 \times 0.58 \approx 0.95$ mới vượt ngưỡng ý nghĩa 5% (một phía) so với "không có lợi thế". Vì vậy tập Test ngắn thường **không đủ sức** phân biệt lợi thế vừa phải với may rủi.

Lưu ý: các biến thể của cùng một chiến lược (ví dụ nhiều cặp SMA) tương quan mạnh nên số cấu hình độc lập thực tế nhỏ hơn $K$, bảng có thể ước lượng cao.

Yêu cầu:
- Ghi **tổng số cấu hình đã thử** (kể cả cái bỏ đi) vào `manifest.json`.
- Báo **Deflated Sharpe Ratio** theo số cấu hình đó.
- Báo **PBO** (xác suất overfitting, phương pháp CSCV) tính trên ma trận lợi suất của các cấu hình ở Train và Validation. PBO là chẩn đoán, **không** dùng làm mục tiêu tối ưu; ngưỡng thường dùng là 5%.

---

## 9. Chỉ số báo cáo

Tính trên chuỗi equity hằng ngày, mỗi chiến lược và cả baseline:

- Tổng lợi nhuận, CAGR
- Max drawdown, thời gian hồi phục dài nhất
- Sharpe (chuẩn hóa theo 365 ngày vì crypto giao dịch mỗi ngày):

$$\text{Sharpe} = \sqrt{365}\cdot\frac{\bar{r}}{\sigma_r}$$

- Sortino, Calmar ($\text{CAGR} / |\text{MaxDD}|$)
- Số lệnh, tỷ lệ lệnh thắng, lợi nhuận trung bình mỗi lệnh
- Tỷ lệ thời gian có vị thế (exposure)
- Tổng phí và trượt giá đã trả (đo bằng % vốn)
- **Mô phỏng cầu dao (chỉ để tham khảo):** với vài ngưỡng thử (ví dụ sụt 20%, 30%, 40% từ đỉnh vốn), cho biết cầu dao sẽ kích hoạt khi nào và kết quả cuối ra sao nếu bot ngắt lúc đó. Dùng để hiệu chỉnh ngưỡng ở `PROJECT.md` mục 5, **không** dùng để chọn chiến lược.
- **Chi phí hòa vốn** mỗi chiều (mục 8.2)
- **Deflated Sharpe Ratio** và **PBO**, kèm tổng số cấu hình đã thử (mục 8.3)
- **Kết quả theo từng năm dương lịch** (lợi nhuận, drawdown, số lệnh) để thấy chiến lược chỉ hợp một giai đoạn hay không. Tập Test 2024 trở đi nằm trong một giai đoạn thị trường duy nhất, và trong một nghiên cứu với dữ liệu giai đoạn đó, buy & hold vượt các cấu hình đã tinh chỉnh.

---

## 10. Tiêu chí "qua vòng v1"

> **Bản v1.1 (2026-12-05), sửa trước khi chạy Test.** Điều kiện 4 chuyển từ từng đồng sang cả danh mục, và điều kiện 6 có định nghĩa chính thức. Lý do: trên nến ngày, mỗi đồng chỉ có 1 đến 10 lệnh trong 2 năm, nên ngưỡng 30 lệnh mỗi đồng không thể đạt bất kể chiến lược tốt hay dở, và quy tắc "bất kỳ lân cận nào lỗ" thất bại do nhiễu. Lý do đến từ toán về cỡ mẫu, không phải từ kết quả Test (tập Test chưa chạy). Xem `v1_feedback.md` mục 3.2 và 3.3. *Ghi chú trung thực:* định nghĩa mục 6 được viết sau khi đã thấy kết quả Validation (12/15 cặp bị cờ "sụp đổ" theo luật cũ), dù Test chưa chạy.

Với **từng đồng**, một chiến lược thỏa **tất cả** điều kiện sau trên tập **Test**, sau phí và trượt giá, thì coi là "qua" ở đồng đó:

1. Lợi nhuận ròng dương.
2. Sharpe **hoặc** Calmar cao hơn buy & hold.
3. Max drawdown không tệ hơn buy & hold.
4. *(v1.1: chuyển xuống danh mục, xem bên dưới.)* Số lệnh từng đồng vẫn được báo cáo; đồng nào dưới 30 lệnh thì gắn cờ cảnh báo "mẫu nhỏ".
5. Vẫn dương khi phí và trượt giá gấp đôi.
6. Kết quả không sụp đổ khi tham số lệch ±20%. **Định nghĩa (v1.1):** coi là sụp đổ nếu **hơn một nửa** số bộ tham số lân cận có lợi nhuận ròng ≤ 0, **hoặc** (khi Sharpe gốc dương) **trung vị** Sharpe của các lân cận thấp hơn một nửa Sharpe gốc.
7. Đứng ở nửa trên của phân phối chiến lược `random`.

**Kết luận chung:** chiến lược chỉ được coi là **đáng xem xét tiếp** (không phải "đảm bảo có lời") khi qua ở **ít nhất 3 trong 5 đồng**, và danh mục tổng hợp (A9) thỏa các điều kiện 1 đến 3 **và có tổng cộng ít nhất 30 lệnh** (điều kiện 4, v1.1). Nếu danh mục dưới 30 lệnh thì kết luận là "không đủ mẫu để kết luận". Lưu ý: lệnh của 5 đồng không độc lập hoàn toàn vì các đồng thường đi cùng chiều. Ngưỡng 3/5 là đề xuất, xem câu hỏi mở.

**Hai tầng kết luận (theo PAPERS.md).** Qua các điều kiện trên chỉ có nghĩa là *đáng xem xét tiếp*. Báo cáo ghi thêm một tầng riêng: **có bằng chứng thống kê hay không**, tức khoảng tin cậy bootstrap của chênh lệch Sharpe so với buy & hold không chứa 0 và Deflated Sharpe Ratio (xác suất Sharpe thật dương sau hiệu chỉnh) từ 0.95 trở lên. Với tập Test khoảng 3 năm, tầng này rất khó đạt, và trong các nghiên cứu về chiến lược BTC sau chi phí mình đọc thì phần lớn cũng không đạt. Không đạt tầng này thì ghi "chưa đủ bằng chứng", không ghi "thất bại".

Nếu không chiến lược nào qua, v1 vẫn coi là hoàn thành: kết luận là "chưa tìm thấy edge với các họ chiến lược này".

---

## 11. Đầu ra mỗi lần chạy

Thư mục `runs/<timestamp>_<strategy>/` chứa:
- `manifest.json`: phiên bản mã nguồn (git hash nếu có), hash dữ liệu, config đầy đủ, seed, số cấu hình đã thử
- `trades.csv`: danh sách lệnh (thời điểm, giá khớp, phí, trượt giá, lý do)
- `equity.csv`: equity hằng ngày
- `metrics.json`
- `report.md`: bảng chỉ số, kết luận so với tiêu chí mục 10, các cảnh báo
- `equity.png`, `drawdown.png`

Kết quả tách theo từng đồng (thư mục con theo mã cặp) cộng thêm một thư mục `portfolio/` cho danh mục tổng hợp.

Báo cáo phải gắn nhãn rõ: đâu là **số đo** từ dữ liệu, đâu là **giả định** (phí, trượt giá).

---

## 12. Cấu trúc dự án và config

```
crypto/
├─ doc/
│  └─ SPEC.md
├─ data/            (không đưa vào git)
│  ├─ raw/
│  └─ processed/
├─ src/crypto_bt/
│  ├─ data.py
│  ├─ strategies/
│  │  ├─ base.py
│  │  ├─ sma_cross.py
│  │  ├─ donchian.py
│  │  ├─ rsi_mr.py
│  │  └─ random_baseline.py
│  ├─ engine.py
│  ├─ portfolio.py
│  ├─ metrics.py
│  └─ report.py
├─ configs/
│  └─ default.yaml
├─ tests/
├─ runs/            (không đưa vào git)
└─ pyproject.toml
```

Ví dụ `configs/default.yaml` (tên khóa viết tiếng Anh, giá trị là mặc định ở mục 2 và 8):

```yaml
market:
  symbols: [BTCUSDT, ETHUSDT, BNBUSDT, SOLUSDT, XRPUSDT]
  interval: 1d          # v1; các bản sau: 1h, rồi 15m
costs:
  fee_per_side: 0.001
  slippage_per_side: 0.0005
capital:
  initial_usdt: 1000    # mỗi đồng
split:
  train_end: "2021-12-31"
  validation_end: "2023-12-31"
strategies:
  sma_cross:
    fast: [10, 20, 30]
    slow: [50, 100, 200]
```

**Lưu ý vốn thật:** nếu sau này dùng ~200k VND (khoảng 8 USD), cần kiểm tra ngưỡng giá trị lệnh tối thiểu của Binance cho `BTCUSDT`. Backtest v1 bỏ qua ràng buộc này nên kết quả theo % chưa phản ánh nó. Nếu chia ~200k VND cho 5 đồng thì mỗi đồng chỉ khoảng 1.6 USD, nhiều khả năng dưới mức lệnh tối thiểu, nên giao dịch thật với vốn này có thể chỉ chạy được một vài đồng (cần xác minh mức tối thiểu hiện hành).

---

## 13. Kế hoạch kiểm thử phần mềm

| Loại | Nội dung |
|---|---|
| Look-ahead | Sửa dữ liệu **sau** ngày $t$; tín hiệu tại ngày $t$ **không được đổi**. Phải đặt điểm cắt ở **mọi** ngày quyết định, không chỉ vài điểm tùy ý: một bộ kiểm tra chỉ cắt ở vài điểm đã bỏ sót rò rỉ một ngày trong một nghiên cứu |
| Khung thời gian lớn (v2, v4) | Khi nối đặc trưng của khung lớn vào khung nhỏ phải dịch một chu kỳ. Sai chỗ này đã làm chỉ số dự đoán ảo cao hơn khoảng 0.2 điểm ROC-AUC trong một nghiên cứu về BTC |
| Phí/trượt giá | Dữ liệu giả nhỏ, tự tính tay và so khớp với `engine` |
| Buy & hold | Với phí và trượt giá bằng 0, kết quả phải bằng $P_{\text{cuối}}/P_{\text{đầu}}$ |
| Tính nhất quán | Tổng equity cuối = vốn + tổng lãi lỗ từng lệnh − tổng phí |
| Dữ liệu | Thiếu ngày, trùng ngày, nến lỗi phải bị chặn bởi bước kiểm tra |
| Tái lập | Chạy hai lần cùng config và seed cho kết quả giống hệt |

---

## 14. Cột mốc

- [ ] **M1 Data:** tải, kiểm tra, cache dữ liệu `1d` của 5 cặp
- [ ] **M2 Engine:** mô phỏng khớp lệnh + bộ test mục 13 xanh
- [ ] **M3 Baseline:** `bh` chạy đúng trên từng đồng, có metrics, báo cáo và danh mục tổng hợp
- [ ] **M4 Chiến lược:** `sma_cross`, `donchian`, `rsi_mr`, `random`
- [ ] **M5 Kiểm chứng:** chia train/validation/test, độ nhạy chi phí, bootstrap, DSR và PBO, kết quả theo năm
- [ ] **M6 Kết luận:** chạy Test một lần, đối chiếu tiêu chí mục 10, viết kết luận

---

## 15. Rủi ro và câu hỏi mở

| Rủi ro | Cách giảm |
|---|---|
| Look-ahead bias lọt vào chỉ báo | Test mục 13, quy ước "quyết định ở $t$, khớp ở $t+1$" |
| Overfitting do quét nhiều tham số | Lưới nhỏ, validation riêng, test chạy một lần |
| Ít lệnh nên không kết luận được | Nêu rõ số lệnh, đặt ngưỡng ≥ 30, bootstrap |
| Giá trị phí/trượt giá sai thực tế | Đặt trong config, chạy độ nhạy ×2 |
| Dữ liệu 2017 đến nay chỉ có vài chu kỳ thị trường | Không khái quát hóa quá mức; ghi rõ trong báo cáo |
| Kết quả quá đẹp | Coi là nghi vấn bug trước khi coi là phát hiện |
| Thiên lệch người sống sót: 5 đồng được chọn vì **hôm nay** đang lớn, còn các đồng đã sụp đổ hoặc bị loại thì không nằm trong mẫu | Ghi rõ hạn chế trong báo cáo; không coi kết quả là bằng chứng cho crypto nói chung. Một nghiên cứu năm 2026 báo cáo rằng lợi nhuận momentum crypto không rõ khi chỉ xét các đồng sống sót và phụ thuộc mạnh vào cách cắt mẫu (mình mới đọc phần tóm tắt). Ở v1.1 thêm vài đồng đã sụp đổ nếu còn dữ liệu (cần xác minh) |
| Tập Test khoảng 3 năm quá ngắn để phân biệt lợi thế thật với may rủi (mục 8.3) | Báo cáo khoảng tin cậy, ghi "chưa đủ bằng chứng" khi cần, không phóng đại |
| Tập Test nằm trong một giai đoạn thị trường duy nhất | Báo cáo theo từng năm; thêm walk-forward ở v1.1 |
| Các đồng tương quan cao, 5 đồng không phải 5 mẫu độc lập | Không coi "qua 5/5" là độ tin cậy gấp 5; xem mục 8.2 |

**Câu hỏi mở:**
1. Có chấp nhận giả định A1 đến A6 ở mục 2 không?
2. Mốc chia Train/Validation/Test ở mục 8 đã hợp lý chưa?
3. Danh sách 5 đồng (A7) và ngưỡng "qua ở ít nhất 3/5 đồng" (mục 10) đã hợp lý chưa?

---

## 16. Roadmap (ngoài v1)

Mục tiêu là tiến dần đến điều kiện gần giao dịch thực tế. Mỗi bước phải qua bộ tiêu chí mục 10 (điều chỉnh cho phù hợp) trước khi sang bước sau, và có thể dừng ở bất kỳ bước nào nếu kết quả không đạt. Các yêu cầu bên dưới rút từ tài liệu đã đọc, xem `PAPERS.md`.

- **Bổ sung cho nến ngày (chưa làm; trước đây gọi là v1.1, tên v1.1 nay dùng cho bản sửa theo `v1_feedback.md`):**
  - Thêm luật dựa trên khối lượng (OBV kết hợp trung bình động): trong nghiên cứu lớn về BTC, lớp luật này có kết quả điều chỉnh rủi ro tốt nhất.
  - Thêm bộ lọc chống nhiễu (số ngày giữ tối thiểu hoặc vùng không giao dịch) nếu không làm lưới tham số phình quá lớn.
  - Thêm đánh giá phụ bằng walk-forward chọn lại tham số hằng tháng (cửa sổ chọn 12 tháng; cửa sổ ngắn hơn cho kết quả kém hơn trong nghiên cứu đó).
  - Thêm vài đồng đã sụp đổ nếu còn dữ liệu (cần xác minh) để kiểm tra thiên lệch người sống sót.
  - Cân nhắc CPCV: một nghiên cứu trên dữ liệu mô phỏng cho thấy nó giảm rủi ro overfitting tốt hơn walk-forward, nhưng mình mới đọc phần tóm tắt nên cần đọc toàn văn trước khi áp dụng.
- **v2: nến 1 giờ** cho cùng 5 đồng. Lệnh nhiều hơn nên chi phí ảnh hưởng nặng hơn. Chia dữ liệu theo mục 8.1.1. Yêu cầu:
  - **Vùng không giao dịch dựa trên chi phí**, chỉ vào lệnh khi biên lợi nhuận kỳ vọng vượt chi phí. Trong một nghiên cứu BTC theo giờ, luật vào lệnh theo dấu dự báo không có bộ lọc này từ +73.5% mỗi năm trước phí xuống −64% sau phí 0.1% (khoảng 10 nghìn lệnh), còn khi có bộ lọc thì chỉ còn vài trăm lệnh và lãi dương.
  - Báo cáo vòng quay vị thế và số lệnh. Loại khỏi suy luận thống kê các cấu hình dưới 20 lệnh.
  - *(v2.1)* Khi chọn cấu hình tốt nhất trên Train, chỉ xét cấu hình có ít nhất **30 lệnh** cho cả danh mục (cùng ngưỡng điều kiện 4), vì ngưỡng 20 để lọt cấu hình may nhờ vài lệnh.
  - Thử độ nhạy với mốc cắt và ranh giới thời gian (kết quả theo phiên có thể đổi lớn chỉ vì dịch một giờ).
  - Hiệu chỉnh nhiều phép thử (Holm, SPA hoặc bootstrap khối) vì số cấu hình tăng nhanh.
  - *(v2.1, chốt trước khi có dữ liệu mới)* SPA và Holm so với **buy & hold đã khớp biến động**: lợi suất ngày của buy & hold được nhân với $\sigma_k / \sigma_{BH}$ (độ lệch chuẩn lợi suất ngày của cấu hình $k$ chia của buy & hold, tính trên cùng tập) trước khi trừ. Lợi suất dư trung bình dương khi và chỉ khi Sharpe theo ngày của cấu hình cao hơn buy & hold, nên phép thử hỏi đúng câu "hơn buy & hold khi cùng mức rủi ro". Bản v2 (so lợi suất trung bình thô) cho p = 1.00 vì buy & hold biến động gấp đôi. *Ghi chú trung thực:* quyết định này đưa ra sau khi đã thấy p = 1.00 trên Validation; Holdout chưa chạy. Kết quả SPA vẫn chỉ để chẩn đoán, không đổi kết luận.
  - Hệ số chuẩn hóa Sharpe đổi từ $\sqrt{365}$ sang $\sqrt{24 \cdot 365}$.
- **Dữ liệu ngoài giá (thêm vào sau khi xử lý xong `v2_feedback.md` mục 3.1 đến 3.5; chưa làm).** Mục tiêu: dùng thông tin của từng ngày (sự kiện kinh tế, tâm lý thị trường, tin tức) để hỗ trợ quyết định, nhưng chỉ ở dạng **con số đã tính sẵn và có dấu thời gian đúng**. Thứ tự làm, từ dễ kiểm chứng đến khó:
  1. **Lịch sự kiện biết trước** (họp FOMC, công bố CPI, báo cáo việc làm). Dùng làm bộ lọc rủi ro (giảm vị thế hoặc không vào lệnh mới quanh sự kiện), không dùng để đoán hướng. Không có look-ahead vì lịch được công bố trước.
  2. **Chuỗi số có lịch sử** (chỉ số Fear & Greed, funding rate và open interest, lãi suất, VIX, chỉ số đô la). Dùng như đặc trưng hoặc bộ lọc chế độ thị trường. Cần xác minh từng nguồn có lịch sử từ năm nào, có miễn phí không, và dùng giá trị đã được công bố tại thời điểm đó (không dùng bản đã hiệu chỉnh về sau).
  3. **Tin tức dạng chữ.** Khó kiểm chứng nhất: cần kho tin có dấu thời gian đúng, và mô hình chấm điểm không được biết tương lai (LLM đọc tin cũ có thể đã thấy giá sau đó, đây là look-ahead khó phát hiện). **Chỉ ghi lại từ bây giờ (chế độ shadow, chưa dùng để vào lệnh)**: mỗi ngày lưu tiêu đề, nguồn, giờ đăng và giờ lưu. Dữ liệu này chỉ được dùng để đánh giá trên khoảng thời gian **sau** ngày bắt đầu ghi (Forward test).
  - Mỗi nguồn mới là thêm đặc trưng và thêm số cấu hình đã thử, nên DSR bị phạt nặng hơn, và phải qua cùng quy tắc Holdout và Forward test như mục 8.1.1. Kết quả mong đợi khiêm tốn: tin lớn thường được giá phản ánh rất nhanh.
  - **Cách ghi tin (chốt 2026-12-05):** chạy trên laptop của Khoa, không chạy trên đám mây. Tập lệnh `src/crypto_bt/newslog.py` (`python -m crypto_bt.newslog`) lấy tiêu đề và link từ RSS công khai, ghi vào `data/news/YYYY-MM-DD.jsonl` (thư mục `data/` đã được git bỏ qua), chạy mỗi giờ bằng Task Scheduler vì feed chỉ giữ 20 đến 50 tin gần nhất. Không lưu nội dung bài. Mốc thời gian đáng tin để dùng sau này là `fetched_at_utc` (lần đầu mình thấy tin), không phải giờ đăng trong feed. Mỗi lần chạy ghi trạng thái từng feed vào `fetch_log.jsonl`. Máy tắt hoặc ngủ thì giờ đó bị lỡ. Cả 7 feed (kể cả Fed và BBC) đã được xác nhận chạy được trên laptop (2026-12-06); vẫn nên kiểm tra `fetch_log.jsonl` định kỳ và sửa danh sách `FEEDS` nếu có nguồn báo lỗi.
  - Bot chỉ nhận số (điểm tâm lý, cờ sự kiện). Không cho LLM đọc tin trực tiếp rồi ra lệnh trong vòng giao dịch: tin tức là đầu vào không đáng tin, có thể chứa chỉ dẫn độc hại (prompt injection) hoặc tin giả.
- **v3:** mô hình ML dự đoán lên/xuống với walk-forward, trên nến 1 giờ, lấy `donchian` (và buy and hold cùng độ biến động) làm baseline phải thắng. Chỉ số phân loại như ROC-AUC khoảng 0.6 không đủ để có lãi sau chi phí, nên phải đánh giá bằng lợi nhuận ròng. Báo cáo mọi mô hình và ngưỡng đã thử, và tính tất cả vào N của DSR. Thiết kế chi tiết ở mục 17 (đề xuất, chờ duyệt).
- **v4: nến 15 phút.** Mọi yêu cầu của v2, cộng thêm khối lượng dữ liệu lớn hơn nhiều. Chiến lược phải thiết kế riêng cho khung ngắn (không dùng lại luật cửa sổ dài như donchian 720), vì phí khoảng 0.3% mỗi vòng mua bán dễ ăn hết biên lợi nhuận. Nếu Python quá chậm thì lúc này mới cân nhắc viết lại `engine` bằng C++. *(Đổi hướng 2026-12-09: nến 15 phút chỉ dùng để đo biến động và khớp lệnh, tín hiệu vẫn tần suất thấp; xem mục 21.)*
- *Đổi số hiệu (chốt 2026-12-07):* trước đây v3 là nến 15 phút và v4 là ML; nay đổi chỗ và ML làm trước. Lý do: nến nhỏ hơn không thêm lệnh độc lập (v2 trên nến giờ chỉ có 62 đến 100 lệnh Validation, ngang v1 nến ngày), còn walk-forward dùng dữ liệu hiện có tốt hơn. Các tài liệu khác đã được đổi theo số mới.
- **v5:** paper trading trên Binance Testnet, kèm module **cầu dao an toàn** (xem `PROJECT.md` mục 5: ngắt khi sụt vốn vượt ngưỡng, giới hạn lỗ ngày, dừng khi mất dữ liệu giá hoặc lỗi API) và nhật ký giao dịch. Thiết kế chi tiết ở mục 22 (đề xuất, chờ duyệt).
- **v6:** chỉ khi các bước trước đều qua tiêu chí và Khoa tự quyết định: thử live với số tiền rất nhỏ, API key chỉ bật quyền trade, tắt rút tiền, giới hạn theo IP. Việc bấm chạy ở bước này do chính Khoa thực hiện.
- **Hướng dài hạn (định hướng, chưa làm, không đổi gì ở v1 đến v6):** hội đồng cố định nhiều cố vấn, cỡ lệnh theo từng đồng và quy tắc thích nghi theo thời gian. Xem mục 20.

---

## 17. Thiết kế v3: mô hình ML với walk-forward (đề xuất 2026-12-07, **đã duyệt 2026-12-07**)

### 17.1 Mục tiêu và thế nào là thành công

Kiểm tra xem một mô hình học máy đơn giản, chạy theo kiểu walk-forward (luôn chỉ học từ quá khứ), có cho lợi nhuận ròng sau phí **tốt hơn luật `donchian`** hay không, với cùng quy trình kiểm chứng của v1 và v2.1.

- Kết quả "không có bằng chứng" là một kết quả hợp lệ, không phải thất bại của dự án. Theo bảng ở mục 8.3, thử 8 cấu hình trên khoảng 2.5 năm Validation thì Sharpe khoảng 0.9 đã có thể xuất hiện chỉ do may, nên rất nhiều khả năng v3 kết thúc ở "chưa đủ bằng chứng".
- ROC-AUC, log-loss và độ chính xác chỉ để chẩn đoán. **Không** dùng làm tiêu chí qua hay trượt (AUC khoảng 0.6 vẫn không đủ để có lãi sau phí).
- Không dùng dữ liệu ngoài giá (tin tức, lịch sự kiện) trong v3. Dữ liệu đó còn đang ghi thu thập và chưa đủ dài.

### 17.2 Đăng ký trước (pre-registration) và luật dừng

Trước khi chạy walk-forward trên Validation, chốt và commit các thứ sau (file config riêng `configs/v3_ml.yaml`), rồi **không đổi** sau khi đã thấy kết quả Validation:

1. Tập đặc trưng (17.3), cách tạo nhãn, lịch huấn luyện lại, ngưỡng vào ra.
2. Lưới cấu hình ở 17.3, tổng cộng **N = 8**. N này được đưa vào DSR; ngoài ra báo thêm DSR với N gộp toàn dự án (sổ ghi v2.1 có 136 cấu hình: 135 cấu hình lưới cộng buy and hold, trong đó 126 đủ lệnh cho SPA; cộng 8 của v3).
3. Cách chọn cấu hình đưa vào Holdout (17.4).

**Luật dừng:** nếu không cấu hình nào qua tiêu chí 17.6 thì v3 kết thúc bằng một báo cáo "chưa có bằng chứng". **Không** được mở rộng lưới, thêm đặc trưng hay đổi nhãn dựa trên kết quả Validation hoặc Holdout (đó là cách đốt dữ liệu). Ý tưởng mới chỉ được thử bằng cách ghi nhận trước rồi đánh giá trên dữ liệu Forward.

### 17.3 Bài toán, đặc trưng, mô hình

**Giao diện.** Giữ hợp đồng chiến lược mục 6.1 (`signals(df, **params)` trả về chuỗi 0/1 cho từng đồng). Mỗi đồng có mô hình riêng, huấn luyện chỉ trên lịch sử của chính đồng đó; tham số dùng chung cho cả 5 đồng (như A8). Mô hình gộp 5 đồng hoặc đặc trưng chéo giữa các đồng cần đổi giao diện, để dành cho bản v3.1 nếu v3 cho thấy có tín hiệu.

**Nhãn** tại nến $t$ (quyết định ở giá đóng của $t$, khớp ở giá mở của $t+1$ như mục 7):

$$y_t = \mathbf{1}\!\left[\frac{\text{open}_{t+1+H}}{\text{open}_{t+1}} - 1 > 0\right]$$

Nhãn dùng giá mở của $t+1$ và $t+1+H$ để khớp với cách `engine` thực sự vào và thoát lệnh.

**Đặc trưng** (một bộ cố định, chỉ dùng thông tin đến hết nến $t$, của chính đồng đó):
- Log-return trên 1, 6, 24, 72, 168, 720 nến.
- Độ biến động thực hiện (độ lệch chuẩn log-return 1 giờ) trên 24 và 168 nến, và tỷ số giữa hai giá trị.
- Vị trí trong kênh Donchian: $(\text{close}-\text{low}_N)/(\text{high}_N-\text{low}_N)$ với $N \in \{168, 720\}$.
- Khoảng cách tới SMA: $\text{close}/\text{SMA}_N - 1$ với $N \in \{168, 1200\}$.
- Khối lượng chuẩn hóa: z-score của khối lượng 24 giờ so với 720 giờ trước đó. *(v3, chốt 2026-12-07)* Nến bị lấp (`filled`, khối lượng 0) được coi là thiếu dữ liệu khi tính đặc trưng khối lượng, không phải khối lượng bằng 0.
- **Không** dùng giờ trong ngày hay thứ trong tuần (dễ học nhầm quy luật giả). Chuẩn hóa đặc trưng (scaler) chỉ fit trên đoạn huấn luyện của từng lần huấn luyện lại.

**Mô hình và lưới (N = 8):**

| Tham số | Giá trị |
|---|---|
| Mô hình | `logit_l2` (hồi quy logistic, điều chuẩn L2); `hgb` (gradient boosting dạng histogram, nông: độ sâu tối đa 3, điều chuẩn mạnh, số cây nhỏ) |
| Chân trời nhãn $H$ | 24 và 168 nến (1 ngày và 1 tuần) |
| Ngưỡng vào/ra $(p_{in}, p_{out})$ | $(0.55, 0.50)$ và $(0.60, 0.50)$ |

Vị thế: vào lệnh khi xác suất dự đoán $\hat p_t > p_{in}$, giữ cho đến khi $\hat p_t < p_{out}$ (hysteresis để giảm số lệnh và phí, cùng ý với `band`). Siêu tham số bên trong mô hình (độ mạnh điều chuẩn, độ sâu) **cố định theo bảng, không tinh chỉnh**. *(Chốt 2026-12-07)* `hgb` đặt `early_stopping=False`: mặc định của scikit-learn tự bật dừng sớm khi dữ liệu trên 10 nghìn hàng và lấy ngẫu nhiên một phần làm tập kiểm tra, khiến kết quả phụ thuộc hạt giống. Khi tắt, cả hai mô hình đều tất định.

### 17.4 Walk-forward và vai trò từng tập dữ liệu

- **Lịch huấn luyện lại:** vào 00:00 UTC ngày 1 mỗi tháng (lịch theo ngày tháng, **không** tính từ ngày cuối của dữ liệu, nếu không kết quả sẽ đổi khi dữ liệu tải thêm). Cửa sổ **mở rộng** (dùng toàn bộ lịch sử từ đầu đến thời điểm huấn luyện). Cần ít nhất 12 tháng lịch sử trước lần dự đoán đầu tiên của từng đồng.
- **Cách ly (purge):** tại thời điểm huấn luyện $T$, chỉ dùng các hàng có $t + 1 + H \le T$, tức nhãn không được dùng giá sau $T$.
- **Dự đoán** cho các nến trong tháng $[T, T+1\text{ tháng})$ dùng mô hình huấn luyện tại $T$.

| Giai đoạn | Việc làm |
|---|---|
| Walk-forward bên trong Train (dự đoán 2022-01-01 đến 2023-12-31) | **Chọn một cấu hình** trong 8 (Sharpe ròng danh mục cao nhất, với điều kiện đủ số lệnh theo `min_trades_select`). Đây là chỗ duy nhất được dùng để chọn |
| Validation (2024-01-01 đến 2026-06-30) | Chạy walk-forward cho cả 8 cấu hình, báo cáo như **chẩn đoán** (Validation đã bị nhìn ở mức nến ngày, xem 8.1.1). Không dùng để chọn |
| Holdout mềm (2026-07-01 đến 2026-12-04) | Chạy **một lần** cho cấu hình đã chọn, chỉ khi nó qua 17.6 trên Validation. Cổng h1 đến h4 của mục 8.1.2 |
| Forward test | Đúng quy trình walk-forward tiếp tục chạy trên dữ liệu thật mới, ít nhất 3 tháng, cổng h1 đến h4, không đổi gì |

### 17.5 Baseline và đối chứng

1. `donchian(720, 336, band 0)` với tham số đóng băng (là cấu hình được chọn trên Train ở v2.1), chạy trên cùng giai đoạn và cùng phí.
2. Buy and hold cùng độ biến động (đã có trong SPA/Holm ở v2.1).
3. **Đối chứng xáo nhãn:** chạy lại quy trình với nhãn bị xáo theo khối (độ dài khối $\ge H$) trong từng đoạn huấn luyện, **chỉ cho cấu hình được chọn** và chỉ cho các lần huấn luyện lại phục vụ các tháng thuộc Validation (vì chi phí tính toán). Số lần: 100 nếu cấu hình được chọn là `logit_l2`, 50 nếu là `hgb` (chốt 2026-12-07). Sharpe thật phải nằm trên phân vị 95 của phân phối này.
4. **Đối chứng bước ngẫu nhiên:** chạy quy trình trên các chuỗi giá ngẫu nhiên tổng hợp (không có quy luật). Kết quả kỳ vọng là Sharpe trung bình quanh 0. Nếu cao hơn rõ rệt thì quy trình đang rò rỉ hoặc có lỗi.

### 17.6 Tiêu chí

Một cấu hình chỉ được gọi là "đáng nghiên cứu tiếp" khi qua **tất cả**:

- **m1.** Qua các điều kiện mục 10 trên danh mục, giai đoạn Validation, sau phí và trượt giá (gồm kiểm tra độ bền chi phí 2× và độ nhạy thời điểm). Với "hàng xóm ±20%", dùng các cấu hình lân cận về ngưỡng vào/ra và $H$ thay cho tham số liên tục.
- **m2.** Không kém `donchian` đóng băng: Sharpe ròng không thấp hơn, và vẫn không thấp hơn ở mức phí 2×. Khoảng tin cậy bootstrap của hiệu hai Sharpe được **báo cáo** (không đòi chặn dưới dương, vì với mẫu này gần như không đạt).
- **m3.** Qua đối chứng xáo nhãn (17.5, mục 3).
- **m4.** *(Bỏ, chốt 2026-12-07.)* Với `early_stopping=False` cả hai mô hình đều tất định, nên đo dao động theo hạt giống không có ý nghĩa. Thay bằng kiểm tra tái lập ở 17.7 (cùng config cho kết quả giống hệt).
- **m5.** Số lệnh mỗi đồng mỗi năm không quá 60 (đề xuất, báo cáo kèm số thực tế), để phí không quyết định kết quả.

Báo cáo thêm **tỷ lệ thời gian giữ vị thế** (exposure) của từng đồng và danh mục, cạnh buy and hold: trong giai đoạn tăng giá, mô hình có thể gần như luôn giữ vị thế và khi đó chỉ là buy and hold đội lốt ML.

Sau đó mới đến Holdout mềm với cổng 8.1.2. Mọi chỉ số thống kê khác (bootstrap, DSR theo N của 17.2, PBO, SPA/Holm) vẫn báo cáo như ở v2.1. Tầng "bằng chứng thống kê" vẫn cần chặn dưới bootstrap > 0 và DSR $\ge$ 0.95.

### 17.7 Kiểm thử phần mềm bổ sung

- **Cắt cụt:** dự đoán tại $t$ không đổi khi bỏ dữ liệu sau $t$ (bao gồm cả việc đặt lịch huấn luyện lại theo ngày tháng). Đặc trưng được kiểm ở **mọi** nến. Chiến lược `ml_walkforward` được kiểm ở các điểm cắt quanh mỗi lần huấn luyện lại; hai phần ghép lại đủ để kết luận (mô hình của tháng $M$ chỉ phụ thuộc dữ liệu đến $T$, đặc trưng tại $t$ chỉ phụ thuộc dữ liệu đến $t$). *(Làm rõ 2026-12-07 theo `v3_feedback.md` 3.2.)* Dùng khung hiện có ở `test_lookahead.py`.
- **Cách ly nhãn:** với mỗi lần huấn luyện lại, không có hàng huấn luyện nào có $t+1+H > T$.
- **Scaler:** thống kê chuẩn hóa chỉ tính từ đoạn huấn luyện (thử bằng cách đổi dữ liệu sau $T$ và kiểm tra mô hình không đổi).
- **Căn nhãn:** nhãn tại $t$ đúng bằng dấu của $\text{open}_{t+1+H}/\text{open}_{t+1}-1$ (tự tính tay trên dữ liệu nhỏ).
- **Tái lập:** cùng config và hạt giống cho kết quả giống hệt.
- **Chuỗi ngẫu nhiên tổng hợp:** xem 17.5, mục 4.

### 17.8 Các bước làm

| Bước | Nội dung | Ai |
|---|---|---|
| M1 | Đặc trưng và nhãn kèm test (căn nhãn, không look-ahead) | AI viết code, Claude xem lại |
| M2 | Bộ walk-forward: lịch huấn luyện lại, cách ly, ghi dự đoán ngoài mẫu, test cắt cụt | AI viết code, Claude xem lại |
| M3 | Chiến lược `ml_walkforward` đúng giao diện mục 6.1, bộ nhớ đệm dự đoán **trên đĩa** theo (cấu hình, đồng, khoảng thời gian, hash config và dữ liệu), vì `validate` gọi lại tín hiệu rất nhiều lần (chi phí ×0 đến ×3, tìm điểm hòa vốn khoảng 30 lần, độ trễ, tham số lân cận, PBO và SPA trên cả lưới) | AI viết code, Claude xem lại |
| M4 | Đối chứng (xáo nhãn, bước ngẫu nhiên), m1 đến m5, tích hợp vào `validate` và đếm N | AI viết code, Claude xem lại |
| M5 | Chạy: chọn cấu hình bằng walk-forward trong Train, chạy Validation chẩn đoán, viết `v3_report.md` | Khoa chạy, Claude đọc và viết báo cáo |

Thư viện: thêm `scikit-learn` như phụ thuộc tùy chọn (`pip install -e .[ml]`), không bắt buộc cho các bước trước.

### 17.9 Quyết định cần Khoa chốt trước khi viết code

| # | Câu hỏi | Mặc định đề xuất |
|---|---|---|
| 1 | Mô hình riêng cho từng đồng hay gộp 5 đồng | Riêng từng đồng (hợp giao diện hiện tại). Gộp là v3.1 |
| 2 | Cửa sổ huấn luyện mở rộng hay trượt | Mở rộng |
| 3 | Lưới N = 8 như 17.3 | Giữ nguyên, không thêm |
| 4 | Thêm `scikit-learn` làm phụ thuộc tùy chọn | Có |
| 5 | Có chạy Holdout cho ML không | Chỉ khi cấu hình đã chọn qua m1 đến m5 trên Validation |
| 6 | Ngưỡng m5 (60 lệnh mỗi đồng mỗi năm) | Giữ làm điểm khởi đầu, sửa được **trước** khi chạy Validation (m4 đã bỏ) |

**Đã duyệt (2026-12-07):** Khoa đồng ý các mặc định 1 đến 6, cùng các chỉnh sửa ghi "chốt 2026-12-07" ở trên (`early_stopping=False` và bỏ m4, số lần xáo nhãn, cache dự đoán trên đĩa, nến bị lấp, báo cáo exposure, số N).

---

## 18. Forward test chạy thời gian thực, chỉ ghi tín hiệu (đề xuất 2026-12-07, **đã duyệt 2026-12-07**, theo các mặc định ở 18.8)

### 18.1 Mục tiêu và vì sao làm ngay

Sau v1 đến v3, toàn bộ dữ liệu lịch sử đã bị nhìn nhiều lần, nên bằng chứng độc lập duy nhất còn lại là **dữ liệu chưa xảy ra**. Dữ liệu đó chỉ tích lũy được theo thời gian thật, nên mỗi tuần chờ là mất một tuần. Mục 18 dựng một bộ ghi chạy hằng giờ trên laptop: lấy nến mới, tính tín hiệu của một danh sách **đã đăng ký trước**, và ghi lại. **Không đặt lệnh, không cần API key** (chỉ dùng dữ liệu công khai). Đây cũng là bộ khung kỹ thuật sẽ tái dùng cho v5.

Mức kỳ vọng phải nói rõ ngay:
- Forward 3 tháng (SPEC 8.1.1, luật 3) là **cổng loại bớt**, không phải bằng chứng. Luật chậm chỉ có khoảng 8 lệnh trong 3 tháng. Theo bảng mục 8.3, để phân biệt Sharpe cỡ 0.5 đến 0.9 với may rủi cần nhiều năm dữ liệu, nên "đủ bằng chứng" có thể mất 1 đến 2 năm. Đây là thực tế của việc kiểm chứng, không phải do công cụ chậm.
- Kết quả có thể là "không có chiến lược nào đáng tin", và đó là kết quả hợp lệ.

### 18.2 Danh sách đăng ký trước (registry)

File `configs/forward_registry.yaml`, commit trước khi bắt đầu, **không sửa** sau đó (muốn thêm hay đổi là một registry mới với đồng hồ mới):

| ID | Chiến lược | Cấu hình đóng băng | Ghi chú |
|---|---|---|---|
| `bh` | Buy and hold | không | Baseline và benchmark |
| `donchian_v21` | `donchian` | 720, 336, band 0 (1h, `configs/v2_1h.yaml`) | Chọn trên Train ở v2.1. Trượt mục 10 trên Validation |
| `sma_v21` | `sma_cross` | 24, 1200, band 1% (1h) | Như trên |
| `rsi_v21` | `rsi_mr` | 24, 25, 50 (1h) | Như trên |
| `ml_v3` | `ml_walkforward` | `logit_l2`, H 168, vào 0.60, ra 0.50 (`configs/v3_ml.yaml`) | Trượt m3 ở v3 |

Cả bốn chiến lược đều **chưa đủ điều kiện** vào Forward chính thức theo SPEC 8.1.1 luật 2 (không cái nào qua mục 10 trên Validation). Vì vậy tất cả được ghi với nhãn **"thông tin, không phải cổng"**. Chúng được đưa vào chỉ để có dữ liệu thật về việc chúng hành xử ra sao ngoài mẫu, đặc biệt là câu hỏi "lãi nhờ đứng ngoài thị trường hay nhờ tín hiệu". Số chiến lược đã đăng ký (**N = 4**, không tính `bh`) được đưa vào mọi điều chỉnh nhiều phép thử khi đọc kết quả.

Quy tắc đọc trước: kết quả **không** được dùng để chọn một chiến lược trong bốn rồi coi nó là "đã thắng". Chỉ khi một cấu hình qua cổng 8.1.2 **và** vượt buy and hold cùng độ biến động với khoảng tin cậy chặn dưới dương **và** (nếu là cấu hình mới) đã được đăng ký đúng quy trình, nó mới được đề xuất sang v5.

### 18.3 Dữ liệu và thời điểm bắt đầu

- **Thư mục dữ liệu riêng** `data/forward/` (nằm ngoài `data/processed/`, cùng được git bỏ qua). **Không bao giờ** ghi đè `data/processed/`, vì hash dữ liệu của các run cũ và đối chứng v3 dựa vào đó.
- **Khởi tạo** (`forward-init`): sao chép lịch sử nến giờ hiện có (đến 2026-12-04 hoặc hơn) vào `data/forward/`, ghi `registry_sha256`, commit hash của code, và thời điểm bắt đầu $T_0$ (UTC, làm tròn lên giờ kế tiếp). Chỉ các nến có `open_time` $\ge T_0$ thuộc Forward. Phần lịch sử trước đó chỉ làm khởi động cho chỉ báo và huấn luyện ML.
- **Cập nhật** (`forward-update`): lấy các nến đã đóng mới nhất của 5 đồng bằng cùng nguồn Binance (`fetch_klines` rồi `normalize_klines` rồi `fill_gaps` rồi `validate`), nối vào `data/forward/`, **không bao giờ dùng nến chưa đóng**. Lệnh phải **lặp lại được** (chạy hai lần liên tiếp không đổi gì) và **bù được khoảng trống** (laptop ngủ, mất mạng: lần chạy sau lấy hết các nến thiếu).
- **Nguồn sự thật là chuỗi nến.** Vì tín hiệu tại nến $t$ chỉ phụ thuộc dữ liệu đến $t$ (đã kiểm bằng test cắt cụt), tín hiệu và đường tiền giả định luôn tính lại được từ chuỗi nến, kể cả khi lỡ một số lần chạy. `signals.jsonl` chỉ là nhật ký kiểm toán (dấu thời gian chạy, nến mới, vị thế mục tiêu từng chiến lược, commit hash).
- **Từ chối chạy** nếu `registry_sha256` hiện tại khác giá trị đã ghi lúc khởi tạo (hash tính sau khi chuẩn hóa xuống dòng về LF, để Git trên Windows đổi LF/CRLF không bị coi là sửa registry), hoặc nếu thấy khoảng trống dài hơn ngưỡng đã định (khi đó ghi cảnh báo và vẫn bù nến thiếu nếu nguồn còn có).

### 18.4 Mô phỏng và báo cáo

- **Mô phỏng:** dùng đúng `engine` hiện có, cùng phí 0.10% và trượt giá 0.05% mỗi chiều, vốn 1,000 USDT mỗi đồng, trên đoạn $\ge T_0$. Vị thế đầu tiên là phẳng; nếu tín hiệu đang là mua thì vào ở giá mở của nến kế tiếp, trả phí như thường.
- **Báo cáo** (`forward-report`, chạy tay hoặc theo lịch): với mỗi ID đã đăng ký và `bh`: số ngày đã trôi qua trên 92 ngày cần, lợi nhuận, Sharpe (gộp theo ngày), sụt tối đa, thời gian giữ vị thế, số lệnh, và cổng h1 đến h4 (SPEC 8.1.2). Từ ngày thứ 92 trở đi thêm khoảng tin cậy bootstrap của chênh lệch với buy and hold cùng độ biến động. Mỗi bảng ghi rõ **"thông tin, không phải cổng"** và N = 4.
- Báo cáo luôn kèm cảnh báo "mẫu nhỏ" khi dưới 30 lệnh.

### 18.5 Chạy hằng giờ trên laptop

Giống `newslog`: Task Scheduler gọi `python -m crypto_bt forward-update` mỗi giờ (đề xuất phút thứ 10, để nến vừa đóng đã có trên sàn). Laptop tắt hoặc ngủ thì lần sau tự bù. Không cần máy luôn bật ở bước này; khi lên v5 (bot thật) mới cần máy hoặc VPS luôn bật.

### 18.6 Kiểm thử phần mềm bổ sung

- **Lặp lại được:** hai lần `forward-update` liên tiếp (dữ liệu không đổi) cho cùng kết quả, không nối trùng nến.
- **Chỉ dùng nến đã đóng:** dữ liệu giả có nến cuối chưa đóng thì nến đó bị bỏ.
- **Bù khoảng trống:** bỏ vài lần chạy giữa chừng, kết quả sau khi bù bằng đúng kết quả chạy liên tục.
- **Không look-ahead:** cắt chuỗi nến tại bất kỳ điểm nào thì vị thế mục tiêu tại các nến trước điểm đó không đổi (dùng khung sẵn có).
- **Registry bị khóa:** đổi registry sau khi khởi tạo thì `forward-update` từ chối chạy.
- **Không ghi vào `data/processed/`:** test kiểm tra hash thư mục này không đổi sau khi chạy.
- **Không dùng mạng trong test:** nguồn dữ liệu được truyền vào dưới dạng hàm giả (như `newslog`).

### 18.7 Các bước làm

| Bước | Nội dung | Ai |
|---|---|---|
| F1 | `forward.py`: khởi tạo, cập nhật, báo cáo, registry, nhật ký, test (18.6) | AI viết code, Claude xem lại |
| F2 | Hướng dẫn Task Scheduler và chạy thử vài giờ | Khoa chạy, Claude đọc nhật ký |
| F3 | Commit registry, chạy `forward-init`, bắt đầu đồng hồ | Khoa |
| F4 | Đọc báo cáo định kỳ (đề xuất mỗi tháng), ghi vào `doc/forward_log.md` | Claude viết, Khoa duyệt |

### 18.8 Quyết định cần Khoa chốt

| # | Câu hỏi | Mặc định đề xuất |
|---|---|---|
| 1 | Danh sách đăng ký như 18.2 (4 chiến lược và `bh`) | Giữ nguyên, không thêm |
| 2 | Có đưa `ml_v3` vào dù đã trượt m3 | Có, ghi "thông tin" |
| 3 | Chạy trên laptop bằng Task Scheduler mỗi giờ | Có |
| 4 | Báo cáo định kỳ mỗi tháng | Có |
| 5 | Chạy Holdout một lần cho `donchian_v21` để nó đủ điều kiện vào Forward chính thức | **Không** (xem báo cáo v2.1); giữ nhãn "thông tin" |

### 18.9 Đóng băng code trong thời gian chạy Forward (thêm 2026-12-09, sau khi bắt đầu đồng hồ)

Mỗi giờ `forward-update` tính lại tín hiệu từ chuỗi nến bằng **code hiện tại của repo**, và `forward-report` mô phỏng lại toàn bộ từ $T_0$. Vì vậy sửa code mà các chiến lược đã đăng ký dùng sẽ âm thầm đổi kết quả Forward, kể cả kết quả của những ngày đã qua.

- **Không đổi hành vi** của: `strategies/` (`buy_hold`, `donchian`, `sma_cross`, `rsi_mr`, `ml_walkforward`), `ml.py`, `engine.py`, `portfolio.py`, `metrics.py`, `timeframe.py`, `forward.py`, và phần xử lý nến trong `data.py` (`normalize_klines`, `fill_gaps`, `validate`, `load`), cho đến khi Forward kết thúc (sớm nhất 92 ngày sau $T_0$ = 2026-12-07 22:00 UTC).
- Việc mới (quản lý rủi ro, v4) viết ở **file hoặc hàm mới**. Được thêm hàm mới vào các file trên nếu hàm cũ giữ nguyên hành vi.
- Sửa lỗi thật trong các file trên vẫn được phép, nhưng phải ghi vào `doc/forward_log.md`: commit, lý do, và kết quả `python scripts/forward_check.py` trước và sau khi sửa (tín hiệu ghi trong `signals.jsonl` phải khớp với code mới, hoặc ghi rõ chỗ lệch).
- Đổi phiên bản thư viện (`scikit-learn`, `numpy`, `pandas`) cũng làm đổi kết quả `ml_v3` (cache ML có dấu vân tay theo phiên bản). Không nâng cấp thư viện trong thời gian này.
- Trước mỗi báo cáo tháng (F4), chạy `scripts/forward_check.py`; báo cáo ghi commit của lần chạy.

## 19. Quản lý rủi ro: cầu dao cho v5 và lớp phủ rủi ro đăng ký trước (đề xuất 2026-12-09, **đã duyệt 2026-12-09** theo các mặc định ở 19.6)

> **Trạng thái (2026-12-09): R1–R3 xong**, kết quả ở `doc/risk_report.md`. Phần B: cả 4 lớp phủ đạt trên Train nhưng **trượt trên Validation** (biến động Validation thấp hơn $\sigma^\ast$ nên lớp phủ gần như không bật); không chỉnh lại theo 17.2, nên **R4 bỏ**. Phần A: đã có bảng ngưỡng cho `donchian_v21` và `sma_v21`. **R5 (mô phỏng cầu dao, 2026-12-09):** xong phần mô phỏng, xem `doc/r5_report.md` và module `src/crypto_bt/killswitch.py`. Khoa duyệt 2026-12-10: ngưỡng tầng 1 và 1b ở `doc/r5_report.md` mục 3, tầng 2 chặn mở mới và không bán, chốt hẳn sau tầng 1b và 3; mức sàn tầng 3 chốt ở v6; ngưỡng tính lại khi chọn chiến lược.

### 19.1 Tài liệu nói gì và mục tiêu

Tổng hợp tài liệu ở `reports/Rủi ro và lướt sóng crypto.md` (ghi chú nguồn ở `research_notes/Rủi ro và lướt sóng crypto/`). Ba điều quyết định thiết kế:

1. **Quản lý rủi ro đổi lợi nhuận lấy drawdown, không tạo ra lợi thế.** Volatility targeting chắc chắn chỉ ở chỗ cắt đuôi và giảm drawdown (Harvey et al. 2018, đọc toàn văn); chạy thời gian thực thì thua bản gốc ở 72/103 chiến lược cổ phiếu (Cederburg et al. 2020, đọc toàn văn), trừ momentum (9/9 cải thiện). Trên crypto, bài bình duyệt duy nhất thấy vol-scaling **không giảm rủi ro đuôi** (Grobys et al. 2025, chỉ đọc tóm tắt), và cơ chế giúp nó chạy trên cổ phiếu (biến động tăng khi giá giảm) yếu hoặc đảo ngược ở BTC.
2. **Cắt lỗ chỉ có ích khi lợi suất của chính chiến lược có quán tính** (Kaminski & Lo 2014, chỉ đọc tóm tắt). Chưa có nghiên cứu nghiêm túc nào về cắt lỗ trên spot long/flat coin lớn có tính phí.
3. **Ngưỡng cầu dao phải lấy từ bootstrap lợi suất của chính chiến lược**, không từ drawdown của một đường backtest, và công thức phân phối chuẩn của Bailey & López de Prado (2015) chỉ là cận dưới.

Vì vậy mục này có hai phần, và **không** phần nào được dùng để chọn chiến lược thắng theo Sharpe:

- **Phần A:** đặt ngưỡng cầu dao cho v5 (`PROJECT.md` mục 5) bằng số liệu.
- **Phần B:** đo cái giá của việc giảm drawdown bằng một số ít lớp phủ rủi ro **đăng ký trước**, áp lên tín hiệu đã khóa của v2.1.

Ràng buộc: không sửa code đang đóng băng cho Forward (mục 18.9). Code mới nằm ở file mới.

### 19.2 Số liệu đã đo (Train và Validation của v2; không dùng Holdout)

Chạy bằng `scripts/drawdown_calibration.py` (chỉ đọc; bootstrap dừng Politis–Romano, khối trung bình 20 ngày, 2000 lần, seed 42), danh mục 5 đồng, phí và trượt giá 1×. MDD = sụt tối đa từ đỉnh.

| Chiến lược | Tập | Sharpe | MDD thực | MDD 1 năm bootstrap (trung vị / 95% / 99%) | Ngày tệ nhất | Số ngày lỗ trên 5% mỗi năm | Tự tương quan lợi suất tuần (bậc 1) |
|---|---|---:|---:|---|---:|---:|---:|
| `bh` | Train | 1.16 | −78% | −55% / −79% / −87% | −41% | 31 | 0.15 |
| `bh` | Validation | 0.42 | −61% | −44% / −69% / −76% | −16% | 15 | 0.13 |
| `donchian_v21` | Train | 1.56 | −55% | −28% / −45% / −53% | −21% | 8.3 | 0.12 |
| `donchian_v21` | Validation | 0.66 | −34% | −26% / −43% / −49% | −10% | 3.2 | 0.37 |
| `sma_v21` | Train | 1.61 | −51% | −29% / −45% / −54% | −15% | 9.4 | 0.16 |
| `sma_v21` | Validation | 0.48 | −40% | −30% / −50% / −56% | −10% | 4.8 | 0.28 |
| `rsi_v21` | Train | 0.42 | −39% | −11% / −24% / −30% | −17% | 0.9 | 0.02 |
| `rsi_v21` | Validation | 0.62 | −8% | −7% / −14% / −17% | −5% | 0.4 | −0.07 |

Đọc bảng:

- **Công thức chuẩn quá dễ dãi với crypto.** Với `donchian_v21` trên Train, $(Z_{95}\sigma)^2/(4\mu)$ cho 22%, trong khi MDD thực là 55% và phân vị 95% bootstrap 1 năm là 45%. Đuôi dày và biến động cụm làm công thức chuẩn đánh giá thấp. Ngưỡng phải lấy từ bootstrap.
- **Ngưỡng 25% của `PROJECT.md` (tầng 1) chạm vào khoảng một nửa số năm** với hai luật xu hướng (trung vị MDD 1 năm 26–30%), tức là mức bình thường chứ không phải dấu hiệu hỏng.
- **Ngưỡng 40% (tầng 3)** nằm dưới phân vị 95% (43–50%): ngay cả khi chiến lược chạy đúng như backtest, mỗi năm có **hơn 5%** khả năng chạm ngưỡng.
- **Giới hạn lỗ ngày 5% (tầng 2)** sẽ bắn 3–9 lần mỗi năm với luật xu hướng.
- **Lợi suất tuần của hai luật xu hướng tự tương quan dương** (0.12–0.37; sai số chuẩn khoảng 0.055 trên Train và 0.09 trên Validation), còn `rsi_v21` thì không. Theo Kaminski & Lo, đây là điều kiện cần để cắt lỗ có thể có ích, nhưng một phần tương quan này đến từ việc vị thế bật tắt (chuỗi số 0), nên chỉ là chẩn đoán.
- Tự tương quan theo ngày nhỏ và lẫn dấu (trong khoảng ±0.1, riêng `rsi_v21` khoảng −0.25).

### 19.3 Phần A: ngưỡng cầu dao cho v5

Giữ cấu trúc 5 tầng của `PROJECT.md` mục 5.2, đổi cách đặt số. Ngưỡng tính theo **chiến lược sẽ chạy ở v5** (chưa biết), nên dưới đây là quy tắc, kèm con số minh họa cho `donchian_v21`:

| Tầng | Quy tắc đề xuất | Minh họa `donchian_v21` | Thay cho |
|---|---|---|---|
| 1. Cảnh báo | Sụt từ đỉnh vượt **trung vị** MDD 1 năm bootstrap: chỉ báo cho Khoa, **không** can thiệp | khoảng 27% | 25%, dừng mở vị thế mới |
| 1b. Dừng mở vị thế mới | Sụt từ đỉnh vượt **phân vị 95%** MDD 1 năm bootstrap | khoảng 45% | (chưa có) |
| 2. Lỗ ngày | Lỗ trong ngày vượt **phân vị 99.5%** của lỗ ngày lịch sử của chính chiến lược (khoảng 2 lần mỗi năm): dừng đến hết ngày UTC | tính khi chốt | 5% mỗi ngày |
| 3. Ngắt cứng | Vốn còn dưới **mức sàn Khoa chọn theo số tiền chấp nhận mất** (giữ ý của Khoa); nếu sàn này chặt hơn phân vị 99% MDD 1 năm thì ghi rõ "có thể bắn khi chiến lược vẫn bình thường" | phân vị 99% khoảng 50–53% | lỗ 40% vốn gốc |
| 4. Lỗi kỹ thuật | Không đổi | | |
| 5. Biến động cực đoan | Không đổi (vẫn tùy chọn) | | |

Quy tắc chung:

- Bootstrap trên lợi suất ngày của **đúng cấu hình sẽ chạy**, gộp Train và Validation, với chi phí **2×** để tính cả trượt giá lúc sập. Thời hạn 1 năm. Ghi seed, số lần lặp và commit.
- Công thức Bailey & López de Prado (MaxQL, TuW, ITuW với Sharpe đã co lại) **chỉ ghi vào báo cáo**, không dùng để ngắt. Với Sharpe 0.5 thì TuW ở mức 95% là khoảng 10.8 năm, nên nó không phân biệt được "hỏng" với "xui" trong vài tháng.
- Khi mô phỏng cầu dao trong backtest, lệnh thoát khớp ở **giá mở nến kế tiếp cộng trượt giá mức căng thẳng** (10 bp phí cộng 20 bp trượt mỗi chiều), vì độ sâu sổ lệnh có thể biến mất khi sập (ngày 10/10/2025 lệnh mua đáng kể nằm cách giá giữa 4–10%).
- Giữ nguyên các nguyên tắc ở `PROJECT.md` mục 5.3 (không tự bật lại, module riêng, có test).

### 19.4 Phần B: lớp phủ rủi ro đăng ký trước

**Tín hiệu gốc:** `donchian_v21` và `sma_v21` với tham số v2.1 đã khóa. Không chỉnh tham số tín hiệu. Không dùng `rsi_v21` (lợi suất không có quán tính, mức biến động đã thấp) và không dùng `ml_v3` (trượt m3).

**Lớp phủ** (chốt trước, không chỉnh sau khi thấy kết quả). Khi tín hiệu là 1, trọng số mục tiêu cho từng đồng là $w_t = \min(1, \sigma^\ast / \hat\sigma_t)$; khi tín hiệu là 0 thì $w_t = 0$.

| Mã | $\hat\sigma_t$ | Ghi chú |
|---|---|---|
| `VT` | Độ lệch chuẩn EWMA của lợi suất giờ, half-life 30 ngày (720 nến), năm hóa $\sqrt{24 \cdot 365}$ | Theo Harvey et al.: kết quả không nhạy với half-life |
| `DVT` | Như `VT` nhưng chỉ tính phần lợi suất âm (downside semideviation) | Né vấn đề biến động tăng theo chiều lên của BTC |

- $\sigma^\ast$ cho từng đồng = trung vị của $\hat\sigma_t$ trên **Train** của đồng đó (với `DVT` là trung vị của $\hat\sigma_t$ chiều giảm), tính một lần và ghi vào config trước khi chạy. Quy tắc này chỉ dùng dữ liệu Train và không nhìn kết quả chiến lược.
- $\hat\sigma_t$ chỉ dùng dữ liệu đến hết nến $t$. Quyết định ở $t$, khớp ở giá mở $t+1$ (như mục 7).
- **Dải không giao dịch:** chỉ cân lại khi $|w_{\text{mục tiêu}} - w_{\text{hiện tại}}| > 0.2$, cộng thêm lần vào và lần ra theo tín hiệu. Phí và trượt giá tính trên phần giá trị thay đổi.
- **Không có đòn bẩy:** $w \le 1$, tiền thừa nằm ở USDT, không có lãi.
- **Tổng N = 4** (2 tín hiệu × 2 lớp phủ). Cộng vào N toàn dự án cho DSR.

**Cắt lỗ:** không đưa vào lưới mặc định. Bảng 19.2 cho thấy điều kiện cần (tự tương quan tuần dương) có thể có, nhưng tín hiệu gốc đã có luật thoát (`n_exit` 336 giờ, dải 1%). Nếu Khoa muốn thêm thì là một lớp phủ `TS` = trailing stop 3 × ATR ngày (14 ngày) trên giá đóng nến giờ, vào lại theo tín hiệu gốc. N thành 6.

**Đánh giá:**

- Chỉ số chính là các chỉ số **rủi ro**: MDD, lỗ 30 ngày tệ nhất, CVaR 5% theo ngày, và MDD 1 năm bootstrap. Chỉ số phụ: Sharpe so với tín hiệu gốc và so với buy & hold cùng biến động, chi phí 1×/2×/3×, vòng quay vị thế, thời gian có vị thế.
- **"Đáng dùng làm lớp rủi ro"** nếu trên **cả Train lẫn Validation**: MDD giảm ít nhất 20% tương đối so với tín hiệu gốc, Sharpe giảm không quá 0.1, và lợi nhuận vẫn dương ở chi phí 2×. Không có tiêu chí "thắng".
- Validation đã bị nhìn (mục 8.1.1), nên kết quả Phần B là **chẩn đoán, không phải bằng chứng**. Không chạy Holdout.
- Theo luật dừng ở 17.2, ý tưởng mới chỉ được đánh giá thật trên dữ liệu Forward. Vì vậy có thêm tùy chọn: lớp phủ đạt yêu cầu được ghi vào một **registry Forward thứ hai** (`configs/forward_registry_risk.yaml`, thư mục `data/forward_risk/`, đồng hồ $T_0$ riêng, cùng lịch chạy mỗi giờ). Registry hiện tại không bị đụng tới.

**Code (toàn bộ ở file mới):**

- `engine_frac.py`: engine cho trọng số từ 0 đến 1.
- `risk.py`: các lớp phủ `VT`, `DVT` (và `TS` nếu được duyệt), và hàm ngưỡng cầu dao cho Phần A.
- Lệnh `risk-backtest` trong `cli.py`, viết thành hàm mới, không sửa hàm cũ.

**Test bắt buộc:**

- `engine_frac` cho kết quả **bằng hệt** `engine.run` khi trọng số chỉ là 0 hoặc 1.
- Không look-ahead: $\hat\sigma_t$ trên dữ liệu bị cắt cụt bằng trên dữ liệu đầy đủ.
- Dải không giao dịch đúng.
- Phí tính đúng trên phần thay đổi.
- Không có trọng số nào vượt 1.
- Toàn bộ test Forward hiện có vẫn qua.
- `scripts/forward_check.py` vẫn khớp sau khi thêm code.

### 19.5 Các bước làm

| Bước | Nội dung | Ai |
|---|---|---|
| R1 | Khoa duyệt 19.3, 19.4 và các quyết định 19.6 | Khoa |
| R2 | `engine_frac.py`, `risk.py`, `risk-backtest`, test (19.4) | AI viết code, Claude xem lại |
| R3 | Tính $\sigma^\ast$ trên Train, commit config, chạy Phần B trên Train và Validation, viết `doc/risk_report.md` | Claude (xong 2026-12-09, commit `81d68fc`) |
| R4 | Nếu Khoa đồng ý: registry Forward thứ hai và bắt đầu đồng hồ của nó | Khoa (bỏ: không lớp phủ nào đạt) |
| R5 | Bảng ngưỡng cầu dao cho chiến lược được chọn ở v5 (Phần A) và mô phỏng cầu dao | Claude tính, Khoa chốt số (mô phỏng xong 2026-12-09, `doc/r5_report.md`; chốt số và tính lại khi chọn chiến lược) |

### 19.6 Quyết định cần Khoa chốt

Khoa đã chọn mặc định ở cả 6 câu (2026-12-09). Thêm: tiêu chí "đáng dùng" (MDD −20% tương đối, Sharpe −0.1 tối đa, lãi ở phí 2×) và tham số lớp phủ ($\sigma^\ast$ theo từng đồng, half-life 30 ngày, dải 0.2) giữ như 19.4; code Phần B do Gemini viết, Claude xem lại.

| # | Câu hỏi | Mặc định đề xuất |
|---|---|---|
| 1 | Cách đặt ngưỡng cầu dao theo bootstrap như 19.3 (tầng 1 chỉ cảnh báo, thêm tầng 1b) | Có |
| 2 | Mức sàn tầng 3 theo số tiền chấp nhận mất | Khoa tự chọn khi đến v5 |
| 3 | Lưới Phần B: 2 tín hiệu × {`VT`, `DVT`}, N = 4 | Có |
| 4 | Thêm trailing stop `TS` (N = 6) | **Không** |
| 5 | Registry Forward thứ hai cho lớp phủ đạt yêu cầu | Có, nếu có lớp phủ đạt |
| 6 | Làm Phần B trước v4, hay v4 trước | Phần B trước (nhỏ, dùng lại dữ liệu nến giờ) |

## 20. Hướng dài hạn: hội đồng cố định và quy tắc thích nghi (thêm 2026-12-09, **định hướng, chưa duyệt chi tiết, chưa làm**)

Mục này ghi lại một ý Khoa nêu ngày 2026-12-09: hệ thống cuối cùng không chỉ là một chiến lược cho từng đồng, mà là một "hội đồng" nhiều cố vấn, có cỡ lệnh theo từng đồng, và tự cập nhật theo thời gian. Mục này chốt **nguyên tắc** để các phiên bản sau không phá cách kiểm chứng của mục 8 và 17.2. Nó không đổi gì ở v1 đến v6 và không thêm cấu hình nào vào N của DSR.

### 20.1 Ba tầng và hiện trạng

| Tầng | Câu hỏi | Hiện trạng (2026-12-09) |
|---|---|---|
| 1. Tín hiệu | Mỗi cố vấn nói gì về từng đồng? | Có: 4 cố vấn đã đăng ký ở Forward (`donchian_v21`, `sma_v21`, `rsi_v21`, `ml_v3`). Chưa có cố vấn nào đủ bằng chứng |
| 2. Cỡ lệnh | Mỗi đồng giữ bao nhiêu phần vốn? | Có công cụ: `engine_frac.py`. Lớp phủ biến động `VT`, `DVT` (mục 19) đạt trên Train nhưng **trượt trên Validation**, nên chưa có cách chia cỡ lệnh nào được duyệt |
| 3. Chọn cố vấn | Lúc này nghe ai, nghe bao nhiêu? | Chưa có. Đây là tầng rủi ro nhất (20.3) |

### 20.2 Hội đồng cố định (làm trước tầng 3)

- Mỗi cố vấn $k$ xuất ra trọng số mục tiêu $w_{k,c,t} \in [0, 1]$ cho đồng $c$ (cùng giao diện với `engine_frac.py`). Hội đồng tính $w_{c,t} = \sum_k \alpha_k \, w_{k,c,t}$ với $\alpha_k \ge 0$, $\sum_k \alpha_k = 1$, nên $w_{c,t} \le 1$ và **không có đòn bẩy**.
- $\alpha_k$ **cố định và đăng ký trước** (mặc định chia đều). Không học, không cập nhật theo kết quả.
- Chỉ cố vấn nào **đã có bằng chứng riêng** (qua cổng h1 đến h4 của 8.1.2 trên dữ liệu Forward) mới được vào hội đồng. Lý do: trung bình của các tín hiệu không có lợi thế vẫn không có lợi thế; hội đồng chỉ giảm dao động, không tạo ra edge.
- Cỡ lệnh theo từng đồng (tầng 2) chỉ được thêm khi có cách đặt tham số **đăng ký trước** và không lặp lại lỗi của mục 19: một mục tiêu biến động $\sigma^\ast$ cố định lấy từ Train không bật trên Validation vì biến động Validation thấp hơn hẳn (`doc/risk_report.md` mục 4.4).
- Mỗi cấu hình hội đồng là **một cấu hình đăng ký trước**: tính vào N, ghi trước khi chạy, và đánh giá thật chỉ trên dữ liệu Forward (luật dừng 17.2). Tiêu chí "đáng dùng" viết theo mẫu 8.1.2 và 19.4 **trước** khi chạy, và phải so với từng cố vấn riêng lẻ và với buy and hold cùng biến động.

### 20.3 Tự chọn cố vấn: hoãn

"Tháng này nghe cố vấn nào" tự nó là một chiến lược chọn chiến lược, và cần bằng chứng riêng. Lý do hoãn:

- Xếp hạng giữa các cố vấn **không bền**: tương quan hạng Train và Validation của `donchian` là +0.46, của `sma_cross` là −0.37 (`doc/v2_1_feedback.md`).
- Mỗi luật chọn thêm tham số (độ dài cửa sổ chấm điểm, cách chấm, cách chia trọng số) và thêm vào N. Dữ liệu hiện chỉ có vài chục lệnh độc lập mỗi cấu hình, nên rất dễ khớp nhiễu. Bài học v3: mô hình học nhãn xáo vẫn đạt Sharpe 0.48.
- Điều kiện để mở lại: ít nhất vài cố vấn đã có bằng chứng Forward; luật chọn là **một luật cố định đăng ký trước**; chỉ đánh giá trên Forward; phải thắng hội đồng cố định (20.2) chứ không chỉ thắng cố vấn đơn lẻ.

### 20.4 Quy tắc thích nghi theo thời gian

Thị trường đổi trạng thái, nên hệ thống được phép cập nhật, nhưng theo các quy tắc sau:

1. **Luật cập nhật đóng băng, chỉ tham số được di chuyển.** Cho phép: huấn luyện lại theo lịch cố định như 17.4 (đầu mỗi tháng, cửa sổ mở rộng, tối thiểu 12 tháng lịch sử, cách ly nhãn). Không cho phép khi đang chạy: đổi luật, đổi tập cố vấn, đổi ngưỡng bằng tay hay theo cảm nhận.
2. **Champion và challenger.** Bản đang chạy là champion. Bản cập nhật hoặc mô hình mới chạy bóng (ghi tín hiệu như Forward, không đặt lệnh). Chỉ thay champion khi challenger thỏa tiêu chí đăng ký trước trên dữ liệu thời gian thực **từ ngày đăng ký**, tối thiểu 3 tháng. Mỗi lần xét thay là một phép thử, ghi vào sổ N.
3. **Bằng chứng tính từ ngày đổi.** Bản mới không thừa hưởng bằng chứng của bản cũ; đồng hồ Forward của nó bắt đầu từ ngày đăng ký. Một thay đổi không đo được hiệu quả thì xem như bắt đầu lại từ đầu.
4. **Nhật ký thay đổi** ở `doc/adapt_log.md` (mẫu như `forward_log.md`): ngày, commit, lý do, tiêu chí đã đăng ký, kết quả.
5. **Cầu dao là báo động, không phải bộ tối ưu.** Khi vượt ngưỡng (mục 19.3) hệ thống dừng hoặc giảm vị thế và báo Khoa; **không** tự tối ưu lại ngay sau cú sốc (dễ khớp vào đúng cú sốc đó).
6. Trong thời gian Forward chạy, 18.9 (đóng băng code, không nâng cấp thư viện) vẫn áp dụng cho mọi cập nhật.

### 20.5 Thứ tự mức phức tạp

Mỗi mức chỉ mở khi mức trước đã có bằng chứng Forward, và không mức nào được dùng tiền thật nếu chưa qua paper trading (v5).

| Mức | Nội dung |
|---|---|
| 0 | Một chiến lược đứng yên, kèm cầu dao (v5 rồi v6) |
| 1 | Huấn luyện lại theo lịch cố định (chỉ cho mô hình ML, và chỉ khi nó qua cổng) |
| 2 | Hội đồng cố định (20.2) |
| 3 | Champion và challenger (20.4, điều 2) |
| 4 | Tự chọn cố vấn (20.3) |

Chi tiết từng mức (tiêu chí, N, bước làm) viết khi tới lúc làm, theo mẫu mục 17 đến 19, và cần Khoa duyệt riêng.

---

## 21. Thiết kế v4: nến 15 phút để đo và khớp lệnh, tín hiệu xu hướng nhiều cửa sổ (đề xuất 2026-12-09, **đã duyệt 2026-12-09** theo các mặc định ở 21.9)

> **Trạng thái (2026-12-09): B0–B3 xong**, kết quả ở `doc/v4_report.md`. Không cấu hình nào qua 21.6: `E0` và `E1` trượt q2 (Sharpe ngày Validation 0.50 và 0.54, thấp hơn `donchian_v21` 0.66), và `E1` trượt phán quyết so với `E0` (MDD chỉ giảm −0.4% trên Train và 11% trên Validation). Không chỉnh lại theo 17.2; **B4, B5a, B5 không làm**. N toàn dự án là 150. Kết quả đo khớp lệnh (21.5) giữ lại cho v5.

### 21.1 Vì sao đổi hướng so với mục 16

Mục 16 viết rằng v4 là "nến 15 phút với chiến lược thiết kế riêng cho khung ngắn". Tổng quan tài liệu (`reports/Rủi ro và lướt sóng crypto.md`) và kết quả của dự án đều chỉ theo hướng ngược lại:

- **Chưa có bằng chứng ngoài mẫu sau phí nào cho chiến lược trong ngày trên 5 đồng này.** Các nghiên cứu có tính phí đã đọc đều thấy lợi thế biến mất sau phí (Jaquart et al. 2021, chỉ đọc tóm tắt) hoặc không thắng buy & hold về Sharpe (Mroziewicz & Ślepaczuk 2026: EMA long/short trên nến 60 phút, một lần chia ngoài mẫu). Cohen (2023) thấy nến 60–120 phút tốt hơn 5–15 phút, nhưng mình chỉ đọc tóm tắt và không rõ bài có tính phí hay không.
- **Phí là bức tường.** Một vòng mua bán tốn khoảng 0.3%. Ở khung 15 phút, biên lợi nhuận mỗi lệnh thường nhỏ hơn mức này.
- **Nến nhỏ hơn không thêm lệnh độc lập** (mục 16, lý do đổi số hiệu 2026-12-07).
- Trong tài liệu đã đọc, ý tưởng **ít bị bác nhất** là ensemble Donchian nhiều cửa sổ có định cỡ theo biến động (Zarattini, Pagani & Barbon 2025), nhưng bằng chứng **yếu**: mình chỉ đọc tóm tắt; đây là preprint của nhóm tác giả có công ty bán chiến lược; kết quả là danh mục xoay vòng top 20 đồng, không phải 5 đồng long/flat; và không mô tả rõ phần ngoài mẫu. CTREND (Fieberg et al. 2025) là tín hiệu xu hướng theo mặt cắt giữa các đồng, chỉ cùng tinh thần "xu hướng, giao dịch thưa", không phải cùng phương pháp.

Vì vậy v4 đề xuất dùng nến 15 phút cho hai việc **đo và khớp lệnh**, còn tín hiệu vẫn ở tần suất thấp:

1. **Khớp lệnh thực tế hơn:** đo kết quả thay đổi thế nào khi lệnh khớp trễ 15–30 phút. Bot Forward chạy lúc phút thứ 10 của mỗi giờ, nên khớp đúng giá mở của giờ là quá lạc quan.
2. **Ước lượng biến động chính xác hơn** từ lợi suất 15 phút, dùng cho định cỡ vị thế.
3. **Một tín hiệu mới đăng ký trước:** ensemble Donchian nhiều cửa sổ, có và không có định cỡ theo biến động.

Ràng buộc: tuân thủ 18.9 (không sửa hành vi của code đóng băng, không nâng cấp thư viện). Code mới nằm ở file mới. Tuân thủ luật dừng 17.2: không chỉnh gì sau khi thấy Validation; đánh giá thật chỉ trên dữ liệu Forward.

### 21.2 Dữ liệu 15 phút

- Tải nến `15m` cho 5 đồng bằng hàm có sẵn `data.download_symbol(symbol, interval="15m")`. Gọi hàm cũ với tham số mới, không sửa code.
- Dữ liệu có từ 2017-08-17 (BTC, ETH), 2017-11-06 (BNB), 2018-05-04 (XRP), 2020-08-11 (SOL). Mỗi cặp có 10–33 khoảng trống, dài nhất 33.8 giờ (2018-02-08).
- Nến bị lấp giữ cờ `filled` như hiện tại. Khi tính biến động, lợi suất chạm nến bị lấp được coi là **thiếu**, không phải bằng 0 (cách tính EWMA khi thiếu: xem 21.4). Không khớp lệnh trên nến bị lấp, áp dụng cho **cả lệnh vào lẫn lệnh ra**: lệnh rơi vào nến bị lấp dời sang nến thật kế tiếp (chi tiết cho `L15`, `L30` ở 21.5).
- Kiểm tra trước khi dùng (`scripts/check_15m.py`), chỉ xét các giờ không có nến bị lấp: trên **toàn bộ** dữ liệu, giá đóng của nến 15 phút cuối mỗi giờ phải **bằng hệt** giá đóng nến 1 giờ và tổng khối lượng phải khớp; **từ 2018-01-01**, giá mở của nến 15 phút đầu giờ, giá cao nhất và thấp nhất cũng phải bằng hệt nến 1 giờ. Lệch là dừng.
- *(Sửa 2026-12-09, sau khi chạy B1.)* Lần kiểm tra đầu thấy 51 giờ lệch giá mở, cao, thấp: BTC 7, ETH 20, BNB 24, **tất cả trong năm 2017** (BTC, ETH đến tháng 10, BNB đến tháng 11). Ở cả 51 giờ, giá mở nến 15 phút đầu giờ bằng giá đóng giờ trước, còn nến 1 giờ ghi giá mở khác: đây là cách gộp dữ liệu cũ của Binance, không phải lỗi tải. Giá đóng và khối lượng khớp ở mọi giờ; SOL, XRP khớp hoàn toàn. Các giờ này không ảnh hưởng v4: $\hat\sigma$ dùng giá đóng, `L0` dùng giá mở nến 1 giờ, `L15`/`L30` dùng nến 15 phút thứ hai và thứ ba trong giờ.
- Số liệu B1 (tải 2026-12-09): khoảng trống BTC 33, ETH 33, BNB 32, SOL 10, XRP 26; dài nhất 33.5 giờ (2018-02-08) với BTC, ETH, BNB.
- Kích thước khoảng 300 nghìn nến mỗi đồng. Chỉ cần cho biến động và giá khớp lệnh; engine vẫn chạy trên lưới 1 giờ.

### 21.3 Chia dữ liệu

Giữ nguyên mốc của 8.1.1: Train đến 2023-12-31, Validation 2024-01-01 đến 2026-06-30, Holdout mềm 2026-07-01 đến 2026-12-04, sau đó là Forward.

- **v4 không chọn tham số trên dữ liệu.** Mọi tham số ở 21.4 chốt từ tài liệu, trước khi chạy. Vì vậy cả Train lẫn Validation đều chỉ là **chẩn đoán**. Train cũng đã bị nhìn ở v2 (cùng đường giá).
- Ghi chú trung thực: định cỡ thích nghi ở 21.4 được thiết kế **sau** khi đã biết từ mục 19 rằng biến động Validation thấp hơn Train. Đây là thông tin từ Validation, nên kết quả Validation của cấu hình `E1` càng không phải bằng chứng.
- **Holdout mềm** (chưa từng chạy ở khung giờ) chỉ chạy một lần cho mỗi cấu hình, chỉ cho cấu hình qua 21.6 (với `E1`: qua cả phán quyết `E1` so với `E0`), và chỉ khi Khoa quyết định (21.9). Chạy qua lệnh riêng có khóa (21.8, B4).

### 21.4 Tín hiệu và cấu hình (đăng ký trước, N = 2)

**Ensemble Donchian.** Dùng lại chiến lược `donchian` đang đóng băng, không sửa. Có $K = 6$ tín hiệu con trên nến 1 giờ. Tín hiệu con $k$ có cửa sổ vào $n_k$ ngày và cửa sổ ra $n_k/2$ ngày (đổi sang số nến giờ), dải 0:

| $k$ | 1 | 2 | 3 | 4 | 5 | 6 |
|---|---|---|---|---|---|---|
| $n_k$ (ngày) | 10 | 20 | 40 | 80 | 160 | 320 |

Các cửa sổ nhân đôi là **lựa chọn của dự án**, không lấy từ bài báo (tóm tắt của Zarattini et al. không nêu cửa sổ). Chốt trước, không thử trên dữ liệu. Tín hiệu con chưa đủ lịch sử cho cửa sổ của nó thì **bằng 0** (đứng ngoài), như `donchian` hiện tại khi cửa sổ còn NaN. Hệ quả: cửa sổ 320 ngày cần 7680 nến giờ, nên trên SOL (có dữ liệu từ 2020-08) $e$ không thể bằng 1 cho tới khoảng giữa 2021; đoạn đầu đó thực chất là ensemble ít cửa sổ hơn. Trọng số ensemble:

$$e_{c,t} = \frac{1}{K}\sum_{k=1}^{K} s_{k,c,t} \in \{0, \tfrac16, \dots, 1\}$$

**Hai cấu hình:**

| Mã | Trọng số mục tiêu | Ghi chú |
|---|---|---|
| `E0` | $w = e$ | Chỉ tín hiệu |
| `E1` | $w = e \cdot \min\!\big(1, \sigma^\ast_t / \hat\sigma_t\big)$ | Định cỡ theo biến động, mục tiêu **thích nghi** |

Cho `E1`:

- $\hat\sigma_t$ là độ lệch chuẩn EWMA của lợi suất **15 phút**, half-life 30 ngày (2880 nến 15 phút), năm hóa $\sqrt{4 \cdot 24 \cdot 365}$. Lấy giá trị tại nến 15 phút cuối của giờ $t$, nên chỉ dùng thông tin đến hết giờ $t$.
- **Cách tính khi thiếu lợi suất** (nến bị lấp, 21.2): EWMA của bình phương lợi suất theo pandas `ewm(halflife=2880, adjust=False, ignore_na=True, min_periods=2880)`. Với `ignore_na=True`, chỗ thiếu bị bỏ qua như thể không tồn tại: trọng số chỉ giảm dần theo **số lợi suất có thật**, không theo thời gian trôi qua. Chọn cách này vì khoảng trống ngắn (dài nhất 33.8 giờ so với half-life 30 ngày), và nó giữ $\hat\sigma$ không đổi qua khoảng trống thay vì kéo nó về 0. Trong khoảng trống, $\hat\sigma$ giữ giá trị cuối cùng có được. `min_periods` đếm số lợi suất có thật.
- $\sigma^\ast_t$ là **trung vị của $\hat\sigma$ trong 365 ngày trước** $t$ (cửa sổ trượt, nhân quả). Cần ít nhất 180 ngày giá trị $\hat\sigma$ **hợp lệ**, tức đếm sau 30 ngày khởi động riêng của EWMA; trước đó hệ số là 1.
- Đây là bài học trực tiếp từ mục 19: $\sigma^\ast$ cố định lấy từ Train không bao giờ bật khi thị trường dịu đi. Với $\sigma^\ast_t$ trượt, lớp phủ bật theo thị trường (đo được 26 đến 70% số giờ tùy đồng và giai đoạn, xem `doc/v4_report.md` mục 5.5).

Cả hai cấu hình:

- Chạy bằng `engine_frac.py`, không đòn bẩy ($w \le 1$).
- Dải không giao dịch 0.1: chỉ cân lại khi $|w_{\text{mục tiêu}} - w_{\text{hiện tại}}| > 0.1$. Mỗi bước ensemble là 1/6 ≈ 0.167, nên luôn được thực hiện. Vào và ra hẳn (về 0 hoặc từ 0) luôn được thực hiện.
- Tham số dùng chung cho 5 đồng; mỗi đồng chiếm 1/5 vốn như A9.

**N = 2.** N toàn dự án tăng từ 148 (136 của v2.1, 8 của v3, 4 của mục 19) lên 150. Báo DSR với cả N = 2 và N = 150.

**Không đưa vào:**
- Chiến lược giao dịch ở tần suất 15 phút: lý do ở 21.1.
- Cắt lỗ: 19.4 đã không đưa vào.
- `VT` với $\sigma^\ast$ cố định: đã trượt ở mục 19.

### 21.5 Khớp lệnh thực tế hơn (chẩn đoán, không tính vào N)

Hiện nay quyết định ở giá đóng của giờ $t$ và khớp ở **giá mở của giờ $t+1$**. Bot thật chạy lúc phút thứ 10, đặt lệnh khoảng phút 10–15. Đo độ nhạy bằng cách thay mảng giá khớp đưa vào engine (engine không đổi):

| Mã | Giá khớp |
|---|---|
| `L0` | Giá mở giờ $t+1$ (như hiện nay) |
| `L15` | Giá mở của nến 15 phút thứ hai trong giờ $t+1$ (trễ 15 phút) |
| `L30` | Giá mở của nến 15 phút thứ ba (trễ 30 phút) |

- **Nến mục tiêu bị lấp** (áp dụng cho cả lệnh vào lẫn lệnh ra): `L15`/`L30` dùng giá mở của nến 15 phút **thật đầu tiên không bị lấp**, tính từ vị trí mục tiêu trong giờ $t+1$. Nếu từ vị trí đó đến hết giờ $t+1$ đều bị lấp, lệnh khớp ở nến thật đầu tiên sau đó, như `L0`.
- Chạy cho `donchian_v21`, `sma_v21` (đóng băng), `E0` và `E1`, trên Train và Validation, ở phí 1× và 2×.
- Báo thay đổi của lợi nhuận, Sharpe và MDD so với `L0`. Báo thêm **trượt giá ngầm** trung bình mỗi lệnh, tức $|$giá khớp `L15` − giá mở giờ$| /$ giá mở giờ, tách riêng lệnh mua và lệnh bán. Con số này cho biết mức trượt giá 0.05% mỗi chiều đang giả định có đủ hay không.
- Đây là kiểm tra độ bền, không dùng để chọn cấu hình.

### 21.6 Tiêu chí "đáng đưa vào Forward"

Một cấu hình `E0` hoặc `E1` phải qua **tất cả** các điều kiện sau, trên danh mục, sau phí và trượt giá. q1, q4, q5 xét trên **cả Train và Validation**; q2, q3 chỉ xét trên Validation:

- **q1.** Qua cổng h1 đến h4 của 8.1.2.
- **q2.** Sharpe ngày không thấp hơn `donchian_v21` đóng băng, ở cả phí 1× và 2×. **Chỉ xét trên Validation**: `donchian_v21` được chọn là tốt nhất trên Train, nên so trên Train là bất lợi một cách không công bằng cho cấu hình mới. Train chỉ báo cáo.
- **q3.** Max drawdown không tệ hơn `donchian_v21` (chỉ xét trên Validation, cùng lý do).
- **q4.** Độ bền khớp lệnh: với `L15`, vẫn qua h1 và h3.
- **q5.** Số lần giao dịch (kể cả cân lại) không quá 60 mỗi đồng mỗi năm, như m5.

**Phán quyết riêng cho `E1`: lớp định cỡ có tác dụng không.** `E1` sinh ra để giảm rủi ro, nên ngoài q1 đến q5 còn so `E1` với `E0` theo mẫu 19.4, trên **cả Train và Validation**: MDD giảm ít nhất 20% tương đối, Sharpe ngày giảm không quá 0.1, và lợi nhuận dương ở phí 2×. Nếu `E1` không đạt phán quyết này thì **chỉ `E0`** được đi tiếp (Holdout mềm, Forward), kể cả khi `E1` qua q1 đến q5. Phán quyết này không đổi N.

Báo cáo thêm (không phải tiêu chí):
- số lệnh tách hai loại: **do mục tiêu đổi** (tín hiệu con bật tắt, hoặc $\sigma^\ast_t/\hat\sigma_t$ đổi) và **do trôi tỉ trọng** (dải 0.1 đo trên tỉ trọng thực `qty × giá / equity`, nên giá biến động cũng làm cân lại dù mục tiêu không đổi; vì vậy `E0` vẫn có lệnh do giá). q5 đếm cả hai loại; tách ra để biết phí đến từ đâu;
- so với buy & hold cùng biến động;
- MDD, CVaR, MDD 1 năm bootstrap;
- vòng quay, tỉ trọng trung bình, thời gian có vị thế;
- điểm chi phí hòa vốn;
- kết quả theo năm;
- DSR với N = 2 và N = 150; PBO trên 2 cấu hình là vô nghĩa nên không tính.

Qua 21.6 vẫn **không phải bằng chứng**: chỉ có nghĩa là đủ điều kiện để chạy Holdout mềm (nếu Khoa đồng ý) rồi vào Forward.

### 21.7 Kiểm thử phần mềm bổ sung

- **Khớp dữ liệu:** giá đóng nến 15 phút cuối giờ bằng giá đóng nến 1 giờ, giá mở nến 15 phút đầu giờ bằng giá mở nến 1 giờ (21.2), trên dữ liệu thật.
- **Không look-ahead:** cắt cụt dữ liệu sau $t$ thì $e_t$, $\hat\sigma_t$, $\sigma^\ast_t$ và $w_t$ không đổi. Kiểm ở nhiều điểm cắt, gồm ranh giới giờ (nến 15 phút thứ 1 và thứ 4 của một giờ).
- **Ensemble:** với $K = 1$, kết quả **bằng hệt** `donchian` đơn qua `engine.run`. Trọng số chỉ nhận các giá trị $j/6$.
- **Khởi động:** tín hiệu con chưa đủ lịch sử bằng 0; $\sigma^\ast_t$ cho hệ số 1 khi chưa có đủ 180 ngày $\hat\sigma$ hợp lệ (21.4).
- **Nến bị lấp:** lợi suất chạm nến bị lấp không vào $\hat\sigma$; trên một chuỗi nhỏ có chỗ thiếu, $\hat\sigma$ bằng đúng giá trị tính tay theo cách ở 21.4 (`ignore_na=True`). Lệnh vào và lệnh ra đều không khớp trên nến bị lấp.
- **`L0`** cho kết quả bằng hệt cách chạy hiện tại; `L15` và `L30` lấy đúng giá mở nến 15 phút, kể cả khi nến mục tiêu bị lấp (21.5) (kiểm tay trên dữ liệu nhỏ).
- **Rào dữ liệu:** `v4-backtest` từ chối `--split holdout` và `--split test` (argparse và `ValueError`, như `risk-backtest`).
- **Khóa Holdout:** lệnh chạy Holdout của v4 (21.8, B4) từ chối chạy lần hai cho cùng cấu hình.
- Toàn bộ test cũ qua, `scripts/forward_check.py` vẫn khớp, `git diff` không đụng file đóng băng.

### 21.8 Các bước làm

Mã bước dùng chữ **B** (bước của v4), như M (v3), F (Forward), R (mục 19), để không lẫn với tên phiên bản v1, v2, ...

| Bước | Nội dung | Ai |
|---|---|---|
| B0 | Khoa duyệt mục này và các câu 21.9 | Khoa |
| B1 | Tải nến 15 phút, chạy kiểm tra 21.2, báo số khoảng trống từng đồng | Claude |
| B2 | Code ở file mới (`v4.py`: ensemble, $\hat\sigma$ 15 phút, $\sigma^\ast_t$ trượt, mảng giá khớp `L*`; thêm lệnh `v4-backtest` vào `cli.py` bằng hàm mới, chỉ nhận `train` và `validation`), config `configs/v4.yaml`, test 21.7 | Gemini viết, Claude xem lại |
| B3 | Commit config đăng ký trước, rồi chạy Train và Validation, viết `doc/v4_report.md` | Claude |
| B4 | Nếu có cấu hình qua 21.6 và Khoa đồng ý: chạy Holdout mềm **qua một lệnh riêng có khóa** (`runs/holdout_lock.json`). Khóa theo tên cấu hình kèm khung `1h+15m`, và băm lát dữ liệu Holdout của **cả nến 1h lẫn nến 15 phút** theo từng đồng (như commit `4c2b1f7`). Mỗi cấu hình chỉ chạy **một lần**; `E0` và `E1` là hai cấu hình. Cổng h1 đến h4 | Khoa quyết, Claude chạy |
| B5a | Viết `forward_v4.py` ở **file mới**: dùng lại hàm của `forward.py` bằng import, không sửa nó (`forward.py` chỉ chạy một khung giờ và vị thế 0/1 qua `engine.run`, còn v4 cần trọng số từng phần và nến 15 phút). Nến lưu ở `data/forward_v4/`. Test: (a) mô phỏng Forward trên một đoạn lịch sử cắt tại thời điểm $T$ cho kết quả **bằng hệt** `v4-backtest` trên cùng đoạn; (b) không look-ahead; (c) `scripts/forward_check.py` và toàn bộ test Forward vẫn qua; (d) `git diff` không đụng file đóng băng | Gemini viết, Claude xem lại |
| B5 | Nếu vẫn qua Holdout mềm: registry Forward thứ hai (`configs/forward_registry_v4.yaml`, thư mục `data/forward_v4/`, đồng hồ $T_0$ riêng), chạy bằng `forward_v4.py` (B5a) trong cùng tác vụ mỗi giờ. Registry hiện tại không bị đụng tới | Khoa bắt đầu đồng hồ |

Nếu không cấu hình nào qua 21.6 thì v4 kết thúc bằng báo cáo "chưa có bằng chứng", vẫn giữ kết quả đo khớp lệnh (21.5) cho v5.

### 21.9 Quyết định cần Khoa chốt

| # | Câu hỏi | Mặc định đề xuất |
|---|---|---|
| 1 | Đổi hướng v4: dùng nến 15 phút để đo và khớp lệnh, tín hiệu vẫn tần suất thấp (thay cho "chiến lược khung ngắn" ở mục 16) | Có |
| 2 | Tín hiệu: ensemble Donchian 6 cửa sổ 10–320 ngày, cửa sổ ra bằng một nửa | Có |
| 3 | Lưới: `E0` (chỉ tín hiệu) và `E1` (định cỡ với $\sigma^\ast$ trượt 365 ngày), N = 2 | Có |
| 4 | Kiểm tra khớp trễ `L15`, `L30`, có q4 (vẫn qua h1, h3 khi trễ 15 phút) | Có |
| 5 | Tiêu chí 21.6 (q1 đến q5; so với `donchian_v21` chỉ trên Validation) | Giữ như trên; ngưỡng q5 sửa được **trước** khi chạy |
| 6 | Holdout mềm cho v4 | Chỉ khi có cấu hình qua 21.6, và Khoa quyết lúc đó |
| 7 | Registry Forward thứ hai cho v4 | Có, nếu qua Holdout mềm |
| 8 | Code do Gemini viết, Claude xem lại (như mục 19) | Có |

**Đã duyệt (2026-12-09):** Khoa chọn mặc định ở cả 8 câu.

---

## 22. Thiết kế v5: bot chạy trên Binance Testnet (đề xuất 2026-12-09, **đã duyệt 2026-12-10**)

> **Trạng thái (2026-12-10): T0 xong** (Khoa duyệt cả 10 câu 22.8, xem cuối mục). **T1 (code) xong 2026-12-10:** `src/crypto_bt/bot/`, cấu hình mẫu, 50 test (xem `doc/v5_log.md` mục 5); chưa tạo khóa, chưa chạy Testnet; **T1b đã tính xong 2026-12-10** (`doc/r5_report.md` mục 4.4), Khoa chốt 10,18% cho `donchian_v21`; bước kế tiếp là T2 (`dry-run` trên máy Khoa). Mã bước dùng chữ **T** (bước của v5), để không lẫn với B (v4), F (Forward), R (mục 19). Phần cầu dao đã có code và test: `src/crypto_bt/killswitch.py`, kết quả hiệu chỉnh ở `doc/r5_report.md`. **Sửa sau review (2026-12-10, xem `doc/v5_log.md`):** giới hạn cứng chỉ áp cho lệnh mua (22.3 điều 4), `dry-run` có sổ giả (điều 1), `clear-fault` tách khỏi `rearm` (điều 7), thêm điều 13 đến 15 và bước T1b (22.7).

### 22.1 Mục tiêu và ranh giới

- **Mục tiêu duy nhất của Testnet là kiểm "ống nước"**: từ tín hiệu đến lệnh trên sàn, đối soát với sàn, cầu dao, và khôi phục sau lỗi. **Không đo lợi nhuận.** Testnet không giống thị trường thật (giá khớp, độ sâu sổ lệnh, phí, độ trễ, số dư bị đặt lại), nên lãi hay lỗ trên Testnet **không** được dùng làm bằng chứng về chiến lược (luật 17.2 và mục 18 không đổi). Bằng chứng về chiến lược chỉ đến từ Forward.
- **Quyền hạn không đổi** (`PROJECT.md`): Claude không đặt lệnh, không giữ khóa, không bấm chạy. Khoa tự tạo khóa API (Testnet trước; về sau chỉ bật quyền trade, tắt rút tiền, giới hạn IP) và tự bật bot. Code do Gemini viết, Claude xem lại, như mục 19 và 21.
- **Chiến lược chạy thử** lấy từ registry đã đăng ký (18.2), mặc định `donchian_v21`. Chạy thử trên Testnet **không có nghĩa là chiến lược đó được chọn**; việc chọn chiến lược cho tiền thật (v6) tuân theo 18.2 và 22.6.
- Chiến lược tần suất thấp chỉ vào lệnh khoảng 5 lần mỗi đồng mỗi năm, nên chờ tín hiệu thật thì ống nước gần như không bao giờ được thử. Vì vậy có thêm **diễn tập** (22.5): lệnh nhỏ theo kịch bản, tách khỏi chiến lược.
- Sổ vốn: giữ nguyên giả định A8 và A9 (mỗi đồng một ngân sách độc lập, không tái cân bằng giữa các đồng). Trên sàn chỉ có một tài khoản, nên bot giữ **sổ ngân sách riêng cho từng đồng** và không để đồng này dùng tiền của đồng khác.

### 22.2 Kiến trúc (các module tách rời, toàn bộ ở file mới, không đụng file đóng băng 18.9)

| Module | Việc | Ghi chú |
|---|---|---|
| Nguồn tín hiệu | Tính trọng số mục tiêu của từng đồng từ nến giờ **đã đóng**, bằng đúng hàm đang chạy ở Forward (import, không sao chép) | Test: trọng số của bot bằng hệt tín hiệu Forward trên cùng dữ liệu |
| Bộ thi hành | Đổi trọng số mục tiêu thành lệnh: lượng cần mua hoặc bán so với số đang giữ, làm tròn theo bộ lọc của sàn (`LOT_SIZE`, `MIN_NOTIONAL`, bước giá); lệnh `MARKET` ở v5 | Lệnh dưới mức tối thiểu bị bỏ và ghi lại. Phí trả bằng đồng vừa mua làm số dư thấp hơn số đã đặt, nên khi bán phải dùng số dư thực tế rồi mới làm tròn (có "bụi" nhỏ còn lại) |
| Đối soát | Mỗi vòng, đọc số dư và lệnh mở từ sàn và so với trạng thái nội bộ, **trừ số dư khởi điểm** của từng tài sản (22.3 điều 13) | Lệch quá dung sai thì dừng (tầng 4) |
| Cầu dao | Dùng `crypto_bt.killswitch`, ngưỡng từ cấu hình (`doc/r5_report.md`) | Độc lập với chiến lược; đo trên vốn **của cả danh mục** (tổng các sổ ngân sách, theo giá của sàn đang đặt lệnh), đúng như mô phỏng R5; mỗi vòng bot đưa vào cầu dao mốc là **giờ mở của nến vừa đóng** và vốn tính theo **giá đóng của chính nến đó**, lấy từ chính sàn đặt lệnh (không dùng giá lúc chạy), để khớp với bản replay R5; trạng thái chốt được lưu bền |
| Kho trạng thái | Vị thế, nến cuối đã xử lý, lệnh đang chờ, trạng thái cầu dao (`to_dict`) | Ghi nguyên tử (ghi file tạm rồi đổi tên); khởi động lại luôn đọc từ đây |
| Nhật ký | JSON Lines, chỉ ghi thêm: mọi quyết định, lệnh, phản hồi của sàn, lỗi | Không bao giờ chứa khóa |
| Thông báo | Báo Khoa khi: cảnh báo, dừng, lỗi, cầu dao bắn, bot khởi động lại | Kênh do Khoa chọn (22.8) |

Chu kỳ: mỗi giờ, vài phút sau khi nến đóng (giống Forward). Bot đặt lệnh sau giá mở một chút chứ không đúng lúc mở, nên độ trễ và trượt giá thật **được đo** (22.4), đúng phần mà 21.5 đã thử ở `L15` và `L30`. Mỗi lần chỉ chạy một bản (khóa tiến trình).

### 22.3 Quy tắc an toàn bắt buộc

1. **Ba chế độ, mặc định không đặt lệnh:** `dry-run` (không gọi bất kỳ điểm ghi nào của sàn; bot giữ một **sổ giả** và khớp lệnh `MARKET` giả ở giá hiện tại của sàn lúc chạy, cộng trượt giá 5 bp và phí 10 bp mỗi chiều đúng như cấu hình backtest, theo đúng bộ lọc `LOT_SIZE` và `MIN_NOTIONAL` của sàn. Sổ giả thay cho số dư thật, nên cầu dao, giới hạn cứng và kiểm tra nhất quán nội bộ chạy y như `testnet`, và một tín hiệu chỉ sinh đúng một lệnh giả thay vì lặp lại mỗi giờ; đối soát với sàn được bỏ qua vì không có số dư thật; mọi lệnh giả được ghi nhật ký), `testnet`, `live`. Địa chỉ sàn gắn cứng theo chế độ trong cấu hình. `live` bị từ chối nếu thiếu cờ riêng và một file xác nhận do Khoa tạo; chế độ không được suy ra từ biến môi trường.
2. **Khóa API** đọc từ biến môi trường hoặc file nằm ngoài repo, không commit, không in ra nhật ký. Khóa Testnet và khóa thật là hai khóa khác nhau.
3. **Không lệnh trùng:** mã lệnh (`newClientOrderId`) do bot tự sinh từ (chiến lược, đồng, giờ mở nến, chiều) và ghi vào kho trạng thái **trước** khi gửi. Mã này **không tự chặn lệnh trùng**: theo tài liệu Binance, mã chỉ phải khác các lệnh **đang mở**, và một mã mà lệnh trước đã khớp xong vẫn được nhận lại; lệnh `MARKET` khớp gần như ngay, nên gửi lại cùng mã có thể tạo lệnh thứ hai. Vì vậy, trước mọi lần gửi lại (hết thời gian chờ, lỗi mạng, hoặc khởi động lại khi kho trạng thái còn lệnh đang chờ) bot **truy vấn trạng thái theo mã lệnh** và chỉ gửi lại khi sàn trả lời là không có lệnh đó; không bao giờ gửi lại mù. Truy vấn dùng `GET /api/v3/order` với `origClientOrderId`; Gemini đối chiếu tài liệu Binance trước khi viết (T1). **Thứ tự:** trước khi xét gửi lại, bot đối soát số dư với sàn (điều 9 và 13); lệch thì dừng và **không** gửi lại. Điều này cần khi Testnet bị đặt lại (điều 10): mọi lệnh cũ biến mất, nên hỏi theo mã sẽ nhận "không có lệnh này", và nếu không đối soát trước thì bot gửi lại một lệnh đã hết ý nghĩa.
4. **Giới hạn cứng độc lập chiến lược, chỉ áp cho lệnh mua.** Lệnh bán đã bị chặn bởi số đang giữ (điều 5), và lệnh bán hết của tầng 3 **không bao giờ** bị giới hạn nào chặn. Mỗi lệnh mua tối đa **1.05 lần sổ hiện tại** của đồng đó (sổ lớn lên khi có lãi, nên không cố định ở ngân sách ban đầu); tổng giá trị mua trong một ngày UTC tối đa **2 lần tổng vốn hiện tại** (hệ số nằm trong cấu hình; chiến lược chạy theo nến giờ nên một đồng có thể vào, ra rồi vào lại trong ngày, và 1 lần tổng vốn sẽ chốt bot vào một ngày hợp lệ). Mua vượt thì từ chối và báo lỗi chốt (tầng 4). Mục đích là bắt lỗi tính cỡ lệnh, không phải giới hạn chiến lược.
5. **Chỉ spot, long hoặc ngoài thị trường:** chỉ bán khi đang giữ, chỉ mua khi đủ USDT trong ngân sách của đồng đó; không vay, không đòn bẩy.
6. **Dữ liệu và đồng hồ:** nến cuối quá cũ, nến thiếu hoặc không liên tục, giá lệch quá ngưỡng so với giá sàn, hoặc đồng hồ máy lệch quá ngưỡng so với giờ máy chủ sàn thì **bỏ qua vòng này**: không giao dịch, ghi nhật ký. Đây là trạng thái tạm, **không chốt**: vòng sau dữ liệu ổn thì chạy lại bình thường, vì laptop ngủ hay mất mạng ngắn là chuyện thường. Bỏ qua liên tục quá ngưỡng (đề xuất 24 giờ) thì thành lỗi chốt (điều 7); thời gian máy tắt hay ngủ không tính (hai lần bỏ qua cách nhau quá 3 giờ, `downtime_alert_hours`, thì khoảng đó được trừ ra). Nguồn giá: tín hiệu luôn tính từ nến của sàn thật, như Forward; vốn cho cầu dao, làm tròn lệnh và phép so lệch giá dùng giá của chính sàn đang đặt lệnh. Ở `testnet`, độ lệch giữa giá Testnet và giá thật chỉ được ghi lại, không chặn giao dịch, vì Testnet là sàn giả lập riêng và tài liệu của nó không cam kết giá giống thị trường thật.
7. **Cầu dao chốt bền vững:** sau tầng 1b hoặc tầng 3 hoặc **lỗi chốt** tầng 4, khởi động lại **không** mở khóa. Lỗi chốt gồm: đối soát lệch, khóa API bị từ chối, lệnh mua vượt giới hạn cứng (điều 4), trạng thái lệnh vẫn không xác định sau khi truy vấn, bỏ qua vòng liên tục quá ngưỡng ở điều 6, phí trả bằng tài sản lạ (điều 14). Chỉ có hai lệnh bằng tay mở được, cả hai do Khoa gõ và được ghi vào nhật ký: `clear-fault` chỉ xóa lỗi tầng 4 và **giữ** đỉnh vốn cùng mọi chốt khác (dùng khi nguyên nhân là kỹ thuật như laptop tắt lâu hay mất mạng; đây là lệnh dùng thường xuyên); `rearm` đặt lại toàn bộ, gồm cả đỉnh vốn (chỉ dùng sau khi đã xem vì sao tầng 1b hoặc 3 bắn, hoặc sau `reset-books`; giữ đỉnh cũ thì tầng 1b bắn lại ngay vòng sau). Tầng 3 bán hết bằng lệnh `MARKET`; lệnh bán lỗi thì thử lại **mỗi vòng** và báo Khoa mỗi lần cho đến khi bán xong.
8. **Quy tắc tầng 2** theo quyết định R5 (22.8, câu 5): chặn mở vị thế mới và báo, không bán.
9. **Khởi động lại luôn an toàn:** đọc trạng thái, đối soát với sàn **trước** khi làm gì khác; lệch thì dừng chờ Khoa.
10. **Testnet bị đặt lại:** theo tài liệu Testnet, sàn được đặt lại về trạng thái trống khoảng **mỗi tháng một lần, không báo trước** (xóa mọi lệnh, cấp lại số dư). Khi đó đối soát lệch và bot dừng như mọi lệch khác. Khoa xác nhận đó là lần đặt lại, gõ lệnh `reset-books` (khởi tạo lại các sổ ngân sách và số dư khởi điểm theo điều 13, ghi vào nhật ký) rồi `rearm`. Lệnh `reset-books` bị từ chối ở chế độ `live`.
11. **Giới hạn tốc độ và cấm IP:** gặp mã 429 hoặc 418 thì dừng đặt lệnh và lùi dần.
12. Không có AI hay LLM trong vòng ra quyết định (như `PROJECT.md`).
13. **Số dư khởi điểm.** Tài khoản có thể giữ sẵn tài sản khác: tài liệu Testnet nói mỗi lần đặt lại người dùng nhận số dư mới của mọi tài sản, và tài khoản thật cũng có thể giữ sẵn. Khi khởi tạo sổ (lần đầu và lệnh `reset-books`), bot ghi **số dư khởi điểm** của từng tài sản. Mỗi sổ ngân sách bắt đầu từ ngân sách trong cấu hình (mặc định 1000 USDT mỗi đồng), **không** lấy toàn bộ số dư tài khoản. Đối soát so (số dư hiện tại trừ số dư khởi điểm) với sổ nội bộ. Khởi tạo thất bại nếu USDT khả dụng chưa đủ tổng ngân sách.
14. **Phí.** Mỗi lần khớp, bot ghi số phí thực tế và `commissionAsset` từ phản hồi của sàn, và ghi sổ bằng số thực tế, không tính lại. Nếu tài sản trả phí **không phải** đồng cơ sở hay đồng định giá của cặp vừa giao dịch (ví dụ phí trả bằng BNB khi giao dịch BTCUSDT) thì là **lỗi chốt**: nếu không, phí âm thầm trừ vào số BNB đang giữ (BNB là một trong 5 đồng) và sổ BNB lệch dần. Cách này bắt được mọi trường hợp, kể cả khi tính năng trả phí bằng BNB bị bật lại. Ngoài ra Khoa **tắt** tính năng trả phí bằng BNB ở tài khoản trước khi chạy Testnet (T3) và trước v6.
15. **Tầng 5** (biến động cực đoan) là tùy chọn trong `PROJECT.md` 5.2 và chưa có ngưỡng nên **không nằm trong v5**. **Giá Testnet** có thể nhảy khác thị trường thật; vì vốn cầu dao tính theo giá của sàn đặt lệnh (điều 6), sàn 60% ở Testnet có thể bắn oan. Khi đó Khoa xem nhật ký rồi `rearm`, và ghi vào báo cáo tháng.

### 22.4 Đo trong Testnet (để biết, không để chọn chiến lược)

Độ trễ từ lúc nến đóng đến lúc lệnh khớp; **trượt giá** (giá khớp so với giá mở giờ, theo chiều bất lợi), chỉ ghi lại: sổ lệnh Testnet là giả lập nên số này **không** dùng để so với giả định 5 bp hay với `L15`, `L30` ở 21.5 (phép so đó để dành cho v6); tỉ lệ lệnh bị từ chối hoặc bị bỏ vì dưới mức tối thiểu; số lần đối soát phát hiện lệch; số lần khởi động lại và kết quả khôi phục; phí thực tế ghi lại (Testnet có thể khác sàn thật).

### 22.5 Kiểm thử phần mềm (bắt buộc trước khi chạy Testnet)

Tách lớp sàn thành một giao diện; viết `FakeExchange` mô phỏng được: từ chối lệnh, hết thời gian chờ, khớp một phần, trùng mã lệnh, số dư lệch, mất mạng. Test bắt buộc:

- Gửi lại sau hết thời gian chờ không tạo lệnh trùng. `FakeExchange` phải làm đúng như Binance (nhận lại một mã mà lệnh trước đã khớp xong), để test bắt được lỗi gửi lại mù.
- Tiến trình bị dừng giữa lúc gửi lệnh và lúc ghi nhận, khởi động lại thì đối soát phục hồi đúng.
- Khớp một phần được xử lý; lệnh dưới `MIN_NOTIONAL` bị bỏ và ghi lại; số dư thực tế (đã trừ phí) được dùng khi bán.
- Số dư hoặc vị thế lệch với sổ nội bộ dẫn đến dừng.
- Dữ liệu cũ hoặc thiếu nến dẫn đến bỏ qua vòng, **không chốt**; bỏ qua liên tục quá ngưỡng thì thành lỗi chốt.
- Giả lập Testnet bị đặt lại (số dư đổi, lệnh biến mất) dẫn đến dừng; `reset-books` rồi `rearm` thì chạy tiếp; `reset-books` bị từ chối ở `live`.
- Testnet bị đặt lại khi kho trạng thái đang có lệnh chờ: bot đối soát số dư trước, dừng, và **không** gửi lại lệnh.
- Giới hạn cứng: bán vị thế đã lãi (giá trị lớn hơn ngân sách ban đầu) không bị chặn; mua vượt 1.05 lần sổ hiện tại bị từ chối và thành lỗi chốt; tổng mua trong ngày vượt hệ số thì từ chối; tầng 3 bán hết không bị giới hạn nào chặn, và bán lỗi thì thử lại ở vòng sau.
- Phí trả bằng tài sản không phải đồng cơ sở hay đồng định giá của cặp dẫn đến lỗi chốt; phí trả bằng đồng vừa nhận thì chạy bình thường và sổ ghi số phí thực tế.
- `dry-run` giữ sổ giả: một tín hiệu mua chỉ sinh một lệnh giả, giờ sau không lặp lại; sổ giả khớp đúng phí và trượt giá trong cấu hình.
- Số dư khởi điểm: tài khoản giữ sẵn tài sản khác (ví dụ 1 BTC có sẵn) không làm lệch đối soát; thiếu USDT khả dụng thì khởi tạo thất bại.
- Cầu dao: tầng 3 bán hết và vẫn dừng sau khi khởi động lại; lỗi tầng 4 chốt; chỉ `clear-fault` (xóa lỗi, giữ đỉnh vốn và các chốt khác) hoặc `rearm` (đặt lại tất cả) mới mở lại.
- `dry-run` không gọi điểm ghi nào của sàn (giả lập ném lỗi nếu bị gọi); `live` bị từ chối khi thiếu cờ và file xác nhận.
- Trọng số mục tiêu của bot bằng hệt tín hiệu Forward trên cùng dữ liệu (phát lại).
- Khóa API không xuất hiện trong nhật ký (quét văn bản).
- Toàn bộ test cũ qua; `scripts/forward_check.py` vẫn khớp; `git diff` không đụng file đóng băng.

**Diễn tập trên Testnet** (kịch bản có chủ đích, lệnh nhỏ): ngắt mạng giữa lúc đặt lệnh, dừng tiến trình giữa lúc đặt lệnh, khóa bị thu hồi hoặc IP sai, ngưỡng cầu dao đặt nhỏ để bắn thật, đồng hồ lệch.

### 22.6 Cổng chuyển bước (đề xuất, đăng ký trước, Khoa chốt số)

| Cổng | Điều kiện | Ghi chú |
|---|---|---|
| T-A: `dry-run` sang `testnet` | Mọi test 22.5 qua; `dry-run` chạy liên tục tối thiểu 14 ngày với trọng số bằng hệt Forward ở mọi nến; không vòng nào bị lỡ ngoài lúc máy tắt | Số 14 ngày là đề xuất |
| T-B: `testnet` sang tiền thật nhỏ (v6) | Testnet chạy liên tục tối thiểu 60 ngày (lúc máy tắt và các lần Testnet bị đặt lại không tính là gián đoạn, nhưng bot phải phát hiện và xử lý đúng theo 22.3); không lệnh trùng, không lệnh vượt giới hạn cứng; mọi lệch đối soát được phát hiện trong một vòng; đã làm đủ các diễn tập 22.5 và bot hành xử đúng; độ trễ trung vị dưới 60 giây | Số 60 ngày và 60 giây là đề xuất |
| T-C: chiến lược cho v6 | Tuân theo 18.2: một cấu hình đã qua cổng 8.1.2 **và** vượt buy and hold cùng độ biến động với khoảng tin cậy chặn dưới dương trên Forward | **Điều kiện này có thể không bao giờ thỏa**; khi đó dự án dừng ở v5 và đó là kết quả hợp lệ |
| v6 | Số tiền nạp là số tiền Khoa chấp nhận mất; mức sàn tầng 3 theo số đó (xem `doc/r5_report.md`); khóa chỉ bật quyền trade, tắt rút tiền, giới hạn IP; **Khoa tự bấm chạy**; trước v6 phải có quy trình đổi vốn ở `live` (nạp hoặc rút làm đối soát lệch, mà `reset-books` bị từ chối ở `live`; xem `doc/v5_log.md` mục 4) | Không có chuyển tự động |

Qua T-A và T-B chỉ nói rằng ống nước đáng tin, **không** nói chiến lược có lợi. T-C mới nói về chiến lược.

### 22.7 Các bước làm

| Bước | Nội dung | Ai |
|---|---|---|
| T0 | Khoa duyệt mục này và các câu 22.8 | Khoa (xong 2026-12-10) |
| T1 | Code (giao diện sàn, `FakeExchange`, bộ thi hành, đối soát, kho trạng thái, nhật ký, nối `killswitch`) ở file mới, cấu hình mẫu, test 22.5 | Gemini viết, Claude xem lại (xong 2026-12-10) |
| T1b (xong 2026-12-10, Khoa chốt 10,18%) | Hiệu chỉnh lại ngưỡng tầng 2 trên cùng cách đo với bot (lỗ chạy theo từng giờ so với vốn đầu ngày UTC, vốn theo giá đóng của nến), bằng `scripts/r5_killswitch_sim.py` mở rộng; ghi vào `doc/r5_report.md`; **xong trước T3**. Tầng 2 chỉ chặn mở mới nên rủi ro thấp | Claude tính, Khoa chốt số |
| T2 | Chạy `dry-run` trên máy của Khoa, đối chiếu trọng số với Forward | Khoa chạy |
| T3 | Khoa tạo khóa Testnet, đặt ngoài repo, tắt trả phí bằng BNB ở tài khoản (điều 14), bật chế độ `testnet` | Khoa |
| T4 | Diễn tập 22.5 và chạy liên tục; báo cáo hằng tháng `doc/testnet_report_YYYY-MM.md` (các số ở 22.4) | Khoa chạy, Claude xem lại |
| T5 | Xét cổng T-B và T-C | Khoa quyết |

### 22.8 Quyết định cần Khoa chốt

| # | Câu hỏi | Mặc định đề xuất |
|---|---|---|
| 1 | Testnet chỉ kiểm ống nước, không phải bằng chứng lợi nhuận | Có |
| 2 | Chiến lược chạy Testnet | `donchian_v21` (kèm diễn tập); không có nghĩa là được chọn cho v6 |
| 3 | Kênh thông báo (email, Telegram, ...) | Khoa chọn: **Telegram** |
| 4 | Chạy ở đâu | Laptop như Forward cho `dry-run` và Testnet (laptop ngủ thì lỡ vòng, bot coi là dữ liệu cũ và bỏ qua vòng, không chốt); cân nhắc máy luôn bật có IP cố định trước v6 |
| 5 | Tầng 2 (lỗ ngày) | Chặn mở vị thế mới và báo, **không bán** (R5: bán hết làm xấu đi); hiệu chỉnh lại ngưỡng trên cùng cách đo với bot |
| 6 | Mức sàn tầng 3 | Chốt khi tới v6, theo số tiền chấp nhận mất; `doc/r5_report.md` mục 4.2. Trong `dry-run` và Testnet dùng sàn 60% vốn |
| 7 | Giới hạn cứng giá trị mỗi lệnh và mỗi ngày | **Sửa 2026-12-10, chỉ áp cho lệnh mua:** mỗi lệnh tối đa 1.05 lần sổ hiện tại của đồng đó; tổng mua mỗi ngày tối đa 2 lần tổng vốn hiện tại (bản duyệt đầu là 1 lần; đổi thành 2 vì chiến lược chạy theo giờ có thể vào lại trong ngày; **Khoa chốt 2, 2026-12-10**); lệnh bán và bán hết của tầng 3 không bị giới hạn. Bản duyệt đầu ("bằng ngân sách một đồng", "bằng tổng vốn") sẽ chặn lệnh bán sau một vòng lãi |
| 8 | Loại lệnh ở v5 | `MARKET` (đơn giản); lệnh giới hạn để dành cho v6 nếu đo thấy trượt giá đáng kể |
| 9 | Các số ở cổng 22.6 (14 ngày, 60 ngày, 60 giây) và ngưỡng bỏ qua vòng liên tục ở 22.3 điều 6 (24 giờ) | Giữ như đề xuất |
| 10 | Code do Gemini viết, Claude xem lại | Có |

**Đã duyệt (2026-12-10):** Khoa chọn mặc định ở các câu 1, 2, 4, 5, 6, 8, 9, 10; câu 3 chọn Telegram; câu 6 thêm: dùng sàn 60% trong `dry-run` và Testnet; câu 7 chốt mỗi lệnh tối đa bằng ngân sách một đồng, mỗi ngày tối đa bằng tổng vốn. **Sửa sau review (2026-12-10):** câu 7 như dòng trên; thêm điều 13 đến 15 ở 22.3 và bước T1b; Khoa đồng ý các thay đổi và chốt hệ số 2 của giới hạn ngày (xem `doc/v5_log.md`).
