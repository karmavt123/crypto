# Báo cáo v4 (SPEC 21): nến 15 phút, khớp lệnh trễ, ensemble Donchian (2026-12-09)

Báo cáo này ghi lại toàn bộ việc làm theo SPEC 21, gồm các bước B0 đến B3. Mọi số là **chẩn đoán trên dữ liệu đã nhìn** (Train và Validation, mục 8.1.1), không phải bằng chứng. **Holdout không chạy.**

## 1. Kết luận ngắn

- **Không cấu hình nào đạt 21.6.** `E0` và `E1` đều qua q1, q3, q4, q5 nhưng **trượt q2**: Sharpe ngày trên Validation là 0.50 (`E0`) và 0.54 (`E1`), thấp hơn `donchian_v21` đóng băng (0.66) ở phí 1×. Ở phí 2× cũng vậy (0.45 và 0.50, so với 0.61).
- **`E1` không đạt phán quyết so với `E0`.** MDD ngày chỉ giảm −0.4% tương đối trên Train và 11.0% trên Validation, cần ít nhất 20% trên cả hai. Sharpe của `E1` lại cao hơn `E0` một chút trên cả hai tập (+0.16 và +0.04).
- Theo 21.8, v4 kết thúc với kết luận **"chưa có bằng chứng"**. Không chạy Holdout mềm (B4), không mở registry Forward thứ hai (B5a, B5). Theo luật dừng 17.2, **không chỉnh** cửa sổ, dải hay tham số $\sigma$ nào sau khi thấy kết quả. N toàn dự án giờ là **150**.
- **Kết quả đo khớp lệnh (21.5) dùng được cho v5 và cho Forward đang chạy.** Trễ 15 phút (`L15`) gần như không đổi kết quả của cả 4 chiến lược: lợi nhuận Validation lệch trong khoảng ±0.8 điểm phần trăm, Sharpe lệch tối đa 0.01. Trượt giá ngầm *có hướng* trung bình gần 0 (từ −5 đến +2 bps trên Validation). Riêng `donchian_v21` trên Train là **+15 bps**, cao hơn mức 5 bps mỗi chiều đang giả định (mục 6).
- Bài học: lớp định cỡ theo $\sigma^\ast_t$ trượt **có bật** (khác mục 19) nhưng cắt quá ít, trung bình 6–10% tỉ trọng khi đang có vị thế, nên không giảm được sụt giảm lớn (mục 5).

## 2. Quy trình và truy vết

| Bước | Việc | Kết quả |
|---|---|---|
| B0 | Khoa duyệt SPEC 21 với mọi mặc định ở 21.9 | commit `14db872` |
| B1 | Tải nến 15 phút, chạy `scripts/check_15m.py` (21.2) | Đạt. Sửa 21.2 cho 51 nến năm 2017 lệch open/high/low do cách Binance gộp nến (Khoa đồng ý) |
| B2 | Gemini viết `v4.py`, 2 lệnh CLI, `configs/v4.yaml`, `tests/test_v4.py`; Claude đọc toàn bộ, chạy test | 1 vòng sửa (một lát cắt sai trong file test). 172 test qua, không file đóng băng nào bị sửa |
| B3 | Commit code và config đăng ký trước, **rồi** chạy Train và Validation | commit `73bafb1`, rồi lần chạy dưới đây |

**Lần chạy chính thức:**

- Lệnh: `python -m crypto_bt v4-backtest --split both --config configs/v4.yaml`
- Commit `73bafb1`, cây làm việc sạch (`dirty: false`).
- sha256 `configs/v4.yaml` sau khi chuẩn hóa xuống dòng LF: `501dc59b911e6c4b7705a9222da8ca1ab9ecfb90ea9eaaad6cc0bdbd973e5719`.
- Thư mục: `runs/20261209T053108Z_v4_both/` (`v4.md`, `v4.json`).

Thư mục `runs/` không nằm trong git, nên các bảng dưới đây chép lại từ đó. Chạy lại cùng lệnh ở commit `73bafb1` sẽ ra đúng các số này (bootstrap seed 42, 2000 lần, khối trung bình 20 ngày).

**Kiểm tra chéo:** các số của `donchian_v21` và `sma_v21` ở `L0` **trùng khớp** với bảng của mục 19 (`doc/risk_report.md`), ví dụ `donchian_v21` Validation có lợi nhuận 50.69%, Sharpe 0.66, MDD −33.75%. Như vậy:
- luật "không khớp lệnh trên nến bị lấp" không làm đổi kết quả của hai chiến lược đóng băng;
- đường chạy mới (mảng giá khớp `exec_open`) cho kết quả giống hệt đường chạy cũ khi dùng `L0`.

Không có lệnh nào khớp trên nến bị lấp, ở mọi cấu hình, mọi độ trễ và cả hai tập.

## 3. Tham số đã đăng ký trước

| Mục | Giá trị |
|---|---|
| Config gốc | `configs/v2_1h.yaml` (5 đồng, nến 1 giờ, phí 0.1% + trượt giá 0.05% mỗi chiều, mỗi đồng 1/5 vốn) |
| Ensemble | Donchian $K = 6$, cửa sổ vào 10, 20, 40, 80, 160, 320 ngày, cửa sổ ra bằng một nửa, dải 0 |
| Dải không giao dịch | 0.1 |
| `E0` | $w = e$ |
| `E1` | $w = e \cdot \min(1, \sigma^\ast_t/\hat\sigma_t)$ |
| $\hat\sigma_t$ | EWMA bình phương lợi suất 15 phút, half-life 2880 nến, `ignore_na=True`, `min_periods=2880`, năm hóa $\sqrt{4\cdot24\cdot365}$, lấy ở nến 15 phút cuối của giờ $t$ |
| $\sigma^\ast_t$ | Trung vị trượt 365 ngày của $\hat\sigma$, cần ít nhất 180 ngày giá trị hợp lệ |
| Độ trễ | `L0`, `L15`, `L30` |
| So sánh | `donchian_v21` (720/336/0), `sma_v21` (24/1200/0.01), buy & hold |
| N | v4: 2; toàn dự án: 150 |

## 4. Tiêu chí 21.6

| Cấu hình | q1 cổng h1–h4 (Train và Val) | q2 Sharpe Val ≥ `donchian_v21` (1× và 2×) | q3 MDD Val không tệ hơn | q4 `L15` vẫn qua h1, h3 | q5 ≤ 60 lệnh/đồng/năm | Phán quyết `E1` so với `E0` | Đủ điều kiện |
|---|---|---|---|---|---|---|---|
| `E0` | Đạt | **Trượt** (0.50 < 0.66; 0.45 < 0.61) | Đạt (−29.00% so với −33.75%) | Đạt | Đạt (tối đa 41.3 Train, 49.6 Val) | — | **Không** |
| `E1` | Đạt | **Trượt** (0.54 < 0.66; 0.50 < 0.61) | Đạt (−25.83% so với −33.75%) | Đạt | Đạt (tối đa 41.6 Train, 48.4 Val) | **Trượt** | **Không** |

Ghi chú về q2: trên Train, Sharpe của `E0` (1.44) cũng thấp hơn `donchian_v21` (1.56). Theo 21.6, Train chỉ để báo cáo.

**Phán quyết `E1` so với `E0`** (mẫu 19.4: MDD giảm ít nhất 20% tương đối, Sharpe giảm không quá 0.1, lợi nhuận phí 2× dương, trên **cả** hai tập):

| Tập | MDD ngày `E0` → `E1` | MDD giảm tương đối | Sharpe ngày `E0` → `E1` | Sharpe giảm | Lợi nhuận `E1` ở 2× | Kết quả |
|---|---|---:|---|---:|---:|---|
| Train | −46.94% → −47.14% | −0.41% | 1.44 → 1.60 | −0.16 | 2172.56% | **Trượt** (MDD) |
| Validation | −29.00% → −25.83% | 10.95% | 0.50 → 0.54 | −0.04 | 29.50% | **Trượt** (MDD) |

**Mức nhiễu của khác biệt Sharpe (bổ sung, không đổi phán quyết).** q2 so Sharpe với `donchian_v21`, nhưng với cỡ mẫu này khác biệt Sharpe rất nhiễu. Bootstrap khối có ghép cặp (các ngày được lấy cùng nhau cho hai chiến lược; khối trung bình 20 ngày, 2000 lần, seed 42; `L0`, phí 1×; chạy lại bằng `python scripts/v4_diag.py --part A`):

| Tập | So sánh | Khác biệt Sharpe | Khoảng tin cậy 95% | $P(\text{khác biệt} > 0)$ |
|---|---|---:|---|---:|
| Validation (911 ngày) | `E0` − `donchian_v21` | −0.16 | [−0.75, +0.53] | 0.32 |
| Validation | `E1` − `donchian_v21` | −0.12 | [−0.72, +0.58] | 0.37 |
| Validation | `E1` − `E0` | +0.04 | [−0.13, +0.19] | 0.69 |
| Train (2327 ngày) | `E0` − `donchian_v21` | −0.12 | [−0.49, +0.21] | 0.25 |
| Train | `E1` − `donchian_v21` | +0.04 | [−0.35, +0.39] | 0.58 |
| Train | `E1` − `E0` | +0.16 | [−0.01, +0.31] | 0.97 |

Cách đọc đúng: **không có bằng chứng `E0` kém hơn `donchian_v21`, và cũng không có bằng chứng ngược lại.** Mọi khoảng tin cậy đều chứa 0 và rộng hơn ±0.3 (Validation hơn ±0.5), nên một ngưỡng "Sharpe ≥" ở q2 gần như là tung đồng xu ở cỡ mẫu này (nhất quán với SPA p = 0.76 ở v2.1). q2 là tiêu chí đã đăng ký trước nên phán quyết "không đủ điều kiện" giữ nguyên. Theo 17.2 cũng **không** dùng bảng này, kể cả dòng Train `E1` − `E0` (+0.16, $P$ = 0.97), để đổi tiêu chí hay chọn lại cấu hình.

## 5. Kết quả chi tiết

### 5.1 Train (2017-08 đến 2023-12, `L0`, phí 1×, kèm lợi nhuận ở 2× và 3×)

Buy & hold: lợi nhuận 5738.35%, Sharpe ngày 1.16, MDD ngày −78.33%, MDD giờ −80.55%.

| Cấu hình | LN 1× | LN 2× | LN 3× | Hòa vốn | Sharpe ngày | Vượt B&H cùng biến động (năm) | MDD ngày | MDD giờ | 30 ngày tệ nhất | CVaR 5% | MDD 1 năm bootstrap (trung vị / q95 / q99) | Tỉ trọng TB | Thời gian có vị thế | Vòng quay/năm | Phí (% vốn đầu) | DSR N=2 | DSR N=150 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|
| `E0` | 2588.94% | 2444.51% | 2308.83% | 76.39× | 1.44 | 11.88% | −46.94% | −47.08% | −30.31% | −5.02% | −24.65% / −42.86% / −50.39% | 32.93% | 64.98% | 7.55 | 66.64% | 0.999 | 0.841 |
| `E1` | 2292.45% | 2172.56% | 2059.63% | 76.51× | 1.60 | 15.46% | −47.14% | −47.29% | −21.54% | −4.26% | −21.83% / −36.37% / −43.92% | 30.64% | 64.98% | 7.25 | 54.23% | 1.000 | 0.916 |
| `donchian_v21` | 6800.87% | 6446.00% | 6112.96% | 113.03× | 1.56 | 20.45% | −55.00% | −57.18% | −37.60% | −5.86% | −28.02% / −44.39% / −53.37% | 33.45% | 33.45% | 7.80 | 137.06% | — | — |
| `sma_v21` | 8297.71% | 7490.64% | 6765.02% | 51.93× | 1.61 | 23.41% | −51.28% | −51.65% | −28.40% | −6.15% | −29.46% / −46.35% / −53.31% | 43.40% | 43.40% | 11.55 | 245.14% | — | — |

Cổng h1–h4 trên Train: cả 4 đều qua. Tỉ phần lãi của đồng lớn nhất: `E0` 48.35%, `E1` 55.82%, `donchian_v21` 57.51%, `sma_v21` 48.55%. Số lệnh khứ hồi: 137, 137, 115, 175.

### 5.2 Validation (2024-01 đến 2026-06, `L0`, phí 1×, kèm lợi nhuận ở 2× và 3×)

Buy & hold: lợi nhuận 24.11%, Sharpe ngày 0.42, MDD ngày −61.15%, MDD giờ −62.97%.

| Cấu hình | LN 1× | LN 2× | LN 3× | Hòa vốn | Sharpe ngày | Vượt B&H cùng biến động (năm) | MDD ngày | MDD giờ | 30 ngày tệ nhất | CVaR 5% | MDD 1 năm bootstrap (trung vị / q95 / q99) | Tỉ trọng TB | Thời gian có vị thế | Vòng quay/năm | Phí (% vốn đầu) | DSR N=2 | DSR N=150 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|
| `E0` | 33.53% | 29.22% | 25.05% | 9.83× | 0.50 | 2.42% | −29.00% | −29.67% | −16.95% | −3.84% | −25.99% / −43.28% / −49.40% | 42.78% | 83.07% | 8.63 | 4.60% | 0.604 | 0.030 |
| `E1` | 33.53% | 29.50% | 25.61% | 10.51× | 0.54 | 3.11% | −25.83% | −27.07% | −13.47% | −3.29% | −22.44% / −37.68% / −43.51% | 39.00% | 83.07% | 8.03 | 4.22% | 0.628 | 0.034 |
| `donchian_v21` | 50.69% | 45.71% | 40.90% | 13.25× | 0.66 | 7.31% | −33.75% | −34.21% | −14.33% | −3.71% | −25.81% / −42.44% / −49.34% | 34.88% | 34.88% | 8.90 | 5.26% | — | — |
| `sma_v21` | 34.44% | 26.83% | 19.65% | 6.09× | 0.48 | 2.24% | −40.12% | −40.63% | −19.14% | −4.45% | −29.90% / −48.26% / −54.84% | 49.39% | 49.39% | 14.89 | 7.66% | — | — |

Lợi nhuận 1× của `E0` và `E1` trên Validation trùng ở hai chữ số thập phân là tình cờ: 33.528% và 33.532%.

Cổng h1–h4 trên Validation: `E0`, `E1`, `sma_v21` qua. `donchian_v21` **trượt h4**: XRP chiếm 81.25% phần lãi. Điều này đã biết từ `doc/v2_report.md` và không ảnh hưởng tiêu chí của v4. Tỉ phần đồng lớn nhất: `E0` 45.65%, `E1` 38.78%. Số lệnh khứ hồi: 44, 44, 62, 100.

### 5.3 Số lệnh (q5) và nguồn gốc lệnh cân lại

q5 đếm lệnh bán cộng lệnh cân lại, theo từng đồng, chia cho số năm có dữ liệu của chính đồng đó.

| Tập | Cấu hình | Tối đa lệnh/đồng/năm | Đồng | Lệnh bán | Lệnh cân lại | do mục tiêu đổi | do trôi tỉ trọng |
|---|---|---:|---|---:|---:|---:|---:|
| Train | `E0` | 41.26 | BNB | 137 | 937 | 927 | 10 |
| Train | `E1` | 41.59 | BNB | 137 | 920 | 881 | 39 |
| Validation | `E0` | 49.63 | BNB | 44 | 522 | 522 | 0 |
| Validation | `E1` | 48.43 | BTC | 44 | 511 | 499 | 12 |
| Train / Val | `donchian_v21` | 4.59 / 6.00 | XRP / BTC | 115 / 62 | 0 | 0 | 0 |
| Train / Val | `sma_v21` | 6.88 / 9.61 | XRP / XRP | 175 / 100 | 0 | 0 | 0 |

Gần như mọi lệnh cân lại đến từ việc mục tiêu đổi, tức tín hiệu con bật tắt. Lệnh do trôi tỉ trọng chỉ chiếm 0–4%. Ensemble giao dịch nhiều gấp khoảng 8 lần `donchian_v21`, nhưng vẫn dưới ngưỡng 60. Trên Validation mức cao nhất là 49.6, khá sát ngưỡng.

### 5.4 Theo năm (`L0`, phí 1×, MDD giờ trong năm)

| Năm | `E0` | `E1` | `donchian_v21` | `sma_v21` |
|---|---|---|---|---|
| 2017 | 42.94% (−15.15%) | 42.94% (−15.15%) | 74.13% (−29.09%) | 62.29% (−23.80%) |
| 2018 | −3.15% (−26.17%) | −3.15% (−26.15%) | −9.82% (−52.26%) | −23.33% (−46.43%) |
| 2019 | 39.65% (−30.54%) | 43.40% (−28.99%) | 64.70% (−25.10%) | 82.00% (−32.94%) |
| 2020 | 98.46% (−21.83%) | 99.37% (−21.84%) | 132.62% (−22.31%) | 170.22% (−31.09%) |
| 2021 | 469.83% (−40.10%) | 357.49% (−28.68%) | 567.58% (−33.62%) | 704.68% (−33.32%) |
| 2022 | −28.30% (−29.71%) | −28.27% (−29.61%) | −5.93% (−23.42%) | −16.81% (−31.26%) |
| 2023 | 71.53% (−18.35%) | 84.21% (−18.35%) | 82.65% (−29.62%) | 104.99% (−15.87%) |
| 2024 | 60.37% (−26.85%) | 54.64% (−23.41%) | 58.38% (−31.01%) | 42.34% (−40.63%) |
| 2025 | −5.93% (−25.81%) | −2.63% (−20.05%) | 27.61% (−18.95%) | 16.28% (−23.81%) |
| 2026 (đến 06) | −11.49% (−15.54%) | −11.32% (−15.19%) | −25.44% (−28.30%) | −18.78% (−23.82%) |

Ensemble thua `donchian_v21` chủ yếu ở các năm đi ngang hoặc giảm có nhịp hồi: 2022 (−28% so với −6%, 48 lệnh khứ hồi so với 19) và 2025 (−6% so với +28%). Các cửa sổ ngắn (10 và 20 ngày) bị giật qua lại. Bù lại, ensemble giữ sụt giảm trong năm thấp hơn ở 2018, 2023, 2024 và 2026.

### 5.5 Vì sao `E1` không giảm được sụt giảm

Đo lại trên chính dữ liệu đã dùng (script chẩn đoán, không đổi kết quả):

| Tập | Đồng | Giờ có đủ $\hat\sigma$ và $\sigma^\ast_t$ | Lớp phủ bật ($\hat\sigma > \sigma^\ast_t$) | Bật khi đang có vị thế | Hệ số trung bình khi có vị thế |
|---|---|---:|---:|---:|---:|
| Train | BTC | 91% | 30% | 33% | 0.934 |
| Train | ETH | 91% | 32% | 35% | 0.940 |
| Train | BNB | 91% | 26% | 31% | 0.936 |
| Train | SOL | 83% | 26% | 23% | 0.977 |
| Train | XRP | 90% | 27% | 31% | 0.908 |
| Validation | BTC | 100% | 63% | 62% | 0.928 |
| Validation | ETH | 100% | 70% | 68% | 0.908 |
| Validation | BNB | 100% | 54% | 55% | 0.914 |
| Validation | SOL | 100% | 37% | 34% | 0.964 |
| Validation | XRP | 100% | 40% | 43% | 0.900 |

- Khác mục 19, lớp phủ **có bật** trên Validation (34–68% số giờ có vị thế), vì $\sigma^\ast_t$ trượt theo thị trường.
- Nhưng khi bật, nó chỉ cắt khoảng 6–10% tỉ trọng. $\hat\sigma$ với half-life 30 ngày đổi chậm và thường chỉ cao hơn trung vị 365 ngày một chút.
- Các đợt sụt lớn nhất (Train −47%) xảy ra khi biến động **không** cao bất thường so với năm trước, nên lớp phủ gần như không giúp.
- SPEC 21.4 dự đoán lớp phủ bật "khoảng một nửa thời gian ở mọi giai đoạn". Thực tế là 26–32% trên Train và 37–70% trên Validation. Dự đoán sai về mức độ nhưng đúng về hướng.
- `E1` vẫn cải thiện các số đuôi trên cả hai tập (30 ngày tệ nhất, CVaR, MDD 1 năm bootstrap) và Sharpe. Có điều tiêu chí đã chốt là MDD toàn kỳ, và theo 17.2 không đổi tiêu chí sau khi thấy kết quả.

## 6. Độ nhạy khớp lệnh (21.5)

### 6.1 Thay đổi so với `L0`

| Tập | Cấu hình | LN 1× `L0` / `L15` / `L30` | Sharpe ngày `L0` / `L15` / `L30` | MDD ngày `L0` / `L15` / `L30` | `L15` qua h1, h3 |
|---|---|---|---|---|---|
| Train | `E0` | 2588.94% / 2577.12% / 2856.28% | 1.44 / 1.44 / 1.47 | −46.94% / −47.81% / −47.65% | Có |
| Train | `E1` | 2292.45% / 2297.22% / 2345.28% | 1.60 / 1.60 / 1.61 | −47.14% / −47.91% / −47.69% | Có |
| Train | `donchian_v21` | 6800.87% / 6283.70% / 6644.66% | 1.56 / 1.54 / 1.56 | −55.00% / −54.53% / −54.41% | Có |
| Train | `sma_v21` | 8297.71% / 8139.61% / 8760.14% | 1.61 / 1.61 / 1.63 | −51.28% / −51.35% / −50.83% | Có |
| Validation | `E0` | 33.53% / 33.69% / 32.71% | 0.50 / 0.50 / 0.49 | −29.00% / −29.30% / −29.48% | Có |
| Validation | `E1` | 33.53% / 32.82% / 32.67% | 0.54 / 0.53 / 0.53 | −25.83% / −26.18% / −26.45% | Có |
| Validation | `donchian_v21` | 50.69% / 51.27% / 57.45% | 0.66 / 0.67 / 0.72 | −33.75% / −34.37% / −33.52% | Có |
| Validation | `sma_v21` | 34.44% / 35.22% / 38.69% | 0.48 / 0.49 / 0.52 | −40.12% / −40.21% / −39.72% | Có |

Lợi nhuận Train tính gộp qua 6 năm nên chênh lệch điểm phần trăm trông lớn, nhưng Sharpe chỉ lệch tối đa 0.03. Không có hướng nhất quán: trễ 30 phút đôi khi còn tốt hơn `L0`. Đó là nhiễu của giá trong 15–30 phút, không phải chi phí có hệ thống.

### 6.2 Trượt giá ngầm (giá khớp trễ so với giá mở giờ, chưa tính trượt giá cộng thêm)

"Có hướng" dương nghĩa là bất lợi: mua cao hơn hoặc bán thấp hơn giá mở giờ. Lệnh cân lại được tính theo chiều thực tế.

| Tập | Cấu hình | Độ trễ | Số lệnh mua / bán | Trung bình tuyệt đối mua / bán | Có hướng mua / bán | Có hướng chung |
|---|---|---|---|---|---|---:|
| Train | `E0` | `L15` | 609 / 615 | 70.9 / 80.3 bps | −4.1 / +1.5 bps | −1.3 bps |
| Train | `E1` | `L15` | 591 / 614 | 69.4 / 82.7 bps | −1.9 / −8.0 bps | −5.0 bps |
| Train | `donchian_v21` | `L15` | 119 / 115 | 69.5 / 93.0 bps | **+17.6 / +12.8 bps** | **+15.2 bps** |
| Train | `sma_v21` | `L15` | 180 / 175 | 51.8 / 40.2 bps | −3.1 / +5.1 bps | +0.9 bps |
| Validation | `E0` | `L15` | 290 / 321 | 37.7 / 55.5 bps | −1.1 / +2.6 bps | +0.8 bps |
| Validation | `E1` | `L15` | 283 / 315 | 36.9 / 56.4 bps | −1.0 / −6.1 bps | −3.7 bps |
| Validation | `donchian_v21` | `L15` | 62 / 62 | 33.5 / 52.0 bps | −1.9 / −6.5 bps | −4.2 bps |
| Validation | `sma_v21` | `L15` | 100 / 100 | 24.7 / 27.3 bps | −1.3 / −1.0 bps | −1.2 bps |

Số `L30` có trong `runs/20261209T053108Z_v4_both/v4.md`. Có hướng chung nằm trong khoảng −18 đến +3 bps.

Đọc bảng:
- Giá đi trong 15 phút trung bình khoảng 25–95 bps theo trị tuyệt đối, nhưng **không lệch về phía bất lợi** một cách nhất quán. Mức trượt giá 5 bps mỗi chiều đang giả định không bị bác bỏ bởi việc trễ 15 phút.
- Ngoại lệ đáng chú ý là `donchian_v21` trên Train: +15.2 bps mỗi lệnh, cả mua (+17.6) lẫn bán (+12.8) đều bất lợi. Đây là chiến lược đang chạy Forward. Nhưng độ chắc chắn thấp: 234 lệnh, độ lệch chuẩn khoảng 142 bps, sai số chuẩn **9.3 bps**, nên +15.2 bps chỉ cách 0 khoảng **1.6 sai số chuẩn**. Bootstrap theo tháng (các lệnh cùng tháng của 5 đồng đi cùng nhau) cho khoảng tin cậy 95% **[−4.2, +36.5] bps, chứa 0**. Trên Validation con số là −4.2 bps, khoảng [−15.5, +8.9].
- So với cả họ: trong 51 cấu hình Donchian của lưới v2.1 (đều có ít nhất 30 lệnh), trung vị trượt giá có hướng ở `L15` là −1.4 bps trên Train (37% cấu hình bất lợi) và −5.4 bps trên Validation (18% bất lợi); `donchian_v21` đứng thứ 6/51 về mức bất lợi trên Train và 19/51 trên Validation. Vậy không có bằng chứng cho một lệch bất lợi có hệ thống của lệnh Donchian. Cách giải thích "giá phá đỉnh thì thường đi tiếp vài phút đầu giờ" không được dữ liệu của cả họ ủng hộ (nếu đúng, cả họ phải lệch về phía bất lợi) nên bỏ. Giả thuyết còn lại, **chưa kiểm**: `donchian_v21` được chọn vì tốt nhất trên Train ở `L0`, nên phần "may" ở `L0` bị lấy lại ở `L15`; hoặc đơn giản là nhiễu. Cần theo dõi bằng giá khớp thật khi có tiền thật (v5), không kết luận được từ đây. Số liệu chạy lại bằng `python scripts/v4_diag.py --part B`.
- Tác động lên toàn kỳ nhỏ vì `donchian_v21` ít giao dịch (khoảng 5 lệnh mỗi đồng mỗi năm): Sharpe Train giảm 0.02.

## 7. Việc còn lại

- v4 dừng ở B3. B4, B5a, B5 không làm vì không cấu hình nào qua 21.6.
- Forward đang chạy không bị đụng tới (`scripts/forward_check.py` vẫn khớp sau commit `73bafb1`).
- Mang sang v5: số đo khớp lệnh ở mục 6, đặc biệt trượt giá ngầm của `donchian_v21` ở `L15`; dữ liệu 15 phút và `scripts/check_15m.py`; code `v4.py` (ensemble, $\hat\sigma$ 15 phút, mảng giá khớp) để tái sử dụng.
- Không tính PBO (2 cấu hình, 21.6).
