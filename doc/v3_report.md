# v3 Report — Mô hình ML với walk-forward (nến 1 giờ)

> Ngày: 2026-12-07 · Phạm vi: v3 theo `SPEC.md` mục 17 (đã duyệt 2026-12-07) · Code: commit `41a7572` (phần 1), `4e2a975` (phần 2) · Run trên commit sạch `4e2a975`
> Cách làm: Claude lập kế hoạch và review. Gemini (Antigravity CLI `agy`) góp ý kế hoạch (12 điểm, nhận gần hết) và viết code thành hai phần. Claude đọc toàn bộ diff, sửa một lỗi dùng bộ nhớ, chạy test và chạy với dữ liệu thật.

---

## 1. Trạng thái hiện tại và những việc đã làm

**Trạng thái:**
- Đã xong code v3 (SPEC 17.8, bước M1 đến M4) và chạy bước M5: chọn cấu hình bằng walk-forward trong Train, chạy đối chứng, kiểm chứng trên Validation.
- **Kết luận: cấu hình ML được chọn không qua tiêu chí 17.6** (trượt m3, đối chứng xáo nhãn). Theo luật dừng ở 17.2, v3 kết thúc ở "chưa có bằng chứng".
- **Holdout mềm chưa chạy** và không nên chạy (17.4: chỉ chạy khi qua m1 đến m5).

| Yêu cầu SPEC 17 | Đã làm |
|---|---|
| Đặc trưng và nhãn (17.3) | 14 đặc trưng chỉ dùng dữ liệu đến hết nến $t$: log-return 1/6/24/72/168/720 nến, độ biến động 24 và 168 nến và tỷ số, vị trí kênh Donchian 168/720, khoảng cách tới SMA 168/1200, z-score khối lượng. Nến bị lấp được coi là thiếu khối lượng. Nhãn dùng giá mở $t+1$ và $t+1+H$, đúng như `engine` khớp lệnh. |
| Mô hình (17.3) | `logit_l2` (chuẩn hóa nằm trong pipeline nên chỉ fit trên đoạn huấn luyện) và `hgb` nông với `early_stopping=False`, cả hai tất định. Lưới N = 8. |
| Walk-forward (17.4) | Huấn luyện lại 00:00 UTC ngày 1 mỗi tháng, cửa sổ mở rộng, cần 12 tháng lịch sử. Cách ly: chỉ dùng hàng có nến nhãn ≤ thời điểm huấn luyện. Lịch theo ngày tháng, không phụ thuộc ngày cuối dữ liệu. |
| Cache dự đoán (17.8, M3) | Xác suất được lưu trên đĩa theo từng tháng (`runs/ml_cache/`, file `.npy`, không dùng pickle), khóa bằng hash chuỗi dữ liệu theo tháng. Lần đầu tính BTC mất 6 giây (`logit`) hoặc 22 giây (`hgb`), các lần sau 0.1 giây. |
| Chọn cấu hình (17.4) | Split mới `train_wf` (2022-01-01 đến 2023-12-31). Chọn Sharpe danh mục cao nhất trong các cấu hình có ít nhất 30 lệnh. Sổ ghi riêng `runs/trials_1h_v3.jsonl`. |
| Baseline (17.5) | `donchian(720, 336, band 0)` đóng băng, so ở phí ×1 và ×2, kèm khoảng tin cậy bootstrap của chênh lệch Sharpe. |
| Đối chứng (17.5) | Lệnh mới `ml-controls`: xáo nhãn theo khối độ dài $H$ chỉ cho các lần huấn luyện phục vụ tháng thuộc Validation (100 lần với `logit`), và chuỗi giá ngẫu nhiên không xu hướng (10 lần). |
| Tiêu chí (17.6) | Khối "ML Criteria" trong báo cáo: m1 đến m5 (m4 đã bỏ), thời gian giữ vị thế so với buy and hold, chỉ số phân loại chỉ để chẩn đoán. DSR tính hai lần: N của v3 và N gộp cả dự án. |
| Kiểm thử (17.7) | Cắt cụt và sửa dữ liệu sau $t$ cho đặc trưng ở mọi nến và cho chiến lược ở các điểm cắt quanh mỗi lần huấn luyện lại; cách ly nhãn; chuẩn hóa chỉ fit trên đoạn huấn luyện; căn nhãn tính tay; cache cho kết quả giống hệt; tái lập. |

**Dọn v2.1 trước khi làm v3** (`v2_1_feedback.md`): chạy lại 3 run Validation trên commit sạch (số giống hệt), thêm hash riêng cho đoạn Holdout trong khóa, sửa lời trong `v2_report.md`.

**Kiểm thử:** 126 test, tất cả qua. Số của v1 và v2 không đổi.

**Cách dùng:**

```powershell
pip install -e .[ml]
python -m crypto_bt sweep --strategy ml_walkforward --split train_wf --config configs/v3_ml.yaml
python -m crypto_bt ml-controls --params '{"H":168,"model":"logit_l2","p_in":0.6,"p_out":0.5}' --config configs/v3_ml.yaml
python -m crypto_bt validate --strategy ml_walkforward --params '{"H":168,"model":"logit_l2","p_in":0.6,"p_out":0.5}' --split validation --config configs/v3_ml.yaml
```

---

## 2. Kết quả

### 2.1 Chọn cấu hình bằng walk-forward trong Train (2022-01-01 đến 2023-12-31)

| Cấu hình | Sharpe | Lợi nhuận | Sụt tối đa | Lệnh | Lệnh/năm |
|---|---:|---:|---:|---:|---:|
| **`logit_l2`, H 168, vào 0.60** (được chọn) | **0.11** | −3.9% | −32.0% | 76 | 38 |
| `logit_l2`, H 168, vào 0.55 | 0.05 | −11.9% | −42.8% | 168 | 84 |
| `hgb`, H 168, vào 0.60 | −0.21 | −21.8% | −35.6% | 348 | 174 |
| `hgb`, H 24, vào 0.60 | −0.23 | −20.1% | −36.7% | 402 | 201 |
| `logit_l2`, H 24, vào 0.60 | −0.24 | −16.7% | −33.0% | 93 | 47 |
| `logit_l2`, H 24, vào 0.55 | −0.29 | −28.7% | −52.0% | 401 | 201 |
| `hgb`, H 168, vào 0.55 | −0.63 | −46.6% | −52.4% | 656 | 328 |
| `hgb`, H 24, vào 0.55 | −0.67 | −48.7% | −59.5% | 1095 | 548 |
| *Buy and hold (tham chiếu)* | 0.01 | −31.2% | −70.8% | | |
| *`donchian` 720/336 (tham chiếu)* | 0.90 | +62.6% | −25.3% | 43 | |

Cả 8 cấu hình đều thua xa `donchian` ngay trong giai đoạn chọn. `hgb` giao dịch quá nhiều (đến 548 lệnh mỗi năm) và phí ăn hết lợi nhuận.

### 2.2 Kiểm chứng trên Validation (2024-01-01 đến 2026-06-30), cấu hình đã chọn, danh mục 5 đồng, sau phí và trượt giá

| | Lợi nhuận | Sharpe | Sụt tối đa | Lệnh | Lệnh/năm | Thời gian giữ vị thế |
|---|---:|---:|---:|---:|---:|---:|
| Buy and hold | +24.1% | 0.44 | −63.0% | | | 100% |
| `donchian` 720/336 (baseline) | +50.7% | 0.66 | −34.2% | 62 | 25 | |
| **`ml_walkforward`** | **+55.2%** | **0.85** | **−26.3%** | 92 | 37 | **20%** |

**Tiêu chí:**

| | Kết quả | Ghi chú |
|---|---|---|
| Mục 10 (m1) | **qua**: 3/5 đồng (BNB, SOL, XRP), danh mục thỏa 1 đến 4 | BTC lỗ; ETH trượt điều kiện 6 (lân cận) |
| m2: không kém `donchian` | **qua**: Sharpe 0.85 so với 0.66 (phí ×1), 0.76 so với 0.62 (phí ×2) | Khoảng tin cậy 95% của chênh lệch: [−0.90, 1.32] |
| **m3: hơn đối chứng xáo nhãn** | **trượt**: Sharpe thật 0.85, phân vị 95 của 100 lần xáo nhãn là 1.27 | 20% số lần xáo nhãn cho Sharpe ≥ kết quả thật; trung bình xáo nhãn 0.48 |
| m5: ≤ 60 lệnh mỗi đồng mỗi năm | **qua**: 6 đến 9 | |
| **Kết luận ML** | **không qua** | |

**Các con số khác:**
- **Đối chứng giá ngẫu nhiên:** Sharpe trung bình −0.32 (độ lệch chuẩn 0.68, 10 lần). Âm do phí, không có dấu hiệu rò rỉ. Sai số chuẩn khoảng 0.21 (0.68/√10), nên đối chứng này chỉ bắt được rò rỉ lớn, không loại được rò rỉ nhỏ (`v3_feedback.md` 3.4).
- **Baseline ngẫu nhiên theo từng coin** (cùng số lệnh và tỷ lệ thời gian giữ vị thế, 1000 lần), phân vị lợi nhuận của mô hình: ETH 98.8%, BNB 97.0%, XRP 90.9%, SOL 73.5%, BTC 29.0%. Mô hình có vẻ tốt hơn việc vào ra ngẫu nhiên ở vài coin, nhưng năm coin tương quan mạnh nên không phải năm bằng chứng độc lập, và nó vẫn không hơn được mô hình học từ nhãn vô nghĩa (m3). Đối chứng xáo nhãn là phép thử mạnh hơn (`v3_feedback.md` 3.3).
- **Chỉ số phân loại** (chẩn đoán): ROC-AUC gộp **0.516**, độ chính xác 51.1%. Bốn trong năm đồng có AUC dưới 0.5; chỉ XRP là 0.57.
- **Lân cận trong lưới:** H = 24 cho +68.7% (Sharpe 1.26), nhưng vào 0.55 cho −6.8% (Sharpe 0.09). Kết quả rất nhạy với ngưỡng vào.
- **Độ nhạy:** chi phí ×0/×1/×2/×3 cho +63.7% / +55.2% / +47.2% / +39.6%; hòa vốn ở khoảng 9.3 lần chi phí. Vào lệnh trễ 1/2/3/6 nến cho +56.1% / +52.4% / +55.1% / +45.4%.
- **Thống kê:** DSR 0.75 với N = 9 (8 cấu hình cộng buy and hold); **DSR 0.11 với N gộp cả dự án là 144**. Khoảng tin cậy chênh lệch Sharpe so với buy and hold [−0.61, 1.32]. PBO 18%. SPA khớp biến động p = 0.25 trên 8 cấu hình. Tầng thống kê: "chưa đủ bằng chứng".

### 2.3 Đọc kết quả

- **Lãi trên Validation không đến từ khả năng dự đoán.** Mô hình huấn luyện trên nhãn bị xáo (không có thông tin) cho Sharpe trung bình 0.48 và 20% số lần đạt hoặc vượt kết quả thật. AUC 0.516 cũng nói cùng điều: mô hình gần như đoán mò.
- **Phần hơn buy and hold đến từ việc đứng ngoài thị trường.** Mô hình chỉ giữ vị thế 20% thời gian (XRP 6%, BNB 10%). Trong một giai đoạn buy and hold sụt 63%, ít giữ vị thế tự nó làm giảm sụt giảm và tăng Sharpe, bất kể tín hiệu có ý nghĩa hay không. Đây đúng là trường hợp đối chứng xáo nhãn được thiết kế để bắt.
- **Kết quả Validation ngược với giai đoạn chọn.** Trong `train_wf` cấu hình này lỗ 3.9%, trên Validation lãi 55%. Cùng với độ nhạy theo ngưỡng vào (0.55 cho −6.8%), đây là dấu hiệu của may rủi.
- **m2 "qua" không có nhiều ý nghĩa**: khoảng tin cậy của chênh lệch với `donchian` rộng từ −0.90 đến 1.32.
- **Lưu ý về Validation:** giai đoạn này đã bị nhìn nhiều lần (v1 Test, v2, v2.1), nên kể cả nếu qua thì cũng chỉ là chẩn đoán.

**Kết luận v3:** **chưa có bằng chứng** rằng mô hình ML đơn giản theo walk-forward dự đoán được hướng giá trên nến giờ sau phí. Theo luật dừng ở 17.2, không mở rộng lưới, không thêm đặc trưng và không đổi nhãn dựa trên các kết quả này.

---

## 3. Đề xuất bước tiếp theo

1. **Không chạy Holdout cho v3.** Cấu hình đã trượt m3 trên Validation (17.4).
2. **Không chỉnh mô hình dựa trên kết quả này**, ví dụ chọn H = 24 vì lân cận đó đẹp hơn. Đó chính là việc 17.2 cấm.
3. **Ghi nhận bài học chung của v1 đến v3:** các luật và mô hình đã thử đều "hơn" buy and hold chủ yếu nhờ giảm thời gian giữ vị thế trong giai đoạn sụt mạnh, không nhờ dự đoán. Nếu muốn khai thác điều này, nên đặt câu hỏi trực tiếp (ví dụ quản lý rủi ro theo độ biến động) và ghi nhận trước, thay vì tìm thêm tín hiệu.
4. **Ý tưởng mới chỉ thử trên dữ liệu Forward** (17.2): đăng ký trước, rồi đánh giá trên dữ liệu sau ngày đăng ký. Dữ liệu tin tức đang được ghi có thể dùng theo cách này sau vài tháng.
5. Bước tiếp theo theo SPEC 16 là **v4 (nến 15 phút)**. Với các kết quả trên, khả năng tìm thấy lợi thế sau phí ở khung ngắn hơn là thấp; nên cân nhắc kỹ trước khi đầu tư thời gian.

---

## 4. Những việc đang chờ Khoa quyết định

| # | Việc | Ghi chú |
|---|---|---|
| 1 | **Chốt kết luận v3 là "chưa có bằng chứng"** và không chạy Holdout | Theo luật dừng 17.2. |
| 2 | **Bước tiếp theo** | v4 (nến 15 phút) theo SPEC 16, hoặc dừng tìm tín hiệu và chuyển sang hướng quản lý rủi ro (mục 3 ý 3), hoặc chờ dữ liệu Forward. |
| 3 | **Các câu hỏi mở cũ trong SPEC mục 15** | Vẫn còn từ v1. |

---

## 5. Những bẫy và lỗi đã gặp, kèm giải pháp và lý do

| # | Bẫy hoặc lỗi | Hậu quả nếu bỏ qua | Giải pháp | Vì sao làm vậy |
|---|---|---|---|---|
| 1 | **`HistGradientBoosting` mặc định tự bật dừng sớm** khi dữ liệu trên 10 nghìn hàng, lấy ngẫu nhiên một phần làm tập kiểm tra. | Kết quả phụ thuộc hạt giống mà không ai để ý; m4 đo nhầm thứ khác. | Đặt `early_stopping=False`, bỏ m4, thay bằng kiểm tra tái lập. | Mô hình tất định thì kết quả tái lập được và so sánh được. |
| 2 | **`validate` gọi lại chiến lược khoảng 290 lần** (chi phí, tìm hòa vốn, độ trễ, lân cận, PBO, SPA). | Mỗi lần huấn luyện lại hàng trăm mô hình, mất hàng giờ. | Cache xác suất theo tháng trên đĩa, khóa bằng hash chuỗi dữ liệu theo tháng, cộng bộ nhớ đệm trong tiến trình. | Gemini chỉ ra cache mô hình (kế hoạch ban đầu) vẫn chậm và phải dùng pickle; cache xác suất nhanh hơn và an toàn hơn. |
| 3 | **Mô phỏng giá ngẫu nhiên có xu hướng tăng ngầm**: log-return trung bình 0 cho giá kỳ vọng tăng $e^{\sigma^2/2}$ mỗi nến. | Chiến lược chỉ mua có Sharpe dương giả trên dữ liệu "không có quy luật", che mất lỗi rò rỉ. | Trừ $\sigma^2/2$ khỏi log-return (martingale), so trung bình nhiều lần chạy với sai số chuẩn. | Đối chứng chỉ có ích khi nó thật sự không có quy luật. |
| 4 | **Đối chứng xáo nhãn lưu bản sao dữ liệu huấn luyện cho từng tháng** (code Gemini viết). | Khoảng 1.3 GB RAM cho 5 đồng. | Claude sửa: chỉ lưu mặt nạ chọn hàng, cắt dữ liệu lúc huấn luyện. | Cùng kết quả, bộ nhớ không đáng kể. |
| 5 | **Lãi nhờ đứng ngoài thị trường trông như lãi nhờ dự đoán.** | Gọi "ML có lợi thế" khi mô hình chỉ ít giữ vị thế trong giai đoạn sụt. | Đối chứng xáo nhãn (m3) và báo cáo thời gian giữ vị thế cạnh buy and hold. | Mô hình học từ nhãn vô nghĩa vẫn đạt Sharpe trung bình 0.48; chỉ phép so này tách được hai nguồn lãi. |
| 6 | **Sổ ghi chung cho v2 và v3** (cùng nến giờ). | DSR của v3 bị tính với N của v2 hoặc ngược lại, không ai biết đang phạt bao nhiêu. | Sổ ghi riêng `trials_1h_v3.jsonl` cho N của v3, và một DSR thứ hai với N gộp cả dự án (144). | Báo cả hai để thấy kết luận thay đổi thế nào khi tính đủ số lần thử (0.75 so với 0.11). |
| 7 | **Run dở dang để lại file đối chứng** (chạy thử 2 lần). | `validate` lấy nhầm file đối chứng chỉ có 2 lần chạy làm kết quả m3. | Xóa thư mục chạy thử trước khi chạy thật. `validate` chỉ nhận file khớp tham số, hash config, split và hash dữ liệu. | Đối chứng chính thức phải đủ số lần đã đăng ký. |
