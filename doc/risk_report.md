# Báo cáo SPEC 19: quản lý rủi ro (2026-12-09)

Báo cáo này ghi lại toàn bộ việc làm theo SPEC 19, gồm hai phần: **Phần A** tính ngưỡng cầu dao (kill-switch), **Phần B** thử các lớp phủ rủi ro đăng ký trước. Tất cả là **chẩn đoán trên dữ liệu đã nhìn** (Train và Validation, mục 8.1.1), không phải bằng chứng. **Holdout không chạy.**

## 1. Kết luận ngắn

- **Phần B: không lớp phủ nào đạt.** Cả 4 cấu hình (2 tín hiệu × `VT`, `DVT`) đạt trên Train nhưng trượt trên Validation.
- Nguyên nhân đã đo được: biến động ở Validation thấp hơn hẳn $\sigma^\ast$ (lấy bằng trung vị trên Train), nên lớp phủ gần như không bật trên Validation. Lớp phủ không gây hại (Sharpe chênh trong khoảng ±0.02) nhưng cũng không giảm được sụt giảm.
- Theo luật dừng 17.2, **không chỉnh lại** $\sigma^\ast$ hay tham số nào sau khi thấy kết quả. Theo 19.6 câu 5, **không mở registry Forward thứ hai** (bước R4 bỏ).
- **Phần A:** đã có bảng ngưỡng cầu dao cho 2 chiến lược đang chạy Forward và 4 biến thể lớp phủ (mục 5). Số chốt cho v5 sẽ tính lại trên chiến lược được chọn ở v5 (bước R5). Mức sàn tầng 3 do Khoa chọn ở v5.
- Bài học cho v4: một mục tiêu biến động **cố định** lấy từ một giai đoạn không dùng được khi thị trường đổi trạng thái.

## 2. Quy trình và truy vết

| Bước | Việc | Kết quả |
|---|---|---|
| R1 | Khoa duyệt SPEC 19 với mọi mặc định ở 19.6 | commit `d5c9eef` (tài liệu, trước khi viết code) |
| R2 | Gemini viết `engine_frac.py`, `risk.py`, 3 lệnh CLI, `tests/test_risk.py`; Claude đọc toàn bộ | 1 vòng sửa (xem dưới) |
| R3a | Tính $\sigma^\ast$ trên Train bằng `python -m crypto_bt risk-sigma-targets`, điền vào `configs/risk_overlays.yaml` | bảng ở mục 3 |
| R3b | Commit code + config đã điền $\sigma^\ast$ **trước** mọi lần chạy Validation | commit `81d68fc`, đã push |
| R3c | Chạy Phần B trên Train và Validation, Phần A trên Train+Validation gộp | các thư mục `runs/` dưới đây |

**Lần chạy chính thức** (commit `81d68fc`, cây làm việc sạch, `dirty: false`; sha256 config rủi ro sau khi chuẩn hóa xuống dòng LF: `90128e3d7ae90f424d019b274460107caf160ded5f013c30523a7522f63c6ef6`):

- `runs/20261209T031325Z_risk_train/` (Phần B, Train)
- `runs/20261209T031348Z_risk_validation/` (Phần B, Validation)
- `runs/20261209T031407Z_risk_killswitch/` (Phần A, Train+Validation gộp, chi phí 2×)

Thư mục `runs/` không nằm trong git (`.gitignore`), nên các bảng dưới đây chép lại đầy đủ từ những thư mục đó. Chạy lại cùng lệnh ở commit `81d68fc` cho đúng các số này (bootstrap có seed cố định).

**Minh bạch:**

- Có **một lần chạy Train trước khi commit** (`runs/20261209T031128Z_risk_train/`, `dirty: true`), để kiểm tra code chạy được. Bảng tiêu chí của lần đó giống hệt lần chạy sạch (đã so bằng `diff`). Lần đó **không** đụng tới Validation.
- Lệnh `risk-killswitch` dùng dữ liệu Validation, nên cũng chỉ chạy sau commit `81d68fc`.
- Lỗi Gemini để lại: một test (`test_engine_frac_fractional_entry_and_costs`) so sánh số thực bằng dấu `==` sau một phép cộng trừ vòng (499.99999999999994 so với 500). Gemini sửa thành so sánh có dung sai và đọc giá trị giao dịch từ phí. Code engine không phải sửa.
- Kiểm tra sau khi thêm code: toàn bộ 161 test qua (150 test cũ + 11 test mới); `scripts/forward_check.py` chạy bình thường; `git diff` không đụng file nào trong danh sách đóng băng 18.9 (chỉ thêm file mới và thêm 3 lệnh mới vào `cli.py`).
- Test bắt buộc ở 19.4 đều có: `engine_frac` bằng hệt `engine.run` khi trọng số 0/1 (5 seed, có phí và trượt giá); không look-ahead của $\hat\sigma_t$ (cắt cụt trước, đúng và sau half-life); dải không giao dịch; phí tính trên phần thay đổi; trọng số không vượt 1; lệnh rủi ro từ chối `holdout` và `test`.

**Số phép thử (DSR):** Phần B thêm **N = 4** vào N toàn dự án.

## 3. Tham số đã đăng ký trước

Từ `configs/risk_overlays.yaml`:

- Tín hiệu gốc: `donchian_v21` (`n_entry` 720, `n_exit` 336, dải 0) và `sma_v21` (`fast` 24, `slow` 1200, dải 0.01), nến 1 giờ, 5 đồng, config gốc `configs/v2_1h.yaml`.
- Lớp phủ: $w_t = \min(1, \sigma^\ast / \hat\sigma_t)$ khi tín hiệu là 1. $\hat\sigma_t$ là độ lệch chuẩn EWMA của lợi suất giờ, half-life 720 nến (30 ngày), năm hóa $\sqrt{24 \cdot 365}$. `DVT` chỉ tính phần lợi suất âm. Trong giai đoạn khởi động (chưa đủ 720 nến) hệ số là 1.
- Dải không giao dịch 0.2; vào và ra theo tín hiệu luôn thực hiện. Không đòn bẩy.
- Tiêu chí (cả Train lẫn Validation): MDD giảm ít nhất 20% tương đối, Sharpe ngày giảm không quá 0.1, lợi nhuận dương ở chi phí 2×. MDD và Sharpe tính trên vốn danh mục theo giá đóng cửa ngày, Sharpe năm hóa $\sqrt{365}$.

$\sigma^\ast$ (biến động năm hóa, trung vị trên Train):

| Đồng | `VT` | `DVT` |
|---|---:|---:|
| BTCUSDT | 0.66552 | 0.468711 |
| ETHUSDT | 0.874616 | 0.623706 |
| BNBUSDT | 0.869035 | 0.616409 |
| SOLUSDT | 1.26941 | 0.861953 |
| XRPUSDT | 0.91492 | 0.635724 |

## 4. Phần B: kết quả

Quy ước dấu: MDD, lỗ 30 ngày tệ nhất, CVaR 5% và MDD bootstrap là số âm. "Tỉ trọng TB" là tỉ trọng nắm giữ trung bình theo thời gian (trung bình 5 đồng); "Thời gian có vị thế" là tỉ lệ thời gian tín hiệu bật. "Chi phí" là tổng phí cộng trượt giá, tính theo % vốn ban đầu. "Vượt B&H" là lợi suất vượt trội năm hóa so với buy & hold đã đưa về cùng biến động.

### 4.1 Train (chi phí 1×, kèm lợi nhuận ở 2× và 3×)

Buy & hold cùng giai đoạn: lợi nhuận 5738.35%, Sharpe ngày 1.16, MDD −78.33%.

| Cấu hình | LN 1× | LN 2× | LN 3× | Sharpe | Vượt B&H | MDD | 30 ngày tệ nhất | CVaR 5% | MDD 1 năm bootstrap (trung vị / 95% / 99%) | Tỉ trọng TB | Thời gian có vị thế | Vòng quay/năm | Chi phí | Số lần cân lại |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|
| donchian_v21 | 6800.87% | 6446.00% | 6112.96% | 1.56 | 20.45% | −55.00% | −37.60% | −5.86% | −28.02% / −44.39% / −53.37% | 33.45% | 33.45% | 7.80 | 137.06% | 0 |
| donchian_v21_VT | 3377.50% | 3214.37% | 3060.05% | 1.69 | 19.80% | −29.28% | −19.18% | −4.55% | −20.62% / −34.54% / −40.84% | 29.46% | 33.45% | 7.45 | 68.36% | 21 |
| donchian_v21_DVT | 3799.99% | 3603.77% | 3435.39% | 1.69 | 20.51% | −30.14% | −19.46% | −4.65% | −20.98% / −35.08% / −41.34% | 29.75% | 33.45% | 7.39 | 71.28% | 19 |
| sma_v21 | 8297.71% | 7490.64% | 6765.02% | 1.61 | 23.41% | −51.28% | −28.40% | −6.15% | −29.46% / −46.35% / −53.31% | 43.40% | 43.40% | 11.55 | 245.14% | 0 |
| sma_v21_VT | 4154.33% | 3799.80% | 3486.41% | 1.66 | 20.34% | −37.21% | −26.69% | −5.07% | −23.85% / −40.02% / −47.59% | 38.03% | 43.40% | 10.77 | 118.88% | 25 |
| sma_v21_DVT | 4945.77% | 4527.40% | 4145.01% | 1.68 | 21.95% | −36.35% | −26.80% | −5.17% | −23.92% / −40.24% / −47.61% | 38.41% | 43.40% | 10.77 | 136.05% | 24 |

Chi phí theo % vốn ban đầu thấp hơn ở bản có lớp phủ chủ yếu vì vốn tăng ít hơn (phí tính theo giá trị giao dịch, mà giá trị này tăng theo vốn).

### 4.2 Validation (chi phí 1×, kèm lợi nhuận ở 2× và 3×)

Buy & hold cùng giai đoạn: lợi nhuận 24.11%, Sharpe ngày 0.42, MDD −61.15%.

| Cấu hình | LN 1× | LN 2× | LN 3× | Sharpe | Vượt B&H | MDD | 30 ngày tệ nhất | CVaR 5% | MDD 1 năm bootstrap (trung vị / 95% / 99%) | Tỉ trọng TB | Thời gian có vị thế | Vòng quay/năm | Chi phí | Số lần cân lại |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|
| donchian_v21 | 50.69% | 45.71% | 40.90% | 0.66 | 7.31% | −33.75% | −14.33% | −3.71% | −25.81% / −42.44% / −49.34% | 34.88% | 34.88% | 8.90 | 5.26% | 0 |
| donchian_v21_VT | 45.93% | 41.10% | 36.44% | 0.64 | 6.27% | −33.52% | −14.33% | −3.47% | −24.78% / −41.12% / −47.84% | 34.30% | 34.88% | 8.90 | 5.13% | 2 |
| donchian_v21_DVT | 50.02% | 45.07% | 40.29% | 0.67 | 7.27% | −33.72% | −14.33% | −3.54% | −25.13% / −41.49% / −48.25% | 34.49% | 34.88% | 8.87 | 5.22% | 1 |
| sma_v21 | 34.44% | 26.83% | 19.65% | 0.48 | 2.24% | −40.12% | −19.14% | −4.45% | −29.90% / −48.26% / −54.84% | 49.39% | 49.39% | 14.89 | 7.66% | 0 |
| sma_v21_VT | 35.18% | 27.59% | 20.44% | 0.49 | 2.54% | −40.11% | −19.13% | −4.27% | −28.97% / −46.74% / −53.60% | 48.78% | 49.39% | 14.68 | 7.56% | 2 |
| sma_v21_DVT | 36.31% | 28.64% | 21.41% | 0.50 | 2.84% | −40.12% | −19.14% | −4.32% | −29.28% / −47.42% / −53.91% | 48.99% | 49.39% | 14.73 | 7.64% | 1 |

### 4.3 Tiêu chí

| Tín hiệu | Lớp phủ | Tập | MDD gốc → lớp phủ | MDD giảm tương đối | Sharpe gốc → lớp phủ | Sharpe giảm | LN ở 2× | Kết quả |
|---|---|---|---|---:|---|---:|---:|---|
| donchian_v21 | VT | Train | −55.00% → −29.28% | 46.77% | 1.56 → 1.69 | −0.13 | 3214.37% | Đạt |
| donchian_v21 | VT | Validation | −33.75% → −33.52% | 0.66% | 0.66 → 0.64 | 0.02 | 41.10% | **Trượt** |
| donchian_v21 | DVT | Train | −55.00% → −30.14% | 45.21% | 1.56 → 1.69 | −0.13 | 3603.77% | Đạt |
| donchian_v21 | DVT | Validation | −33.75% → −33.72% | 0.09% | 0.66 → 0.67 | −0.01 | 45.07% | **Trượt** |
| sma_v21 | VT | Train | −51.28% → −37.21% | 27.44% | 1.61 → 1.66 | −0.05 | 3799.80% | Đạt |
| sma_v21 | VT | Validation | −40.12% → −40.11% | 0.01% | 0.48 → 0.49 | −0.01 | 27.59% | **Trượt** |
| sma_v21 | DVT | Train | −51.28% → −36.35% | 29.12% | 1.61 → 1.68 | −0.07 | 4527.40% | Đạt |
| sma_v21 | DVT | Validation | −40.12% → −40.12% | 0.00% | 0.48 → 0.50 | −0.02 | 28.64% | **Trượt** |

Cả 4 trượt vì tiêu chí MDD trên Validation; hai tiêu chí còn lại đều đạt.

### 4.4 Vì sao trượt trên Validation

Lớp phủ chỉ giảm tỉ trọng khi $\hat\sigma_t > \sigma^\ast$. Tỉ lệ số giờ thỏa điều kiện này (đo bằng một script chỉ đọc, cùng config và dữ liệu):

| Đồng | `VT` Train | `VT` Validation | Trung vị $\hat\sigma$ Validation so với $\sigma^\ast$ (`VT`) | `DVT` Train | `DVT` Validation |
|---|---:|---:|---|---:|---:|
| BTCUSDT | 50% | 0% | 0.48 so với 0.67 | 50% | 0% |
| ETHUSDT | 50% | 2% | 0.66 so với 0.87 | 50% | 5% |
| BNBUSDT | 50% | 0% | 0.56 so với 0.87 | 50% | 0% |
| SOLUSDT | 50% | 0% | 0.82 so với 1.27 | 50% | 0% |
| XRPUSDT | 50% | 21% | 0.72 so với 0.91 | 50% | 21% |

Trên Train con số là 50% theo cách đặt (trung vị). Trên Validation biến động của cả 5 đồng thấp hơn hẳn, nên lớp phủ gần như không bật: cả giai đoạn chỉ có 1–2 lần cân lại, tỉ trọng trung bình gần như bằng bản gốc.

Cách đọc:

- Kết quả đẹp trên Train chủ yếu đến từ các đợt sập biến động cao (2018, 2022). Một mục tiêu đặt bằng trung vị Train bắt được những đợt đó **theo cách xây dựng**, nên kết quả Train một mình không nói được nhiều.
- Validation có drawdown (−34% đến −40%) nhưng xảy ra khi biến động không vượt mức Train. Lớp phủ dựa trên biến động không bắt được kiểu sụt giảm này.
- Kết quả khớp với tổng quan tài liệu (19.1): lợi ích của volatility targeting chủ yếu là cắt đuôi khi biến động bùng lên, và trên crypto bằng chứng yếu.
- Lựa chọn khác (ví dụ $\sigma^\ast$ cập nhật theo thời gian, hoặc lấy theo phân vị thấp hơn) là **ý tưởng mới** đặt ra sau khi đã thấy Validation. Theo 17.2, nếu muốn thử thì phải đăng ký trước và chỉ đánh giá thật trên dữ liệu Forward. Ý này để dành cho thiết kế v4, không thử lại ở đây.

## 5. Phần A: ngưỡng cầu dao

Theo 19.3: bootstrap dừng (Politis–Romano) trên lợi suất ngày của đúng cấu hình, **gộp Train và Validation** (3239 ngày), chi phí **2×** (phí 0.2% + trượt giá 0.1% mỗi chiều, tổng 30 bp mỗi chiều, bằng mức căng thẳng 10 bp phí + 20 bp trượt nêu ở 19.3), khối trung bình 20 ngày, 2000 đường dài 365 ngày, seed 42.

- **Cảnh báo** (tầng 1) = trung vị MDD 1 năm: chỉ báo cho Khoa, không can thiệp.
- **Dừng mở vị thế mới** (tầng 1b) = phân vị 95% MDD 1 năm.
- **Giới hạn lỗ ngày** (tầng 2) = $\max(0, -\text{quantile}(r, 0.005))$ trên toàn bộ ngày, tức khoảng 2 lần mỗi năm.
- Phân vị 99% để so với mức sàn tầng 3 mà Khoa chọn ở v5.
- Bailey–López de Prado (MaxQL 95%, TuW 95%) chỉ ghi vào báo cáo, không dùng để ngắt; tính với trung bình thô và với một nửa trung bình.

| Cấu hình | Số ngày | MDD thực | Cảnh báo | Dừng mở mới | Phân vị 99% | Lỗ ngày (99.5%) | BL MaxQL95 (thô / nửa) | BL TuW95 năm (thô / nửa) |
|---|---:|---:|---:|---:|---:|---:|---|---|
| **donchian_v21** | 3239 | −55.45% | **−27.95%** | **−46.78%** | −55.53% | **8.38%** | 25.90% / 51.81% | 1.80 / 7.21 |
| donchian_v21_VT | 3239 | −37.42% | −22.81% | −38.75% | −46.00% | 7.11% | 19.72% / 39.43% | 1.74 / 6.96 |
| donchian_v21_DVT | 3239 | −38.69% | −23.18% | −39.14% | −46.46% | 7.26% | 20.36% / 40.72% | 1.74 / 6.96 |
| **sma_v21** | 3239 | −52.20% | **−29.73%** | **−47.96%** | −56.11% | **9.00%** | 25.06% / 50.12% | 1.63 / 6.51 |
| sma_v21_VT | 3239 | −43.58% | −25.63% | −42.89% | −52.06% | 7.22% | 20.93% / 41.86% | 1.65 / 6.62 |
| sma_v21_DVT | 3239 | −44.03% | −25.90% | −43.15% | −52.31% | 7.53% | 21.28% / 42.57% | 1.61 / 6.46 |

Cách đọc:

- Với hai chiến lược đang chạy Forward, ngưỡng cảnh báo khoảng −28% đến −30%, dừng mở mới khoảng −47% đến −48%, lỗ ngày 8.4–9.0%. Các ngưỡng cũ trong `PROJECT.md` (25% / 5% mỗi ngày / 40%) sẽ bắn khi chiến lược vẫn chạy bình thường, như 19.2 đã dự đoán.
- MaxQL95 theo công thức chuẩn với trung bình thô (25–26%) thấp hơn nhiều so với MDD thực (−52% đến −55%): công thức chuẩn quá dễ dãi với crypto, đúng như 19.2.
- Các dòng `_VT` và `_DVT` có ngưỡng chặt hơn vì trên Train lớp phủ có giảm biến động, nhưng các lớp phủ này không đạt Phần B nên chỉ để tham khảo.
- Đây là số cho chiến lược hiện tại. Bước R5: tính lại khi v5 chọn chiến lược chạy tiền thật; Khoa chốt số và mức sàn tầng 3.

### 5.1 Cùng bảng tính riêng từng tập (chi phí 2×, để so)

| Cấu hình | Tập | Số ngày | Cảnh báo | Dừng mở mới | Phân vị 99% | Lỗ ngày (99.5%) |
|---|---|---:|---:|---:|---:|---:|
| donchian_v21 | Train | 2327 | −28.25% | −44.76% | −53.82% | 9.01% |
| donchian_v21 | Validation | 911 | −26.35% | −43.20% | −50.13% | 5.72% |
| sma_v21 | Train | 2327 | −29.74% | −46.84% | −53.93% | 9.55% |
| sma_v21 | Validation | 911 | −30.75% | −49.21% | −55.90% | 6.16% |
| donchian_v21_VT | Train | 2327 | −20.86% | −34.97% | −41.65% | 7.40% |
| donchian_v21_VT | Validation | 911 | −25.33% | −41.82% | −48.67% | 5.41% |
| donchian_v21_DVT | Train | 2327 | −21.18% | −35.58% | −41.69% | 7.59% |
| donchian_v21_DVT | Validation | 911 | −25.65% | −42.39% | −48.92% | 5.63% |
| sma_v21_VT | Train | 2327 | −24.22% | −40.63% | −48.51% | 7.53% |
| sma_v21_VT | Validation | 911 | −29.85% | −48.00% | −54.64% | 5.87% |
| sma_v21_DVT | Train | 2327 | −24.33% | −40.95% | −48.37% | 8.17% |
| sma_v21_DVT | Validation | 911 | −30.07% | −48.49% | −54.98% | 6.00% |

Ngưỡng MDD khá ổn định giữa hai tập (chênh vài điểm phần trăm); giới hạn lỗ ngày thì thấp hơn ở Validation vì giai đoạn này ít ngày sập mạnh. Đó là lý do 19.3 gộp hai tập.

## 6. Việc còn lại

- **R4 (registry Forward thứ hai):** bỏ, vì không lớp phủ nào đạt.
- **R5:** tính lại bảng Phần A cho chiến lược được chọn ở v5; Khoa chốt số và mức sàn tầng 3.
- Mô phỏng cầu dao ngay trong backtest (thoát ở giá mở nến kế tiếp với trượt giá căng thẳng, 19.3) **chưa làm**; Phần A ở đây chỉ tính ngưỡng. Việc này làm cùng R5.
- Code Phần B (`engine_frac.py`, `risk.py`) giữ lại trong repo để dùng cho v4 và v5.
