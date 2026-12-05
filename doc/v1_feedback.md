# v1 Feedback — những chỗ cần để ý và hướng sửa

> Ngày: 2026-12-05 · Phạm vi: toàn bộ folder `D:\Projects\crypto` tại commit `46ad51c` (v1 backtester + `v1_report.md`)
> Đi kèm: `v1_report.md`, `SPEC.md`, `PROJECT.md`, `PAPERS.md`
> Mục đích: ghi lại những gì mình thấy khi đọc lại code và kết quả, kèm hướng sửa. **Chưa sửa gì trong code.** Các mục đều là đề xuất để Khoa duyệt.

---

## 1. Đã kiểm tra và ổn

Để các góp ý bên dưới không bị hiểu thành "v1 có vấn đề lớn": phần lõi chạy đúng.

- **59 test qua** (mình chạy trên bản sao, không đụng folder dự án).
- **Dữ liệu sạch:** 5 đồng không thiếu ngày nào, file xử lý khớp file raw, nến chưa đóng đã bị loại.
- **Mình tự viết lại logic SMA 10/50 trên BTC (tập Validation) từ đầu**, không dùng code của repo. Kết quả khớp report: lãi 20.59%, 8 lệnh, sụt tối đa −43.33%, Sharpe 0.44.
- **Tiêu chí 1 đến 7 trong code khớp `SPEC.md` mục 10.**
- **Tập Test chưa bị chạy** (không có `runs/test_lock.json`). Khóa chạy một lần hoạt động đúng trong test.
- Số liệu tóm tắt trong `v1_report.md` khớp với các `validation.json`.
- Không có key hay bí mật nào trong code và config.

---

## 2. Bảng tổng hợp

| # | Vấn đề | Mức | Sửa ở đâu | Ảnh hưởng kết luận v1? |
|---|---|---|---|---|
| 1 | Kết quả danh mục bị một đồng (SOL) kéo, nhưng báo cáo ghi "không sụp đổ" | Trung bình | `validation.py` (`collapsed`, báo cáo), `cli.py` | Không đổi verdict, nhưng dễ đọc sai |
| 2 | Tiêu chí c6 ("không sụp đổ") quá khắt khe với mẫu nhỏ | Trung bình | `validation.collapsed`, `SPEC.md` mục 10 | Không (đang bị chặn bởi c4) |
| 3 | Ngưỡng 30 lệnh mỗi đồng không khả thi với nến ngày | Cao (cần quyết định) | `SPEC.md` mục 10 | Có, quyết định v2 |
| 4 | "Break-Even 0.00x" dễ hiểu nhầm | Thấp | `validation.py` | Không |
| 5 | "Exposure" của danh mục là số ngày có ít nhất một đồng được giữ | Thấp | `metrics.py` | Không |
| 6 | Manifest ghi commit cũ và `git_dirty=true`, không chứng minh được tái lập | Trung bình | `report.py`, quy trình | Không, nhưng làm yếu bằng chứng |
| 7 | PBO tính trên ít cấu hình giống nhau (Donchian K=9) | Thấp | `validation.py`, báo cáo | Không |
| 8 | Thư mục run đặt tên theo giây, có thể ghi đè | Thấp | `report.py` | Không |
| 9 | Tài liệu lệch nhau về phân vai viết code | Thấp | `PROJECT.md`, `v1_report.md` | Không |
| 10 | Backtest giả định không có lệnh tối thiểu, vốn thật nhỏ hơn mức đó | Ghi nhớ cho v5, v6 | `SPEC.md`, v5 | Không ở v1 |

---

## 3. Chi tiết và hướng sửa

### 3.1 Kết quả danh mục bị SOL kéo (mức trung bình)

**Thấy gì.** Trên tập Validation, danh mục `sma_cross` lãi +12.7%, nhưng chỉ BTC (+20.6%) và SOL (+89.3%) dương. ETH, BNB, XRP âm hoặc quanh 0. Với `donchian`, SOL lãi +196.6% trong khi BTC, ETH, BNB, XRP đều âm. Danh mục +31.3% gần như hoàn toàn do SOL.

Phần "Parameter Sensitivity" cũng cho thấy điều này: tham số lân cận của SOL dao động từ +35% đến +259%, nên cả chỉ số lân cận của danh mục lẫn chỉ số `collapsed_portfolio` bị SOL chi phối. Báo cáo ghi "Portfolio collapsed: NO" trong khi 3/5 đồng (SMA) hoặc 4/5 đồng (Donchian) bị đánh dấu sụp đổ.

**Vì sao đáng để ý.** Câu "danh mục không sụp đổ" dễ khiến người đọc nghĩ chiến lược ổn trên nhiều đồng, trong khi thực tế là một đồng tăng rất mạnh. Điều này đúng với cảnh báo trong `PAPERS.md` về thiên lệch người sống sót và việc 5 đồng không phải 5 mẫu độc lập.

**Hướng sửa.**
1. Thêm vào báo cáo bảng **đóng góp của từng đồng** vào lợi nhuận danh mục (phần trăm lãi lỗ tuyệt đối của từng đồng trên tổng).
2. Thêm dòng **"danh mục khi bỏ đồng tốt nhất"** (leave-one-out): tính lại lợi nhuận và Sharpe của 4 đồng còn lại.
3. Đổi tên nhãn "Portfolio collapsed" thành mô tả rõ hơn, hoặc in kèm "số đồng sụp đổ: 3/5".
4. Không cần đổi tiêu chí qua/không qua, chỉ cần báo cáo trung thực hơn.

---

### 3.2 Tiêu chí c6 quá khắt khe với mẫu nhỏ (mức trung bình)

**Thấy gì.** Trong code, `collapsed` coi là sụp đổ nếu **bất kỳ** tham số lân cận nào có lợi nhuận ≤ 0, hoặc Sharpe của nó thấp hơn một nửa Sharpe gốc. Comment trong code ghi đây là "working definition" vì SPEC không định nghĩa. Kết quả: trong 15 cặp (chiến lược × đồng) ở Validation, **12 cặp bị đánh dấu sụp đổ**.

**Vì sao đáng để ý.** Với mỗi đồng chỉ có 1 đến 10 lệnh trong 2 năm, thêm hoặc bớt một lệnh đã đủ đổi dấu lợi nhuận. Quy tắc "bất kỳ lân cận nào ≤ 0" khi đó gần như luôn thất bại do nhiễu. c6 hiện không phân biệt được "tham số mong manh" với "mẫu quá nhỏ". Hiện chưa ảnh hưởng vì c4 đã chặn mọi đồng, nhưng khi sang v2 (nhiều lệnh hơn), c6 sẽ quyết định kết quả.

**Hướng sửa.**
1. **Định nghĩa c6 chính thức trong `SPEC.md` mục 10** trước khi chạy Test, thay vì để "working definition" trong code.
2. Đề xuất (cần Khoa duyệt): sụp đổ nếu **trung vị** Sharpe của các lân cận thấp hơn một nửa Sharpe gốc, hoặc nếu **hơn một nửa** số lân cận có lợi nhuận ≤ 0. Cách này bớt nhạy với một lân cận xấu.
3. Ghi rõ lý do đổi (cỡ mẫu nhỏ, không phải vì kết quả Test) và ngày đổi vào `SPEC.md`.
4. Cập nhật test `test_collapsed_threshold_cases` theo định nghĩa mới.

---

### 3.3 Ngưỡng 30 lệnh mỗi đồng (mức cao, cần quyết định)

**Thấy gì.** Mỗi đồng chỉ có 1 đến 10 lệnh trong 2 năm Validation. Với tập Test khoảng 3 năm thì cũng chỉ vài lệnh đến cỡ chục lệnh. Điều kiện c4 (≥30 lệnh) vì vậy gần như không thể đạt ở nến ngày, bất kể chiến lược tốt hay dở. Số lệnh của **cả danh mục** là: `sma_cross` 42, `donchian` 32, `rsi_mr` 9.

**Điểm cần cân nhắc.** `v1_report.md` đã giữ nguyên ngưỡng và ghi "không đủ mẫu", lý do là đổi tiêu chí sau khi thấy kết quả là tự lừa mình. Mình đồng ý với nguyên tắc đó. Nhưng tập Test **chưa chạy**, và lý do đổi ở đây là toán về cỡ mẫu (số lệnh khả dĩ trên nến ngày), không phải nhìn kết quả Test. Vì vậy đổi trước khi chạy Test vẫn trung thực, miễn là ghi lại lý do và ngày.

**Các hướng.**

| Hướng | Nội dung | Ưu | Nhược |
|---|---|---|---|
| A | Giữ nguyên, kết luận v1 là "không đủ mẫu", chuyển sang v2 | Không đổi gì, đơn giản | v1 không bao giờ cho kết luận qua/không qua |
| B | Tính c4 trên **danh mục** (≥30 lệnh tổng) thay vì từng đồng | Khả thi: SMA 42, Donchian 32 | Lệnh của 5 đồng không độc lập hoàn toàn (đồng đi cùng chiều) |
| C | Hạ ngưỡng theo từng đồng (ví dụ ≥10) | Khả thi với một số đồng | Ngưỡng chọn tùy ý, cần lý do |
| D | Chỉ dùng c4 như cờ cảnh báo, không như điều kiện cứng | Không chặn kết quả | Mất tác dụng chặn kết luận từ mẫu quá nhỏ |

**Đề xuất:** hướng **B**, kèm giữ báo cáo số lệnh từng đồng như cờ cảnh báo. Quyết định là của Khoa. Dù chọn hướng nào, ghi vào `SPEC.md` mục 10 trước khi chạy Test.

---

### 3.4 "Break-Even 0.00x" dễ hiểu nhầm (mức thấp)

**Thấy gì.** Trong mục "Break-Even Cost", nhiều đồng hiện `0.00x` và `0.00%` (ví dụ BNB và XRP với SMA; ETH, BNB, XRP với Donchian). Ý thật là: **chiến lược không có lãi ngay cả khi chi phí bằng 0**. Nhưng bảng đọc như "hòa vốn ở chi phí 0".

**Nguyên nhân.** `break_even_multiplier_from_fn` trả về `0.0` khi lợi nhuận ở chi phí 0 đã ≤ 0, cùng giá trị với trường hợp hòa vốn thật ở mức rất thấp. Hai trường hợp bị gộp.

**Hướng sửa.**
1. Tách thành ba trạng thái rõ ràng: `unprofitable_at_zero_cost`, một số thực (hòa vốn tại m), `above_max` (vẫn lãi ở m tối đa). Có thể trả về dict thay vì số.
2. Hiển thị trạng thái đầu là "Không lời kể cả khi chi phí = 0".
3. Cập nhật test `test_break_even_multiplier_known_analytical_and_edge_cases` (hiện kiểm tra `== 0.0` cho trường hợp lỗ) và phần `render_validation_sections`.

---

### 3.5 "Exposure" của danh mục (mức thấp)

**Thấy gì.** Với `sma_cross`, các đồng có Exposure 38% đến 48% mỗi đồng, nhưng dòng danh mục ghi 64%. Với `rsi_mr`, các đồng 33% đến 61% nhưng danh mục 70%.

**Nguyên nhân.** `_holding_exposure` đánh dấu một ngày là "đang giữ" nếu **có ít nhất một đồng** được giữ, rồi lấy tỷ lệ ngày. Đó là "số ngày có vị thế", không phải mức vốn trung bình đang nằm trong thị trường.

**Hướng sửa.**
1. Với dòng danh mục, tính **trung bình Exposure của các đồng** (hoặc trung bình theo vốn), vì mỗi đồng có vốn bằng nhau.
2. Nếu vẫn muốn giữ chỉ số hiện tại, đổi tên thành "Ngày có ≥1 vị thế" và thêm cột Exposure trung bình.
3. Thêm test cho trường hợp 2 đồng với lịch giữ khác nhau.

---

### 3.6 Manifest không chứng minh được tái lập (mức trung bình)

**Thấy gì.** Cả ba lần chạy Validation ghi `git_commit = 21134f3` (commit chỉ có tài liệu) và `git_dirty = true`. Code backtester chỉ được commit sau đó, ở `46ad51c`. Nghĩa là manifest không chỉ ra đúng phiên bản code đã tạo ra kết quả. Lần chạy `buy_hold` trên Train còn cũ hơn nữa, chưa có trường `git_dirty`.

**Mức độ.** Chạy lại trên commit hiện tại rất có thể ra cùng số (mình đã kiểm lại một kết quả bằng cách viết lại độc lập và khớp). Nhưng "rất có thể" không phải bằng chứng. `SPEC.md` mục 11 yêu cầu `manifest.json` ghi phiên bản mã nguồn, hash dữ liệu, config, seed và số cấu hình đã thử. Hiện phần phiên bản mã nguồn chưa chính xác.

**Hướng sửa.**
1. **Quy trình:** commit code trước, chạy sau. Với các lần chạy cuối cùng cho v1 (và đặc biệt trước khi chạy Test), phải có `git_dirty = false`.
2. Trong `report.py`, nếu `git_dirty` là true thì **in cảnh báo** khi chạy `validate`. Với `--split test`, cân nhắc **từ chối chạy** trừ khi có cờ `--allow-dirty`.
3. Ghi thêm vào manifest: phiên bản Python và các thư viện chính, và hash của file config. Hiện đã có hash dữ liệu.
4. Chạy lại ba lần Validation của v1 trên commit sạch để có bản manifest đáng tin, rồi so với số cũ. Nếu khớp thì ghi vào `v1_report.md`.

---

### 3.7 PBO với ít cấu hình giống nhau (mức thấp)

**Thấy gì.** PBO của `donchian` là 85.5% nhưng chỉ dựa trên 9 cấu hình, rất giống nhau (cùng một họ tham số). Với số cấu hình ít, PBO nhiễu và nhạy với việc cấu hình nào nằm trong lưới. `sma_cross` có 19 cấu hình (PBO 25.5%), `rsi_mr` có 27 (40.1%).

**Hướng sửa.**
1. Trong báo cáo, in rõ số cấu hình K ngay cạnh PBO và thêm cảnh báo khi K nhỏ (ví dụ dưới 15).
2. Thêm một PBO **gộp** tính trên mọi cấu hình của cả ba chiến lược (55 cấu hình) để có một con số ổn định hơn cho quyết định tổng thể. Cần tách rõ nó khác PBO từng chiến lược.
3. Không dùng PBO làm điều kiện qua/không qua (đúng với SPEC 8.3). Chỉ coi là chẩn đoán.

---

### 3.8 Thư mục run đặt tên theo giây (mức thấp)

**Thấy gì.** `write_run` đặt tên thư mục là `<ngày giờ đến giây>_<chiến lược>_<split>` và dùng `mkdir(exist_ok=True)`. Hai lần chạy cùng chiến lược và cùng split trong cùng một giây sẽ ghi đè nhau mà không báo.

**Hướng sửa.** Thêm phần mili giây vào tên, hoặc nếu thư mục đã tồn tại thì thêm hậu tố `_2`, `_3`. Thêm test hai lần chạy liên tiếp.

---

### 3.9 Tài liệu lệch nhau về phân vai viết code (mức thấp)

**Thấy gì.** `PROJECT.md` từng ghi Khoa tự viết code, còn `v1_report.md` ghi v1 do Gemini viết và Claude review.

**Đã làm.** Theo yêu cầu của Khoa, `PROJECT.md` đã bỏ các chỗ ghi Khoa tự viết code (mục 3 và bảng phân vai ở mục 6). Bảng phân vai nay ghi: viết code do công cụ AI (v1: Claude lập kế hoạch và review, Gemini viết), còn chạy backtest, đọc kết quả và quyết định bước tiếp do Khoa.

**Còn lại.** `v1_report.md` mục 4, việc số 5 ("Phân vai viết code") giờ đã xong và nên đánh dấu là đã giải quyết. File này do phiên khác viết nên mình chưa sửa.

---

### 3.10 Giả định về lệnh tối thiểu (ghi nhớ cho v5 và v6)

**Thấy gì.** Báo cáo nêu rõ backtest không có kích thước lệnh tối thiểu. Với vốn khoảng 200 nghìn đồng chia cho 5 đồng (khoảng 1.6 USD mỗi đồng), mỗi lệnh có thể nhỏ hơn mức tối thiểu của sàn.

**Hướng xử lý.** Không cần sửa ở v1. Khi tới v5 (paper trading), đo mức lệnh tối thiểu và quy tắc làm tròn của sàn, rồi quyết định: giảm số đồng, gộp vốn, hoặc chấp nhận một số đồng không giao dịch được. Ghi vào `SPEC.md` mục 15.

---

## 4. Thứ tự đề xuất

1. **Trước khi chạy Test hoặc sang v2:** 3.3 (quyết định ngưỡng 30 lệnh), 3.2 (định nghĩa c6) và 3.6 (chạy lại trên commit sạch). Ba việc này ảnh hưởng đến độ tin cậy của kết luận.
2. **Nên làm cùng lúc:** 3.1 (đóng góp từng đồng, bỏ đồng tốt nhất) vì đổi cách đọc kết quả.
3. **Dọn dẹp, làm sau:** 3.4, 3.5, 3.7, 3.8.
4. **Nhớ cho sau:** 3.10.

Mình chưa sửa code. Khi Khoa chọn mục nào, mình sẽ nêu cách làm trước rồi mới viết, và chạy lại test sau mỗi thay đổi.
