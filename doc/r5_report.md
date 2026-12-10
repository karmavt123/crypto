# Báo cáo R5 (SPEC 19.5): ngưỡng cầu dao và mô phỏng cầu dao (2026-12-09)

> Phạm vi: chẩn đoán trên Train + Validation (đã bị nhìn, mục 8.1.1), **không phải bằng chứng** và **không dùng để chọn chiến lược** (luật dừng 17.2). Holdout không chạy. Không sửa file đóng băng 18.9. Đã commit (`769b502`).
> Ứng viên: `donchian_v21` và `sma_v21` (hai chiến lược đang chạy Forward). Chiến lược chạy ở v5 chưa được chọn, nên bảng dưới đây tính cho cả hai; khi v5 chọn xong thì chạy lại đúng một lệnh (mục 7).

## 1. Kết luận ngắn

- **Ngưỡng theo bootstrap hợp lý cho "chạy bình thường":** cảnh báo bắn ở 41% (`donchian_v21`) và 62% (`sma_v21`) số cửa sổ 1 năm, nhưng dừng mở mới (tầng 1b) chỉ bắn ở 2% và 0%. Cảnh báo chỉ là báo động, nên bắn nhiều là chấp nhận được. Các ngưỡng cũ của `PROJECT.md` (25% từ đỉnh, 5% mỗi ngày) thì bắn khi chiến lược vẫn bình thường (đã nói ở 19.2).
- **Tầng 2 (lỗ ngày) kiểu "chặn mở vị thế mới" gần như không có tác dụng** với hai chiến lược này: trong 96 cửa sổ × 2 chiến lược, nó không đổi một quyết định nào (chiến lược chỉ vào lệnh khoảng 5 lần mỗi đồng mỗi năm, hiếm khi trùng ngày vừa lỗ nặng). Kiểu "bán hết trong ngày" thì **làm xấu đi**: trung vị lợi suất 1 năm giảm khoảng 11 điểm phần trăm ở các cửa sổ bị đổi, và chỉ 2 đến 4% số cửa sổ đó được lợi.
- **Tầng 3 (mức sàn vốn) là quyết định lớn nhất và là của Khoa.** Sàn 60% vốn (lỗ 40%, ý ban đầu của Khoa) không bắn lần nào trong 96 cửa sổ; sàn càng chặt thì càng bắn khi chiến lược vẫn đúng như backtest và càng cắt lợi suất (bảng 4.2). Sàn 85% trở lên bắn ở 23 đến 54% số cửa sổ.
- **Cầu dao không thể được chứng minh có lợi bằng backtest này.** Với các ngưỡng này nó gần như không bao giờ bắn trong mẫu, nên nó là **bảo hiểm cho điều chưa từng xảy ra trong mẫu**, không phải một thành phần tạo lợi nhuận. Giá trị của nó nằm ở việc nó chạy đúng khi cần, nên phải kiểm bằng test và Testnet (SPEC 22), không bằng Sharpe.

## 2. Cách làm

- Module mới `src/crypto_bt/killswitch.py` (độc lập với chiến lược, có test `tests/test_killswitch.py`, 15 test): máy trạng thái 4 tầng và hàm replay. Tầng 1 chỉ báo động; tầng 1b và tầng 3 **chốt hẳn** (chỉ `rearm` bằng tay mới mở lại); tầng 2 hết hiệu lực khi sang ngày UTC mới; tầng 4 do bên gọi báo lỗi. Ngưỡng so sánh nghiêm ngặt (đúng bằng ngưỡng thì không bắn).
- Replay **chính xác và nhân quả**: lệnh quyết định ở đóng nến $t$, khớp ở giá mở $t+1$, và cầu dao ở nến $t$ chỉ thấy vốn đến hết nến $t$. Lặp "chạy, tính lại mặt nạ" đến điểm bất động (tối đa 9 vòng). Lệnh thoát khớp ở giá mở nến kế tiếp với **chi phí 2×** (10 bp phí + 20 bp trượt giá mỗi chiều, đúng mức căng thẳng ở 19.3) áp cho toàn bộ giao dịch.
- Cửa sổ: dài 365 ngày, bắt đầu mỗi 30 ngày từ 2017-08 (96 cửa sổ, chồng lấn nhiều, khoảng 8 năm độc lập), vốn mới 1000 USDT mỗi đồng, cầu dao khởi tạo mới ở đầu mỗi cửa sổ. Đồng chưa niêm yết thì tiền nằm yên như mọi backtest khác của dự án.
- Ngưỡng là bảng 19.3 / `doc/risk_report.md` mục 5 (bootstrap trên Train + Validation gộp, chi phí 2×, seed 42): script tính lại và khớp đến hai chữ số thập phân.

## 3. Ngưỡng cho hai ứng viên

| Chiến lược | Tầng 1 cảnh báo (sụt từ đỉnh) | Tầng 1b dừng mở mới | Phân vị 99% (để so với sàn) | Tầng 2 lỗ ngày |
|---|---:|---:|---:|---:|
| `donchian_v21` | 27.95% | 46.78% | 55.53% | 8.38% |
| `sma_v21` | 29.73% | 47.96% | 56.11% | 9.00% |

## 4. Kết quả mô phỏng

### 4.1 Đường gốc (không cầu dao), 96 cửa sổ 1 năm

| Chiến lược | Số cửa sổ | Lợi suất 1 năm (trung vị) | MDD trong cửa sổ (trung vị) | MDD tệ nhất | Đáy so với vốn (phân vị 5%) | Đáy so với vốn (tệ nhất) | Cửa sổ có cảnh báo | Cửa sổ có tầng 1b | Số lần lỗ ngày vượt ngưỡng mỗi cửa sổ |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `donchian_v21` | 96 | 55% | −25% | −50% | −24% | −35% | 41% | 2.1% | 3.6 |
| `sma_v21` | 96 | 48% | −33% | −46% | −31% | −40% | 62% | 0.0% | 3.3 |

Số lần lỗ ngày vượt ngưỡng (3.3 đến 3.6 mỗi năm) cao hơn khoảng 1.8 lần mỗi năm mà phân vị 99.5% gợi ý, vì ngưỡng được hiệu chỉnh trên lợi suất **đóng cửa đến đóng cửa** còn mô phỏng đo lỗ **chạy theo từng giờ** so với đóng cửa hôm trước (chạm ngưỡng sớm hơn và nhiều hơn). Nếu bot đo theo từng giờ thì nên hiệu chỉnh lại tầng 2 trên cùng cách đo (việc của SPEC 22, không chỉnh ở đây).

### 4.2 Mức sàn tầng 3 (chỉ tầng 3, sau khi bắn thì bán hết và **không vào lại trong cửa sổ**)

"Lợi suất thay đổi" là trung vị của (lợi suất có cầu dao − lợi suất gốc) ở các cửa sổ mà sàn bị chạm, tính bằng điểm phần trăm. Vì khóa chốt, đây là chi phí nếu Khoa không bật lại trong suốt năm; thực tế Khoa sẽ xem xét và có thể bật lại.

| Chiến lược | Sàn (so với vốn) | Cửa sổ bị chạm | Lợi suất thay đổi (trung vị) | Cửa sổ được lợi |
|---|---:|---:|---:|---:|
| `donchian_v21` | 90% | 42% (40/96) | −40 | 12% |
| | 85% | 23% (22/96) | −41 | 18% |
| | 80% | 11% (11/96) | −44 | 9% |
| | 75% | 3% (3/96) | −39 | 33% |
| | 70% | 1% (1/96) | +5 | 100% |
| | 60% | 0% (0/96) | n/a | n/a |
| `sma_v21` | 90% | 54% (52/96) | −35 | 10% |
| | 85% | 34% (33/96) | −16 | 15% |
| | 80% | 26% (25/96) | −17 | 16% |
| | 75% | 17% (16/96) | −21 | 19% |
| | 70% | 6% (6/96) | −25 | 33% |
| | 60% | 0% (0/96) | n/a | n/a |

Đáy tệ nhất so với vốn trong 96 cửa sổ là −35% (`donchian_v21`) và −40% (`sma_v21`, sát sàn 60%), nên sàn 60% chưa từng bị chạm trong mẫu.

### 4.3 Tầng 1b và tầng 2

| Chiến lược | Biến thể | Cửa sổ có quyết định bị đổi | Lợi suất thay đổi (trung vị, điểm %) | Cửa sổ được lợi | Cửa sổ có MDD nông hơn | Lợi suất trung vị | MDD trung vị | MDD tệ nhất |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `donchian_v21` | Tầng 2, chặn mở mới | 0 | n/a | n/a | n/a | 55% | −25% | −50% |
| | Tầng 2, bán hết trong ngày | 70 | −11 | 4% | 11% | 41% | −28% | −53% |
| | Tầng 1b + tầng 2 | 1 | +24 | 100% | 100% | 55% | −25% | −47% |
| `sma_v21` | Tầng 2, chặn mở mới | 0 | n/a | n/a | n/a | 48% | −33% | −46% |
| | Tầng 2, bán hết trong ngày | 81 | −11 | 2% | 11% | 37% | −34% | −51% |
| | Tầng 1b + tầng 2 | 0 | n/a | n/a | n/a | 48% | −33% | −46% |

Về dòng "Tầng 1b + tầng 2" của `donchian_v21`: chỉ có **một** cửa sổ bị đổi (lợi hơn 24 điểm, MDD nông hơn 3 điểm). Một mẫu duy nhất không nói được gì. Trên đường gốc, sau lúc tầng 1b bắn (2 cửa sổ), lợi suất 90 ngày kế tiếp trung bình +2.2% (một lên, một xuống): cũng không kết luận được.

### 4.4 T1b: hiệu chỉnh lại tầng 2 theo cách đo của bot (2026-12-10)

Cách đo: với mỗi ngày UTC, lấy lỗ sâu nhất ở giá đóng của bất kỳ nến giờ nào so với vốn cuối ngày hôm trước (đúng phép tính của `KillSwitch.step`; script tự kiểm rằng số ngày vượt ngưỡng khớp với số lần cầu dao thật bắn). Ngưỡng là phân vị 99,5% của số đó. Dữ liệu (Train + Validation gộp, 3240 ngày), chi phí 2× và mức đuôi 0,5% giữ nguyên như mục 3, chỉ đổi cách đo.

| Chiến lược | Ngưỡng cũ (đóng cửa đến đóng cửa) | Ngưỡng mới (theo giờ) | Khoảng tin cậy 95% | Số lần bắn mỗi năm, cũ → mới | Mỗi cửa sổ 1 năm vốn mới, cũ → mới |
|---|---:|---:|---:|---:|---:|
| `donchian_v21` | 8,38% | **10,18%** | 8,8% đến 14,3% | 4,2 → 1,9 | 3,6 → 2,0 |
| `sma_v21` | 9,00% | **11,17%** | 8,9% đến 14,4% | 3,4 → 1,9 | 3,3 → 1,6 |

Số lần bắn 1,9 mỗi năm trên cả đường là do thiết kế (0,5% số ngày), không phải bằng chứng. Khoảng tin cậy rộng vì ngưỡng chỉ dựa vào khoảng 17 ngày tệ nhất. Tầng 2 chỉ chặn mở mới và không đổi quyết định nào trong 96 cửa sổ ở ngưỡng cũ (4.3), nên ngưỡng mới, vốn lỏng hơn, cũng vậy: lựa chọn này chủ yếu quyết định bot báo động bao nhiêu lần. **Khoa chốt 10,18% cho `donchian_v21` (2026-12-10);** cấu hình mẫu của bot đã đổi sang 0.1018.

## 5. Điều rút ra và các quyết định cho Khoa

Mình đề xuất, Khoa chốt (đây là R5 "Claude tính, Khoa chốt số"). **Khoa duyệt 2026-12-10:** câu 1, 2, 3 và 5 theo đề xuất; câu 4 (mức sàn) chốt ở v6, trong `dry-run` và Testnet dùng sàn 60% (SPEC 22.8 câu 6).

| # | Quyết định | Đề xuất | Cơ sở |
|---|---|---|---|
| 1 | Tầng 1 và 1b dùng ngưỡng ở mục 3 | Có | Bắn thường xuyên với cảnh báo (chỉ báo động), hiếm với 1b |
| 2 | Tầng 2: hành động | **Chặn mở mới và báo; không bán hết** | Chặn mở mới là vô hại (không đổi quyết định nào); bán hết trong ngày chỉ giúp được 2 đến 4% số cửa sổ bị đổi (và làm trung vị lợi suất giảm khoảng 11 điểm) |
| 3 | Tầng 2: cách đo | Hiệu chỉnh lại trên cùng cách đo với bot (lỗ chạy theo từng giờ) khi làm SPEC 22 | Hiện bắn 3.3 đến 3.6 lần/năm so với 1.8 theo thiết kế. **T1b đã tính (4.4):** `donchian_v21` 10,18%, `sma_v21` 11,17%; Khoa chốt 10,18% cho `donchian_v21` |
| 4 | Tầng 3: mức sàn | Theo số tiền Khoa chấp nhận mất. **60% vốn** là mức duy nhất chưa từng bắn trong mẫu; mọi mức chặt hơn 75% sẽ tự cắt lợi suất khi chiến lược chạy đúng | Bảng 4.2 |
| 5 | Sau khi tầng 1b hoặc tầng 3 bắn | Chốt hẳn, chỉ Khoa bật lại bằng tay (`rearm`) | `PROJECT.md` 5.3; sau tầng 1b chiến lược thường đang đứng ngoài thị trường nên vốn không tự hồi lại |

Lưu ý quan trọng khi chọn sàn: **sàn tính theo số tiền Khoa chấp nhận mất, không theo hiệu quả**. Sàn chặt (85 đến 90%) cho cảm giác an toàn nhưng, nếu chiến lược chạy như backtest, nó bắn ở một phần ba đến một nửa số năm và cắt mất phần lớn lợi suất. Nếu muốn mất tối đa ít hơn thì cách đúng là **nạp ít tiền hơn**, không phải đặt sàn chặt.

## 6. Giới hạn

- **Cùng dữ liệu hiệu chỉnh và đánh giá.** Ngưỡng bootstrap lấy từ chính Train + Validation, nên tần suất bắn gần như do thiết kế (cảnh báo = trung vị, 1b = phân vị 95% của MDD 1 năm). Phần đáng tin là cơ chế và cái giá của can thiệp (bảng 4.2, 4.3), không phải tần suất.
- **96 cửa sổ chồng lấn nhau** (khoảng 8 năm độc lập). Các dòng có 1 đến 3 cửa sổ là giai thoại.
- **Chi phí 2× áp cho mọi giao dịch**, cao hơn thực tế lúc bình thường, và chưa mô hình hóa trượt giá lớn hơn nhiều khi thanh khoản biến mất (10/10/2025). Cầu dao không chặn được cú sụt nhảy qua ngưỡng giữa hai lần kiểm tra, nên lỗ thực có thể vượt ngưỡng.
- Chỉ kiểm tra theo nến giờ; tầng 4 (lỗi kỹ thuật) và tầng 5 chưa mô phỏng, thuộc SPEC 22.
- Không thể xác minh bằng dữ liệu một chế độ thị trường chưa từng xảy ra.

## 7. Chạy lại

```
python -m crypto_bt risk-killswitch --risk-config configs/risk_overlays.yaml   # bảng ngưỡng (đã có)
python scripts/r5_killswitch_sim.py --signals donchian_v21 --part 0/6 --json out_0.json   # chạy từng phần song song (k/6, k = 0..5)
python scripts/r5_killswitch_sim.py --merge out_*.json            # gộp và in tóm tắt
python scripts/r5_killswitch_sim.py --tier2                       # T1b, mục 4.4 (khoảng 1 phút)
```

Mỗi cửa sổ mất vài giây; chạy đủ 96 cửa sổ × 2 chiến lược cần khoảng 8 phút trên 4 nhân. Khi v5 chọn chiến lược khác, thêm nó vào `configs/risk_overlays.yaml` (mục `signals`) rồi chạy lại.

## 8. Nhật ký thay đổi (2026-12-09)

| Thay đổi | File |
|---|---|
| Module cầu dao (máy trạng thái, replay) | `src/crypto_bt/killswitch.py` (mới) |
| Test cầu dao: 15 test | `tests/test_killswitch.py` (mới) |
| Script mô phỏng R5 | `scripts/r5_killswitch_sim.py` (mới) |
| Báo cáo này | `doc/r5_report.md` (mới) |
| Cập nhật trạng thái R5 | `doc/SPEC.md` mục 19 (chỉ dòng trạng thái và bước R5) |

Không file đóng băng nào đổi; `cli.py` và `risk.py` không đổi.
