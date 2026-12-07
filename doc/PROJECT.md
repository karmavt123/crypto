# Crypto Strategy Lab — Mô tả dự án

> Trạng thái: **DRAFT** · Ngày: 2026-12-05 · Đi kèm `SPEC.md` (spec chi tiết của v1)
> Thư mục dự án: `D:\Projects\crypto`
> Tài liệu tham khảo: `PAPERS.md` (10 paper đã đọc, kèm đánh giá)

---

## 1. Dự án này là gì

Một bộ công cụ để trả lời câu hỏi: **"chiến lược giao dịch nào có thật sự lời sau phí, hay chỉ trông có vẻ lời?"**

Cách trả lời: thử trên dữ liệu lịch sử trước, rồi tiến dần tới điều kiện thực tế (nến nhỏ hơn, tiền ảo, rồi tiền thật rất nhỏ). Chỉ đi tiếp khi bước trước cho kết quả tốt.

---

## 2. Sản phẩm cuối cùng

**Sau v1 (chắc chắn có):** một chương trình Python chạy trên máy của Khoa. Đầu vào là dữ liệu giá của 5 đồng (BTC, ETH, BNB, SOL, XRP). Đầu ra là báo cáo so sánh 4 chiến lược với "mua rồi giữ", gồm biểu đồ tiền theo thời gian, mức sụt giảm lớn nhất, số lệnh, phí đã trả, và kết luận chiến lược nào đáng xem xét tiếp. Kết luận "chưa chiến lược nào đạt" cũng là kết quả hợp lệ.

**Nếu đi hết các bước (không đảm bảo): một con bot tự đặt lệnh trên Binance.**
- Khoa tự tạo API key (chỉ bật quyền trade, tắt quyền rút tiền) và tự bật chương trình chạy.
- Sau đó bot **tự đọc giá, tự quyết định, tự đặt và đóng lệnh, tự ghi nhật ký**. Khoa không phải bấm từng lệnh.
- Bot có **cầu dao an toàn** (mục 5): tự ngắt khi lỗ vượt ngưỡng.
- Bot phải chạy liên tục, nên cần một máy luôn bật hoặc VPS. Máy tắt hoặc mất mạng thì bot dừng.

---

## 3. Mục tiêu

1. **Biết sự thật bằng dữ liệu** thay vì tin quảng cáo "bot đảm bảo có lời".
2. **Không mất tiền thật để học** những điều dữ liệu cũ đã trả lời được.
3. **Học thực sự:** dựng backtest, tránh look-ahead bias, đo overfitting.
4. **Có sản phẩm tái dùng được** (bộ backtest và khung kiểm chứng) kể cả khi không tìm ra chiến lược nào lời.

---

## 4. Các giai đoạn

| Giai đoạn | Làm gì | Tiền thật? |
|---|---|---|
| **v1** | Backtest 5 đồng, nến ngày, 4 chiến lược + baseline | Không |
| **v2** | Chuyển sang nến 1 giờ | Không |
| **v3** | Thử mô hình ML dự đoán lên/xuống (walk-forward, nến 1 giờ) | Không |
| **v4** | Chuyển sang nến 15 phút | Không |
| **v5** | Chạy thử trên Binance Testnet (tiền ảo), có cầu dao an toàn | Không |
| **v6** | Chạy thật với số tiền rất nhỏ, Khoa tự bật | Có, nhỏ |

Vì sao v1 dùng nến ngày: để dựng khung kiểm chứng đúng trước. Nến càng nhỏ thì phí và trượt giá càng ăn nhiều lợi nhuận và càng dễ tự lừa mình bằng backtest đẹp. V2 và v4 là để tiến gần cách giao dịch thực tế.

Mỗi giai đoạn phải qua tiêu chí kiểm chứng (xem `SPEC.md`, mục 10) trước khi sang giai đoạn sau, và có thể dừng ở bất kỳ giai đoạn nào.

---

## 5. Cầu dao an toàn (fail-safe)

> **Ý tưởng của Khoa:** nếu lỗ quá nhiều, ví dụ hơn 40% vốn, thì bot tự ngắt.
> Ý tưởng đúng hướng. Phần dưới là bản chỉnh sau khi xem xét; **các con số là điểm khởi đầu, Khoa chốt**, và sẽ hiệu chỉnh theo mức sụt giảm đo được ở backtest.

### 5.1 Vì sao ngưỡng 40% một mình chưa đủ
- **Lỗ 40% cần lãi lại khoảng 67% mới hòa vốn** ($1/(1-0.4) - 1 \approx 66.7\%$). Khi chạm 40% thì thường đã quá muộn để cứu.
- **Đo từ vốn gốc bỏ sót trường hợp đang có lãi.** Nếu bot từng lên 100% rồi rớt về 60% của đỉnh, nó vẫn chưa "lỗ" so với vốn gốc nên cầu dao không chạy, dù đã mất gần nửa số tiền đang có. Nên đo thêm theo **mức sụt từ đỉnh vốn** (drawdown).
- **Ngưỡng nên có cơ sở dữ liệu.** Crypto có thể sụt 70% đến 80% từ đỉnh. Nếu đặt ngưỡng thấp hơn mức sụt bình thường của chính chiến lược thì cầu dao sẽ bật liên tục. Nếu đặt cao hơn quá nhiều thì vô dụng. Nên đặt dựa trên mức sụt tệ nhất đo được trong backtest.
- **Chỉ có một tầng thì thiếu.** Lỗi kỹ thuật (mất dữ liệu giá, lệnh trùng, API lỗi) không thể hiện bằng phần trăm lỗ.

### 5.2 Đề xuất các tầng

| Tầng | Điều kiện kích hoạt | Hành động | Ngưỡng khởi đầu |
|---|---|---|---|
| 1. Cảnh báo sớm | Sụt từ đỉnh vốn vượt ngưỡng | Dừng **mở vị thế mới**, báo cho Khoa | 25% từ đỉnh |
| 2. Giới hạn lỗ ngày | Lỗ trong một ngày vượt ngưỡng | Dừng giao dịch đến hết ngày | 5% vốn mỗi ngày |
| 3. Ngắt cứng (ý của Khoa) | Vốn còn lại thấp hơn mức sàn | Hủy mọi lệnh đang chờ, bán hết về USDT, **dừng hẳn** | Lỗ 40% so với vốn gốc |
| 4. Lỗi kỹ thuật | Dữ liệu giá cũ, API lỗi liên tục, lệnh trùng, vị thế lệch với sàn | Dừng và báo lỗi | Theo cấu hình |
| 5. Biến động cực đoan (tùy chọn) | Biến động thực hiện vượt ngưỡng | Dừng mở vị thế mới, có thể bán hết | Chưa đặt, hiệu chỉnh theo dữ liệu |

### 5.3 Nguyên tắc
- **Sau khi ngắt, không tự bật lại.** Chỉ Khoa bật lại bằng tay sau khi xem nguyên nhân. Bot tự khởi động lại sau khi ngắt là cách mất tiền nhanh nhất.
- **Cầu dao là module riêng, độc lập với chiến lược** (không để chiến lược tự quyết định có ngắt hay không) và có test riêng (giả lập mất dữ liệu, giả lập sụt giá mạnh).
- **Không dựa hoàn toàn vào cầu dao.** Nó chỉ chạy khi bot còn sống. Cần thêm lớp phòng thủ ở phía sàn: API key không có quyền rút tiền, giới hạn theo IP, và chỉ nạp vào tài khoản số tiền Khoa chấp nhận mất.
- **Cầu dao không chặn được thua lỗ đến trước nó.** Giá có thể nhảy qua ngưỡng giữa hai lần kiểm tra, nên mức lỗ thực tế có thể lớn hơn ngưỡng đặt.
- **Ngưỡng cuối cùng nên theo "số tiền Khoa chấp nhận mất", không chỉ theo phần trăm.**
- **Tài liệu không cho sẵn ngưỡng.** Bài AutoQuant mô tả cầu dao kiểu "theo dõi" và "ngắt" dựa trên sụt vốn, lợi suất gần đây và chuỗi thua, nhưng không nêu ngưỡng, và tự nhận cầu dao không phát hiện được thay đổi chế độ thị trường nếu nó chưa lộ ra trong kết quả. Bài của Gort và cộng sự dùng một chỉ số biến động để dừng mua và bán hết khi thị trường biến động cực đoan. Vì vậy ngưỡng là của Khoa, và tầng 5 để tùy chọn (xem `PAPERS.md`).

### 5.4 Việc cần làm
- v1: báo cáo thêm xem nếu có cầu dao ở các ngưỡng thử thì nó sẽ kích hoạt lúc nào và kết quả cuối ra sao. Chỉ để tham khảo ngưỡng, không dùng để chọn chiến lược.
- v5: cài module cầu dao thật và test.

---

## 6. Phân vai

| Việc | Ai làm |
|---|---|
| Viết code | Công cụ AI. Ở v1: Claude lập kế hoạch và review, Gemini viết code |
| Chạy backtest, đọc kết quả, quyết định bước tiếp | Khoa |
| Thiết kế spec, kiểm tra logic, chỉ ra lỗi và rủi ro | Claude |
| Tạo API key, bỏ vào config, bật bot chạy thật | **Khoa** |
| Đặt lệnh | Bot do Khoa chạy. Claude không giữ tài khoản và không đặt lệnh thay |
| Quyết định chuyển giai đoạn, chốt ngưỡng cầu dao, số tiền bỏ vào | **Khoa** |

---

## 7. Dự án này không phải

- Không phải máy in tiền, không hứa có lời.
- Không phải bot Claude chạy hộ trên tài khoản của Khoa.
- Không short, không đòn bẩy, không futures.
- Chưa dùng AI/LLM để quyết định mua bán ở các giai đoạn đầu. Các đánh giá dài hạn năm 2025 đến 2026 mà mình đọc, trên cổ phiếu Mỹ, cho thấy agent LLM không thắng buy & hold khi kiểm soát thiên lệch, và chi phí gọi API cũng đáng kể. Mình chưa đọc được bằng chứng tương tự cho crypto. Nếu dùng LLM thì chỉ cho việc phụ như viết nhật ký và báo cáo (xem `PAPERS.md`).

---

## 8. Thế nào là thành công

- Tìm được chiến lược qua hết tiêu chí kiểm chứng: **thành công, đi tiếp**.
- Không tìm được: **vẫn thành công**, vì Khoa biết mình không nên bỏ tiền vào đó, và có sẵn bộ công cụ để thử ý tưởng mới.
- **Thất bại** chỉ xảy ra nếu bỏ tiền thật khi chưa kiểm chứng.

---

## 9. Giới hạn thành thật

- Phần lớn chiến lược đơn giản ngoài đời không thắng nổi phí. Khả năng v1 kết luận "chưa tìm thấy lợi thế" là có thật.
- Quá khứ chỉ có vài chu kỳ thị trường, kết quả đẹp vẫn chưa chắc lặp lại.
- 5 đồng được chọn vì hôm nay đang lớn, nên kết quả hơi đẹp hơn thực tế (thiên lệch người sống sót). Các đồng này cũng hay đi cùng chiều nhau nên không phải 5 mẫu độc lập.
- Vốn khoảng 200k VND rất nhỏ (có thể dưới mức lệnh tối thiểu khi chia cho nhiều đồng). Mục tiêu thực tế của dự án là **học và kiểm chứng**, chưa phải kiếm tiền.
- Tập kiểm tra cuối chỉ khoảng 3 năm, quá ngắn để tách lợi thế vừa phải khỏi may rủi: với 3 năm dữ liệu ngày, chỉ riêng việc thử vài chục cấu hình đã khiến Sharpe năm hóa khoảng 1.2 xuất hiện do may (xem `SPEC.md` mục 8.3). Kết luận cuối có thể là "chưa đủ bằng chứng".
- Các nghiên cứu về chiến lược crypto sau chi phí thường cho kết quả mong manh: lợi thế chủ yếu là giảm rủi ro hơn là lãi cao hơn buy & hold, và mất đi khi chi phí tăng vài lần. Chuyển sang nến giờ và nến 15 phút làm vấn đề chi phí nặng hơn, nên v2 và v4 sẽ khó qua tiêu chí hơn v1.
