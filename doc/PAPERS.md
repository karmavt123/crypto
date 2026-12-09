# PAPERS — 10 paper liên quan, đánh giá và nhận xét

> Ngày: 2026-12-05 · Đi kèm `SPEC.md` và `PROJECT.md`
> **Bổ sung 2026-12-09:** quản lý rủi ro (volatility targeting, cắt lỗ, cầu dao, định cỡ vị thế), chiến lược trong ngày và chi phí Binance ở `reports/Rủi ro và lướt sóng crypto.md` (ghi chú nguồn ở `research_notes/Rủi ro và lướt sóng crypto/`).
> Chọn theo tiêu chí: gần hiện tại, liên quan trực tiếp đến backtest chiến lược crypto, chi phí, overfitting, nến nhỏ, ML và bot LLM.
> Tóm tắt viết lại bằng lời của mình, số liệu lấy từ bài. **Xem mục "Giới hạn cách mình đọc" ở cuối trước khi trích dẫn lại bất kỳ con số nào.**

---

## Bảng tổng quan

| # | Paper | Năm | Mức đã đọc | Kết luận một dòng |
|---|---|---|---|---|
| 1 | Bailey, Borwein, López de Prado, Zhu: *The Probability of Backtest Overfitting* | 2017 | Toàn văn (bản hiệu đính 2015) | Chọn "tốt nhất" trong nhiều cấu hình thì rất dễ chọn nhầm cái chỉ may; có cách ước lượng xác suất đó |
| 2 | Bailey, López de Prado: *The False Strategy Theorem* (nền của Deflated Sharpe Ratio) | 2021 | Toàn văn; bài DSR 2014 chỉ đọc tóm tắt | Thử nhiều lần thì Sharpe "đẹp do may" có công thức tính được |
| 3 | Arian, Norouzi Mobarekeh, Seco: *Backtest overfitting in the machine learning era* | 2024 | **Chỉ tóm tắt** | CPCV chống overfitting tốt hơn walk-forward trên dữ liệu mô phỏng |
| 4 | Deprez, Frömmel: *Are simple technical trading rules profitable in bitcoin markets?* | 2024 | Toàn văn (bản preprint) | Luật đơn giản thắng buy & hold về rủi ro, không rõ về lãi tuyệt đối, và nhạy với chi phí |
| 5 | Bysik, Ślepaczuk: *ML-Based Bitcoin Trading Under Transaction Costs* | 2026 | Khoảng 300k/364k ký tự | Dự báo ML trông có lãi trước phí và lỗ nặng sau phí; lọc theo chi phí cứu được nhưng không thắng buy & hold có ý nghĩa thống kê |
| 6 | Sobreiro và cộng sự: *Multi-Timeframe Feature Engineering for Bitcoin Market Prediction* | 2026 | Khoảng 100k/172k ký tự | Mô hình AUC khoảng 0.6 có lãi gộp nhưng phí gần xóa sạch; lỗi look-ahead làm chỉ số ảo cao |
| 7 | Wu, Pinsky: *Lagged Momentum and Reversal Strategies Across Daytime and Overnight Sessions in BTC and ETH* | 2026 | Khoảng 100k/408k ký tự | Quy tắc theo giờ đẹp trên mẫu đầy đủ nhưng nhạy với ranh giới và không có ý nghĩa sau khi trừ ảnh hưởng của việc thử 300 tổ hợp |
| 8 | Deng: *AutoQuant* (perpetual futures crypto) | 2025 | Toàn văn | Bỏ chi phí làm CAGR phình khoảng 1.6 đến 1.9 lần; PBO 0.586 |
| 9 | Grobys và cộng sự: *On survivor cryptocurrency momentum* | 2026 | **Chỉ tóm tắt** | Lợi nhuận momentum crypto không rõ khi chỉ xét đồng sống sót, phụ thuộc cách cắt mẫu |
| 10 | Li, Kim, Cucuringu, Ma: *Can LLM-based Financial Investing Strategies Outperform the Market in Long Run?* | 2026 (KDD) | Toàn văn | Agent LLM không thắng buy & hold khi đánh giá dài hạn và kiểm soát thiên lệch |

---

## 1. The Probability of Backtest Overfitting
**Bailey, Borwein, López de Prado, Zhu** · Journal of Computational Finance 20(4), 2017 · DOI 10.21314/jcf.2016.322 · bản mở: escholarship.org/uc/item/4w1110bb
**Mức đã đọc:** toàn văn bản hiệu đính tháng 2/2015.

**Nội dung.** Khi thử nhiều cấu hình trên cùng một dữ liệu rồi chọn cái tốt nhất, cấu hình đó thường kém hơn mức trung vị của các cấu hình khác khi ra ngoài mẫu. Xác suất xảy ra chuyện đó gọi là PBO. Cách ước lượng (CSCV): lập ma trận lợi suất (thời gian × số cấu hình), chia thời gian thành $S$ khối bằng nhau, lấy mọi tổ hợp $S/2$ khối làm tập chọn, phần còn lại làm tập kiểm tra. Với mỗi tổ hợp, xem cấu hình tốt nhất ở tập chọn xếp hạng thế nào ở tập kiểm tra, rồi PBO là tỷ lệ các tổ hợp mà nó rơi dưới mức trung vị. Ví dụ $S=16$ cho $\binom{16}{8}=12\,870$ tổ hợp.

**Số liệu chính.** Thí nghiệm trên chuỗi ngẫu nhiên 1,000 ngày với lưới tham số lớn: cấu hình tốt nhất đạt Sharpe khoảng 1.3 trong mẫu nhưng khoảng 53% Sharpe ngoài mẫu âm và PBO khoảng 55%. Khi cài sẵn một hiệu ứng thật, PBO giảm còn khoảng 13%. Tác giả gợi ý ngưỡng thường dùng là loại mô hình có PBO trên 5%.

**Đánh giá.**
- Mạnh: ý tưởng rõ, kiểm chứng bằng thí nghiệm có đáp án biết trước, tác giả nêu thẳng giới hạn: phải công khai **mọi** cấu hình đã thử, PBO không kiểm tra backtest có đúng hay không (phí, look-ahead), nhiều chiến lược giống nhau làm PBO cao, và không nên dùng PBO làm mục tiêu tối ưu.
- Yếu: bài chủ yếu dùng dữ liệu mô phỏng và cổ phiếu, chưa nói gì riêng cho crypto. Vài con số ở phần ví dụ "chiến lược thật" không nhất quán giữa các chỗ trong bản mình đọc, nên mình không dùng chúng.
- Với lưới nhỏ như của mình, PBO ít phân biệt hơn, nhưng vẫn đáng tính như một chẩn đoán.

**Đã dùng vào dự án.** `SPEC.md` mục 8.3: ghi tổng số cấu hình đã thử (kể cả cái bỏ đi), báo PBO như chẩn đoán, không dùng làm mục tiêu tối ưu.

---

## 2. The False Strategy Theorem (và Deflated Sharpe Ratio)
**Bailey, López de Prado** · American Mathematical Monthly 128(9), 2021 · DOI 10.1080/00029890.2021.1965068 · bản mở: escholarship.org/content/qt95t7k79q/qt95t7k79q.pdf
**Mức đã đọc:** toàn văn. Bài gốc về Deflated Sharpe Ratio (Journal of Portfolio Management, 2014; SSRN 2460551) mình **chỉ đọc phần tóm tắt**.

**Nội dung.** Nếu chạy $K$ chiến lược độc lập đều có Sharpe thật bằng 0 rồi chọn cái cao nhất, Sharpe cao nhất đó kỳ vọng dương và tăng theo $K$. Bài đưa công thức xấp xỉ cho giá trị kỳ vọng này.

**Số liệu chính.** Với $K=1000$ thử nghiệm, Sharpe tối đa kỳ vọng khoảng 3.26 (theo đơn vị độ lệch chuẩn của ước lượng Sharpe) dù không có lợi thế thật; mình đã tự tính lại công thức bằng code và ra 3.255, khớp. Ví dụ trong bài: Sharpe 2.5 trên 5 năm dữ liệu ngày có ý nghĩa rất cao nếu chỉ thử một lần, nhưng sau khoảng 89 lần thử độc lập thì độ tin cậy tụt dưới 0.95.

**Đánh giá.**
- Mạnh: ngắn, sạch về toán, và là nền để hiểu vì sao cần Deflated Sharpe Ratio.
- Yếu: giả định các lần thử độc lập. Các biến thể của cùng một chiến lược (nhiều cặp SMA) tương quan mạnh nên số lần thử hiệu dụng nhỏ hơn $K$, bảng của mình có thể ước lượng cao. Bài cũng nói rõ nếu bạn dựa trên kết quả đã bị người khác lọc từ trước thì ngưỡng chỉ là cận dưới.
- Bài này không đưa công thức Deflated Sharpe Ratio đầy đủ trong phần mình đọc; mình đã dùng công thức giá trị kỳ vọng để tính bảng ngưỡng.

**Đã dùng vào dự án.** `SPEC.md` mục 8.3 có bảng "Sharpe đẹp do may" theo số cấu hình và số năm dữ liệu (mình tự tính). Một phát hiện đáng chú ý: với tập Test 3 năm, cần Sharpe năm hóa khoảng 0.95 mới vượt ngưỡng ý nghĩa 5% cho một cấu hình đã khóa.

---

## 3. Backtest overfitting in the machine learning era
**Arian, Norouzi Mobarekeh, Seco** · Knowledge-Based Systems, 2024 · DOI 10.1016/j.knosys.2024.112477
**Mức đã đọc:** **chỉ tóm tắt** (không truy cập được toàn văn). Mọi nhận xét dưới đây ở mức tóm tắt.

**Nội dung theo tóm tắt.** So sánh các cách kiểm tra ngoài mẫu (K-Fold, Purged K-Fold, Walk-Forward, Combinatorial Purged CV) trong một môi trường mô phỏng có kiểm soát, có kiểm lại trên dữ liệu S&P 500. Kết quả: CPCV cho PBO thấp hơn và thống kê Deflated Sharpe tốt hơn; Walk-Forward kém hơn trong việc chặn phát hiện sai, biến thiên theo thời gian lớn hơn; K-Fold và Purged K-Fold gần như ngang nhau.

**Đánh giá.**
- Quan trọng vì nó thách thức quan niệm "walk-forward là chuẩn vàng".
- Nhưng mình chưa đọc quá trình sinh dữ liệu mô phỏng, số đường đi và số liệu cụ thể, nên chưa thể đánh giá độ vững. Kết quả mô phỏng chưa chắc chuyển sang dữ liệu crypto theo ngày, vốn có rất ít mẫu.

**Đã dùng vào dự án.** Chỉ ghi vào roadmap v1.1 ở mức "cân nhắc CPCV", kèm ghi chú cần đọc toàn văn trước khi áp dụng. Không đưa vào v1.

---

## 4. Are simple technical trading rules profitable in bitcoin markets?
**Deprez, Frömmel** · International Review of Economics & Finance 93(PB), 858–874, 2024 · DOI 10.1016/j.iref.2024.05.003
**Mức đã đọc:** toàn văn bản preprint của Đại học Ghent.

**Nội dung.** Thử 75,360 luật kỹ thuật đơn giản (6 lớp luật: trung bình động, filter, hỗ trợ/kháng cự, breakout kênh, trung bình OBV, RSI; ở nến ngày và nến 60/30/10 phút) trên dữ liệu BTC-USD của Bitstamp 2012 đến 2022. Chỉ long hoặc giữ tiền mặt. Phí sàn (0.20%, sau 3/2015 là 0.10%) cộng nửa chênh lệch mua bán, trung bình khoảng 0.14% mỗi lệnh. Dùng kiểm định đa giả thuyết (kiểm soát tỷ lệ phát hiện sai 10%) để lọc luật. Mỗi tháng chọn luật dựa trên 12 tháng trước, ngoài mẫu từ 1/2014 (khoảng 8 năm).

**Số liệu chính.**
- Chỉ khoảng 1.7% đến 3% số luật thắng buy & hold ngay trong mẫu.
- Danh mục luật đã chọn có Sharpe khoảng 1.24 so với 0.66 của buy & hold (có ý nghĩa ở mức 5%), nhưng tổng lợi nhuận log gần như ngang nhau (khoảng 4.15). Lợi thế nằm ở **rủi ro thấp hơn**, không phải lãi cao hơn.
- Nến ngày: Sharpe khoảng 1.08, chỉ khoảng 84 lệnh, chi phí hòa vốn khoảng 4.2%. Nến 60 và 30 phút cho Sharpe khoảng 1.18, nến 10 phút khoảng 0.85, nhưng nhạy chi phí hơn nhiều.
- Khi chi phí tăng gấp vài lần (spread rộng hơn, phí cao nhất), phần lớn danh mục thua buy & hold, và nến ngày bằng hoặc tốt hơn nến giờ.
- Lớp luật OBV tốt nhất, trung bình động và filter khá, **RSI yếu nhất**.
- Chọn luật bằng cửa sổ ngắn hơn (3 hoặc 6 tháng) cho kết quả kém hơn.

**Đánh giá.**
- Mạnh: quy mô thử nghiệm lớn, có kiểm soát data mining, có chi phí thực tế, có ngoài mẫu, thử nhiều tần suất, kết luận thận trọng (lợi thế chủ yếu về rủi ro).
- Yếu: tác giả tự thừa nhận cấu hình chi phí cơ sở dùng mức phí thấp nhất và spread hẹp nhất nên có thể quá lạc quan; chỉ một sàn; lợi nhuận tuyệt đối sau chi phí không có ý nghĩa thống kê; kết quả thay đổi theo giai đoạn (chậm hơn buy & hold ở đợt tăng 2016–2017). Số liệu về mức sụt giảm lớn nhất của buy & hold trong bản mình đọc trông không hợp lý nên mình không dùng.
- Bài dùng RSI theo định nghĩa riêng (đếm kỳ tăng giảm), không phải RSI kinh điển.

**Đã dùng vào dự án.** Kỳ vọng thực tế về từng họ chiến lược (`SPEC.md` mục 6.2); độ nhạy chi phí ở nhiều mức và **chi phí hòa vốn** làm chỉ số (mục 8.2, 9); kết luận hai tầng "đáng xem xét" và "có bằng chứng thống kê" (mục 10); thêm luật OBV và bộ lọc chống nhiễu ở v1.1.

---

## 5. Machine Learning-Based Bitcoin Trading Under Transaction Costs: Evidence From Walk-Forward Forecasting
**Bysik, Ślepaczuk** (Đại học Warsaw) · arXiv:2606.00060, tháng 5/2026
**Mức đã đọc:** khoảng 300k trên 364k ký tự; phần phụ lục còn lại chưa đọc.

**Nội dung.** Dự báo lợi suất BTC theo giờ bằng XGBoost, LSTM và iTransformer trên khoảng 70,000 nến giờ của hợp đồng perpetual BTC/USDT trên Binance (12/2017 đến 1/2026), walk-forward với 27 đợt kiểm tra (12 tháng huấn luyện, 3 tháng xác thực, 3 tháng kiểm tra). So luật "đặt lệnh theo dấu dự báo" với luật chỉ vào lệnh khi độ lớn dự báo vượt ngưỡng liên quan chi phí. Chi phí 10 bps mỗi đơn vị vòng quay.

**Số liệu chính.**
- Luật theo dấu, XGBoost long-only: lãi năm hóa khoảng 73.5% (Sharpe 1.27) trước phí, **âm 64.0%** sau phí 10 bps, với khoảng 10,600 lệnh. Phiên bản long-short của iTransformer lỗ khoảng 98.6%.
- Có bộ lọc chi phí (hệ số 2.0): còn khoảng 251 lệnh, lãi năm hóa khoảng 65.4%, Sharpe khoảng 1.09, sụt tối đa khoảng 67%.
- Buy & hold cùng kỳ: lãi khoảng 56.3%, Sharpe khoảng 0.82, sụt tối đa khoảng 78%.
- **Không** chiến lược có lọc nào thắng buy & hold về Sharpe với ý nghĩa thống kê (sau hiệu chỉnh Holm, giá trị p từ 0.89 đến 1.00). Sự khác nhau giữa ba mô hình cũng không vững.
- Trong 27 đợt kiểm tra hằng quý, 16 đợt có lãi; trung vị lãi năm hóa mỗi đợt khoảng 8%. Lãi giảm từ khoảng 82.5% (0 bps) xuống 65.3% (10 bps) và 34.5% (25 bps).

**Đánh giá.**
- Mạnh: giả thuyết nêu trước, kiểm định có hiệu chỉnh nhiều phép thử, bootstrap theo khối, báo đủ số lệnh, và kết luận trung thực: bộ lọc là kỷ luật khớp lệnh, không phải lợi thế vượt trội.
- Yếu: một tài sản, một sàn, và là **futures**, không phải spot; chi phí chỉ tỷ lệ, không có độ sâu sổ lệnh hay khớp một phần; chọn mô hình chưa lồng nhau hoàn toàn; ngưỡng cố định. Bản mình đọc có chỗ mô tả giai đoạn ngoài mẫu không nhất quán giữa phần tóm tắt và phần giới thiệu. Đây là bản preprint chưa qua phản biện.

**Đã dùng vào dự án.** Yêu cầu cho v2 trong `SPEC.md` mục 16: vùng không giao dịch dựa trên chi phí, báo vòng quay vị thế, loại cấu hình dưới 20 lệnh khỏi suy luận thống kê, hiệu chỉnh nhiều phép thử.

---

## 6. Multi-Timeframe Feature Engineering for Bitcoin Market Prediction
**Sobreiro, Martinho, Martins, Vardasca** · Forecasting 8(3), 40, 2026 · DOI 10.3390/forecast8030040
**Mức đã đọc:** khoảng 100k trên 172k ký tự.

**Nội dung.** BTC/USDT spot của Binance 2020 đến 2025, nến 15 phút kết hợp 4 giờ, ngày và 3 ngày. Một luật vào lệnh cố định tạo ra 6,951 mẫu; các mô hình (hồi quy logistic, cây, rừng ngẫu nhiên, XGBoost, LightGBM) dự đoán mẫu nào có lãi. Kiểm tra bằng validation theo thời gian, rồi giữ riêng dữ liệu 2025.

**Số liệu chính.** ROC-AUC khoảng 0.59 đến 0.61. Backtest 2025 có lãi gộp khoảng +36% với 185 lệnh nhưng Sharpe chỉ 0.14. Chi phí khoảng 0.2% mỗi vòng lệnh tương đương khoảng 37 điểm phần trăm chi phí, gần xóa sạch lãi gộp (backtest chính của bài **không tính phí**). Khi sửa lỗi căn chỉnh khung thời gian lớn (look-ahead), ROC-AUC giảm khoảng 0.20.

**Đánh giá.**
- Mạnh: trung thực về chi phí và nêu rõ lỗi look-ahead họ đã mắc rồi sửa.
- Yếu: mẫu nhỏ, một tài sản, nhãn phụ thuộc một luật vào lệnh cố định, backtest chính bỏ phí (chính điểm này làm con số lãi gộp kém tin), hệ thống lai luật cộng ML nên không phải ML thuần. Bài nêu mức giảm AUC ở hai chỗ khác nhau, nên mình chỉ dùng con số "khoảng 0.20".

**Đã dùng vào dự án.** Hai bài học cho v2 đến v4: phải dịch một chu kỳ khi nối đặc trưng khung lớn, và ROC-AUC khoảng 0.6 không đủ để có lãi sau chi phí (`SPEC.md` mục 13 và 16).

---

## 7. On the Performance of Lagged Momentum and Reversal Strategies Across Daytime and Overnight Sessions in BTC and ETH
**Wu, Pinsky** (Đại học Boston) · Journal of Risk and Financial Management 19(9), 692, 2026 · DOI 10.3390/jrfm19090692
**Mức đã đọc:** khoảng 100k trên 408k ký tự (phần thiết kế và kết quả chính; các bảng chi tiết sau đó chưa đọc).

**Nội dung.** Dữ liệu giờ của Kraken 2016 đến 2025. Chia ngày thành hai phiên 12 giờ, thử 25 tổ hợp (tiền mặt, mua, bán, momentum, đảo chiều) cho mỗi phiên ở 12 mốc bắt đầu, tức 300 tổ hợp cho mỗi đồng. Chọn tổ hợp có tài sản cuối cùng cao nhất khi không tính phí.

**Số liệu chính.** BTC: tổ hợp đảo chiều/đảo chiều bắt đầu 08:00 UTC cho tài sản cuối khoảng 95,000 so với khoảng 20,000 của buy & hold (không phí). Nhưng các mốc kề bên cho kết quả rất khác (07:00 chỉ khoảng 31,600; 09:00 chỉ khoảng 20,200), tức **rất nhạy với ranh giới**. Bài nói rõ chênh lệch so với buy & hold **không có ý nghĩa thống kê** theo bootstrap ghép cặp, và kiểm định SPA không bác bỏ giả thuyết không sau khi tính việc thử 300 tổ hợp. Khi chọn trên 2016–2020 rồi kiểm tra 2021–2025, quy tắc của BTC kém buy & hold, quy tắc của ETH thì còn giữ được.

**Đánh giá.**
- Mạnh: tác giả tự nói rằng con số đẹp có thể chỉ là may do chọn từ 300 tổ hợp, và còn kiểm tra ranh giới lân cận, khoảng giữ riêng.
- Yếu: chi phí chỉ 0 đến 2 bps và không có trượt giá, nên không cho biết gì về chi phí thực tế; một sàn; phần lớn bảng kết quả chi tiết mình chưa đọc.

**Đã dùng vào dự án.** Bài học cho v2 và v4: thử độ nhạy theo mốc thời gian và ranh giới, hiệu chỉnh nhiều phép thử, và khoảng giữ riêng theo thời gian.

---

## 8. AutoQuant: An Auditable Expert-System Framework for Execution-Constrained Auto-Tuning in Cryptocurrency Perpetual Futures
**Deng** (Guangzhou College of Commerce) · arXiv:2512.22476, cuối 2025
**Mức đã đọc:** toàn văn (khoảng 148k ký tự).

**Nội dung.** Nến 4 giờ của BTC, ETH, SOL, AVAX perpetual (đến tháng 10/2025). Tín hiệu ở cuối nến chỉ ảnh hưởng nến kế tiếp (tránh look-ahead), tính phí, trượt giá và funding mỗi khi vị thế đổi. Chọn cấu hình qua hai vòng sàng lọc rồi giữ riêng giai đoạn sau khi có ETF.

**Số liệu chính.**
- Cùng một cấu hình BTC giai đoạn 2019 đến 2021: CAGR khoảng 2.73 khi tính đủ chi phí, khoảng 4.31 chỉ tính phí sàn, khoảng 5.23 khi bỏ hết chi phí, tức phình khoảng 1.6 đến 1.9 lần.
- PBO khoảng 0.586, Deflated Sharpe gần 0 với khoảng 360 đến 3,240 thử nghiệm hiệu dụng.
- Giai đoạn sau ETF: buy & hold hơn các cấu hình đã tinh chỉnh về chỉ số điều chỉnh rủi ro.
- Cấu hình huấn luyện trên ETH cho lãi khoảng 0.44% trên ETH nhưng âm khoảng 0.17% trên BTC.
- "Live guard" theo dõi sụt vốn, lợi suất gần đây và chuỗi thua với hai mức "watch" và "kill", không nêu ngưỡng, không phát hiện được thay đổi chế độ thị trường nếu nó chưa lộ ra trong kết quả; bằng chứng paper trading chỉ ở mức định tính.

**Đánh giá.**
- Mạnh: thí nghiệm "bỏ chi phí làm kết quả đẹp ra sao" rất rõ ràng; tác giả liệt kê giới hạn thẳng thắn (không phải bằng chứng cho lợi thế có thể mở rộng, vòng validation bị dùng lại để chọn).
- Yếu: một tác giả, preprint, futures có đòn bẩy (không phải spot), CAGR trên 200% trong mẫu là dấu hiệu overfitting, mô hình chi phí tuyến tính, không có tác động thị trường. Phí và trượt giá của bài (4 bps và 2 bps) hiệu chỉnh cho perpetual nên không áp thẳng cho spot.

**Đã dùng vào dự án.** Quy ước "tín hiệu ở đóng cửa, khớp ở nến kế tiếp" (đã có ở mục 7), độ nhạy chi phí nhiều mức, và ghi nhận rằng tài liệu **không** có ngưỡng cầu dao sẵn để mượn (`PROJECT.md` mục 5.3).

---

## 9. On survivor cryptocurrency momentum
**Grobys, Äijö và cộng sự** · Finance Research Letters, 2/2026 · DOI 10.1016/j.frl.2026.109602
**Mức đã đọc:** **chỉ phần tóm tắt và điểm nổi bật** (qua một trang trung gian; trang của kho lưu trữ gốc chặn truy cập). Không có số liệu chi tiết.

**Nội dung theo tóm tắt.** Dữ liệu tuần 1/2017 đến 8/2024. Xét 9 đồng thanh khoản tự do luôn nằm trong top 100 altcoin trong cả giai đoạn ("đồng sống sót") và so với momentum thường dùng top 30 đồng theo từng năm. Kết quả: momentum không rõ ở nhóm sống sót; momentum thường chỉ có lãi sau khi cắt tỉa tập dữ liệu; kể cả sau đó vẫn phụ thuộc mạnh vào mẫu; lãi từ momentum ở các nghiên cứu trước có thể là sản phẩm của những đồng chỉ giao dịch được tạm thời.

**Đánh giá.**
- Trực tiếp liên quan đến lựa chọn 5 đồng của mình: 5 đồng đó là những cái tên còn sống và lớn **hôm nay**.
- Nhưng đó là momentum theo chiều ngang (xếp hạng các đồng) theo tuần, khác chiến lược long/flat theo thời gian trên từng đồng của v1, và mình chưa đọc cách cắt tỉa, nên không thể suy ra mức ảnh hưởng cụ thể lên backtest của mình.

**Đã dùng vào dự án.** Ghi vào rủi ro (`SPEC.md` mục 15) và đề xuất ở v1.1 thêm vài đồng đã sụp đổ nếu còn dữ liệu (cần xác minh), thay vì tin rằng kết quả trên 5 đồng sống sót đại diện cho crypto.

---

## 10. Can LLM-based Financial Investing Strategies Outperform the Market in Long Run?
**Li, Kim, Cucuringu, Ma** · KDD 2026 (arXiv:2505.07078, bản 6)
**Mức đã đọc:** toàn văn.

**Nội dung.** Đánh giá lại các chiến lược đầu tư dùng LLM (FinMem, FinAgent) trên hơn 7,000 cổ phiếu Mỹ giai đoạn 2000 đến 2024, có cả cổ phiếu đã bị loại, có kiểm soát thiên lệch người sống sót, look-ahead và data-snooping, so với buy & hold và các luật kỹ thuật.

**Số liệu chính.**
- Chạy lại cửa sổ gốc của một bài trước: Sharpe TSLA của FinMem là 0.927 thay vì 2.679 như đã báo. Kéo dài thêm hai tháng đã làm kết quả đổi mạnh.
- Giai đoạn 2004 đến 2024: buy & hold có Sharpe cao hơn LLM ở hầu hết trường hợp; alpha của FinMem âm ở mọi kịch bản, alpha của FinAgent không có ý nghĩa (mọi giá trị p trên 0.34).
- Theo chế độ thị trường: LLM quá thận trọng khi thị trường lên và quá liều khi thị trường giảm.
- Chi phí API đáng kể: khoảng 198 USD cho một lần chạy tổ hợp của FinAgent và khoảng 700 USD tổng cho các thí nghiệm tổ hợp.

**Đánh giá.**
- Mạnh: thiết kế đánh giá chặt (rộng, dài, có cổ phiếu đã bị loại), được nhận ở hội nghị lớn, và nêu thẳng giới hạn.
- Yếu: cổ phiếu Mỹ, không phải crypto; chỉ long; chưa loại hết look-ahead (mô hình có thể đã thấy dữ liệu kiểm tra), dù tác giả lập luận thiên lệch này đáng lẽ có lợi cho LLM nên không đảo ngược kết luận.

**Đã dùng vào dự án.** Lý do trong `PROJECT.md` mục 7 để **không** đặt LLM vào vòng quyết định mua bán ở các giai đoạn đầu, và để theo dõi chi phí vận hành như một phần kinh tế của chiến lược.

---

## Đọc thêm (mình đã đọc nhưng không đưa vào top 10)

- **Gort, Liu và cộng sự (2022), *Deep Reinforcement Learning for Cryptocurrency Trading: Practical Approach to Address Backtest Overfitting*, arXiv:2209.05559.** Đọc toàn văn. Biến việc phát hiện overfitting thành một kiểm định giả thuyết dựa trên PBO, trên 10 đồng với nến 5 phút. Cả hai mốc (huấn luyện 2/2022–4/2022, kiểm tra 5/2022–6/2022) nằm trong thời gian thị trường giảm, **mọi phương pháp đều lỗ** (tốt nhất khoảng −35%), nên khẳng định "tăng độ tin cậy" của bài khó đứng vững; không báo Sharpe; không có trượt giá. Đáng giữ ý tưởng: dùng chỉ số biến động để ngừng mua và bán hết khi thị trường cực đoan (đã đưa vào `PROJECT.md` như tầng 5 tùy chọn).
- **Wang (2026), *LLM Trading Agents Earn Beta, Not Alpha: A Look-Ahead-Free Benchmark*, arXiv:2611.19530.** Đọc gần hết. Cổ phiếu Mỹ, không có alpha có ý nghĩa ở lần chạy nào (mức |t| lớn nhất 1.79), phần lớn lợi suất giải thích bằng độ phơi nhiễm thị trường. Một điểm hay: bộ kiểm tra rò rỉ chỉ cắt ở vài điểm sẽ bỏ sót rò rỉ một ngày, và ghép tin theo ngày thay vì theo thời điểm đăng làm một luật tin tức trông có lãi rồi chuyển thành lỗ khi ghép đúng thời điểm. Một tác giả, preprint. Đã dùng vào bài kiểm thử look-ahead ở `SPEC.md` mục 13.
- **Nguyen và cộng sự (2026), *AlgoXpert Alpha Research Framework*, arXiv:2603.09219.** Đọc đến khoảng 200k/256k ký tự. Quy trình huấn luyện, walk-forward, giữ riêng với tham số khóa; ưu tiên "cao nguyên" tham số hơn đỉnh đơn lẻ. Ca thử là ngoại hối USDJPY nến 5 phút, Sharpe báo cáo rất cao (2.12 trong mẫu, 3.79 trong walk-forward) và chưa chạy kiểm tra áp lực; phần mô tả cầu dao không nằm trong phần mình đã đọc. Giá trị chứng cứ thấp, chỉ giữ ý tưởng "cao nguyên tham số" (đã có ở `SPEC.md` mục 8.2).

---

## Bài học tổng hợp

1. **Chi phí quyết định kết quả.** Bài 4, 5, 6, 8 cùng chỉ ra: lãi trước phí có thể biến thành lỗ sau phí, và bỏ qua chi phí làm kết quả phình lên gần gấp đôi.
2. **Lợi thế của luật kỹ thuật trên BTC chủ yếu là điều chỉnh rủi ro,** không phải lãi cao hơn buy & hold (bài 4, 5, 8).
3. **Số lần thử là biến số then chốt.** Bài 1, 2, 7, 8 cho thấy thử nhiều thì có kết quả đẹp do may, và tập kiểm tra 3 năm quá ngắn để kết luận lợi thế vừa phải.
4. **Look-ahead là lỗi rất phổ biến và rất tốn kém** (bài 6 và bài thêm của Wang).
5. **Thiên lệch người sống sót là mối nguy có thật** với việc chọn 5 đồng lớn hôm nay (bài 9, bài 10 ở thị trường cổ phiếu).
6. **Chưa có bằng chứng tốt cho bot LLM tự quyết định mua bán** (bài 10 và bài thêm của Wang), ít nhất trên cổ phiếu Mỹ.
7. **Tài liệu không cho sẵn ngưỡng cầu dao,** nên ngưỡng của mình phải tự hiệu chỉnh bằng backtest.

---

## Mình đã chỉnh gì trong tài liệu dự án

| Nơi | Thay đổi | Dựa trên |
|---|---|---|
| `SPEC.md` mục 6.2 | Thêm kỳ vọng thực tế về từng họ chiến lược (RSI yếu nhất, lợi thế chủ yếu về rủi ro) | Bài 4 |
| `SPEC.md` mục 8.2 | Độ nhạy chi phí ở 0, 1×, 2×, 3× và chi phí hòa vốn | Bài 4, 5, 8 |
| `SPEC.md` mục 8.3 (mới) | Bảng "Sharpe đẹp do may", yêu cầu ghi số cấu hình, báo DSR và PBO | Bài 1, 2 |
| `SPEC.md` mục 9 | Thêm chi phí hòa vốn, DSR, PBO, kết quả theo từng năm | Bài 1, 2, 4, 5 |
| `SPEC.md` mục 10 | Kết luận hai tầng: "đáng xem xét" và "có bằng chứng thống kê" | Bài 2, 5 |
| `SPEC.md` mục 13 | Kiểm thử look-ahead ở mọi ngày quyết định; dịch khung lớn một chu kỳ | Bài 6, Wang |
| `SPEC.md` mục 15 | Thêm rủi ro Test quá ngắn, Test chỉ một giai đoạn; bổ sung dẫn chứng thiên lệch người sống sót | Bài 2, 8, 9 |
| `SPEC.md` mục 16 | Roadmap chi tiết hơn: v1.1 (OBV, bộ lọc chống nhiễu, walk-forward phụ, đồng đã sụp đổ, cân nhắc CPCV), yêu cầu cho v2 đến v4 | Bài 3, 4, 5, 6, 7 |
| `PROJECT.md` mục 5 | Thêm tầng 5 (biến động cực đoan) và ghi rằng tài liệu không có ngưỡng cầu dao sẵn | Bài 8, Gort |
| `PROJECT.md` mục 7, 9 | Chưa dùng LLM để quyết định mua bán; cảnh báo Test ngắn và chi phí nặng hơn ở nến nhỏ | Bài 10, 2, 4, 5 |

---

## Giới hạn cách mình đọc

- Mình đọc bằng công cụ lấy trang rồi trích theo câu hỏi, không phải mở file PDF gốc. Nhiều bài dài bị cắt (đã ghi tỷ lệ đã đọc ở từng mục). **Hai bài (3 và 9) chỉ đọc phần tóm tắt.**
- Một số con số trong bản trích có vẻ sai hoặc không nhất quán (ví dụ số tổ hợp của $S=16$ trong một lần trích, tỷ lệ sụt giảm lớn nhất của buy & hold ở bài 4, mức giảm AUC ở bài 6, PBO của "chiến lược thật" ở bài 1). Mình đã tự kiểm lại những gì tính được (số tổ hợp, công thức kỳ vọng cực đại) và **loại khỏi file** những số không kiểm chứng được.
- Trước khi trích dẫn lại bất kỳ con số nào ở nơi khác, hãy đối chiếu với bản gốc.
- Mình chưa tìm được: bài nào có ngưỡng cầu dao cụ thể; bài đánh giá SMA, Donchian, RSI nến ngày trên nhiều đồng không có thiên lệch người sống sót; số liệu trượt giá thực tế của Binance spot cho lệnh nhỏ. Ba khoảng trống này nên được xem là "chưa biết", không phải "không có vấn đề".
