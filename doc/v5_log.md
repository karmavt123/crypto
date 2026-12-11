# Nhật ký thay đổi v5 (sửa SPEC 22 sau khi Khoa duyệt T0)

> Ngày: 2026-12-10 · Nguồn: bản review của Claude sau commit `01c5548` và phản hồi của Khoa (đồng ý sửa, đề nghị hai điều chỉnh, thêm một lỗ). Người sửa: Claude, theo yêu cầu của Khoa.
> Phạm vi: chỉ thiết kế (`doc/SPEC.md` mục 22), module cầu dao và test. **Chưa viết code bot, chưa tạo khóa, không chạy Holdout, không đụng file đóng băng 18.9.** Đã commit cùng bản sửa SPEC 22 sau review.

## 1. Danh sách thay đổi

| # | Việc | File | Lý do |
|---|---|---|---|
| 1 | Giới hạn cứng **chỉ áp cho lệnh mua**: mỗi lệnh tối đa 1.05 lần sổ hiện tại của đồng đó; tổng mua mỗi ngày UTC tối đa 2 lần tổng vốn hiện tại; lệnh bán và bán hết của tầng 3 không bị giới hạn | `doc/SPEC.md` 22.3 điều 4, 22.8 câu 7 | Bản duyệt đầu ("bằng ngân sách một đồng") chặn lệnh bán sau một vòng lãi vì sổ lớn lên theo lãi; xem mục 2.1 |
| 2 | `dry-run` có **sổ giả** (khớp theo giá hiện tại của sàn cộng 5 bp trượt giá và 10 bp phí, theo bộ lọc sàn) | 22.3 điều 1 | Không có sổ giả thì lệnh lặp lại mỗi giờ, đối soát vô nghĩa và cổng T-A không kiểm được |
| 3 | Tách `clear-fault` khỏi `rearm` (Khoa đề xuất): `clear-fault` chỉ xóa lỗi tầng 4, giữ đỉnh vốn và các chốt khác; `rearm` đặt lại tất cả | `src/crypto_bt/killswitch.py` (`clear_fault`), `tests/test_killswitch.py` (+3 test), 22.3 điều 7 | Đề xuất ban đầu của Claude ("`rearm` giữ đỉnh") sai: giữ đỉnh thì tầng 1b bắn lại ngay vòng sau |
| 4 | Phí trả bằng tài sản không phải đồng cơ sở hay đồng định giá của cặp là **lỗi chốt**; sổ ghi số phí thực tế; Khoa tắt "trả phí bằng BNB" (Khoa đề xuất cách kiểm) | 22.3 điều 14, 22.5, T3 | BNB là một trong 5 đồng; phí trả bằng BNB làm sổ BNB lệch. Kiểm theo `commissionAsset` của từng lần khớp bắt được cả khi ai đó bật lại tính năng |
| 5 | Sau Testnet reset khi còn lệnh chờ: **đối soát trước, dừng, không gửi lại** (Khoa phát hiện) | 22.3 điều 3, 22.5 | Hỏi sàn theo mã sau reset trả "không có lệnh này", và điều 3 cũ sẽ gửi lại |
| 6 | **Số dư khởi điểm** của từng tài sản; sổ ngân sách bắt đầu từ ngân sách cấu hình, không lấy cả số dư tài khoản; đối soát so (số dư trừ khởi điểm) với sổ | 22.3 điều 13 (+ điều 10, 22.2, 22.5) | Mới phát hiện khi viết log này: Testnet cấp số dư của mọi tài sản mỗi lần đặt lại, nên số dư tài khoản không bao giờ bằng sổ của bot |
| 7 | Bước **T1b**: hiệu chỉnh lại ngưỡng tầng 2 theo cách đo của bot, xong trước T3 | 22.7 | Quyết định R5 câu 3 đã duyệt nhưng không bước nào sở hữu |
| 8 | Ghi chú cho Gemini: mốc thời gian là giờ mở nến vừa đóng, vốn theo giá đóng của nến đó từ chính sàn; tầng 3 bán lỗi thì thử lại mỗi vòng; Testnet có thể làm sàn 60% bắn oan; tầng 5 không nằm trong v5; endpoint `GET /api/v3/order` cần đối chiếu | 22.2, 22.3 (điều 3, 7, 15) | Các chỗ hở nhỏ của review |
| 9 | Script tái lập số "bao nhiêu lần thoát lệnh có giá trị lớn hơn vốn ban đầu" | `scripts/r5_ledger_growth.py` (mới) | Để số trong mục 2.1 chạy lại được |

## 2. Chi tiết

### 2.1 Vì sao giới hạn mỗi lệnh phải theo sổ hiện tại

Bot đưa toàn bộ sổ của một đồng vào mỗi lệnh mua (SPEC 18), nên sổ lớn lên khi có lãi. Chạy `python scripts/r5_ledger_growth.py` (donchian_v21, Train + Validation, 1000 USDT mỗi đồng, chi phí gốc): **166 trên 177 lần thoát lệnh** có giá trị lớn hơn vốn ban đầu, và 161 trên 177 lần vào lệnh. Đây là số trên dữ liệu đã nhìn và có lãi kép từ 2017, nên không phải mô tả một năm Forward; nhưng chỉ cần **một** vòng thắng là lệnh bán vượt 1000 USDT, và với trung vị lợi suất 1 năm khoảng 55% (`doc/r5_report.md`), điều đó gần như chắc chắn xảy ra trong năm đầu.

### 2.2 Hệ số ngày: 2 thay vì 1 (Khoa chốt 2, 2026-12-10)

Bản duyệt đầu ghi tổng mua mỗi ngày tối đa bằng tổng vốn hiện tại (1 lần; con số này do Claude đề xuất lúc hỏi duyệt). Claude ghi 2 lần, vì `forward_registry.yaml` chạy nến giờ và một đồng có thể vào, ra rồi vào lại trong cùng một ngày; khi đó tổng mua của năm đồng có thể gần 2 lần tổng vốn, và 1 lần sẽ làm bot dừng chốt vào một ngày hợp lệ. Mục đích của giới hạn này chỉ là bắt lỗi tính cỡ lệnh (thường sai nhiều lần chứ không vài phần trăm). Hệ số nằm trong cấu hình nên đổi về 1 chỉ là sửa một số và một dòng SPEC.

### 2.3 `clear_fault` (việc 3)

- `KillSwitch.clear_fault(equity) -> bool`: trả `False` và không đổi gì khi không có lỗi; ngược lại chỉ xóa `fault`, giữ `peak`, `warn`, `stop_new`, `hard_stop`, `day_halt`, và dời mốc đầu ngày về `equity` để thời gian máy tắt không bị đo thành "lỗ trong một ngày". Sụt từ đỉnh và sàn tuyệt đối vẫn thấy mọi khoản lỗ.
- Test mới: (a) giữ đỉnh và trạng thái cảnh báo, không lỗi thì không đổi gì, đầu vào sai thì ném lỗi; (b) không mở được chốt 1b và tầng 3, và `rearm` mới là lối ra (đặt lại đỉnh); (c) nghỉ vài ngày rồi `clear_fault` không gây lỗ ngày giả, nhưng mức sụt vẫn hiện trong `drawdown`.
- `reset-books` (Testnet bị đặt lại) vẫn đi kèm `rearm`, vì sổ mới nên đỉnh cũ không còn nghĩa.

## 3. Kiểm tra

- `tests/test_killswitch.py`: 18 qua (15 cũ và 3 mới). Full test (2026-12-10): 191 qua (188 cũ và 3 mới), mất khoảng 88 giây.
- `doc/SPEC.md` giữ CRLF (số dòng CRLF bằng số dòng LF, không ký tự điều khiển lạ); `git diff --ignore-space-at-eol` chỉ có mục 22 và `killswitch.py`, test, script mới.
- **Chưa kiểm:** (a) endpoint tra lệnh theo `origClientOrderId`: trang tài liệu Binance mình đọc chỉ liệt kê tên (Gemini đối chiếu ở T1); (b) Testnet có áp phí bằng BNB hay không, và giá Testnet có khớp thị trường thật không: tài liệu không nói; (c) toàn bộ phần bot (T1) chưa có code, mọi điều khoản mới chỉ được kiểm bằng đọc.

## 4. Quyết định của Khoa (2026-12-10)

1. Hệ số giới hạn ngày: **2** (mục 2.2).
2. Các điều 13 đến 15 và bước T1b: đã đọc lại, giữ như trên. Ghi chú cho v6: ở `live`, nạp hoặc rút tiền giữa chừng làm đối soát lệch mà `reset-books` bị từ chối, nên trước v6 cần quy trình riêng (ví dụ `reset-books` ở `live` khi có file xác nhận).
3. Nếu ổn, bước kế tiếp là prompt cho Gemini viết T1 (kèm mục 3(a) để đối chiếu tài liệu).

## 5. T1: code bot (2026-12-10, commit `d340708`)

- **Cách làm:** Claude viết kế hoạch, Gemini góp ý (thêm: kiểm lệnh đang mở trên sàn, `DryRunExchange` chạy cùng code với Testnet, phần diễn tập tách khỏi sổ chiến lược, không bao giờ dùng lại mã lệnh đã kết thúc, bộ lọc `NOTIONAL`/`MARKET_LOT_SIZE`, phí bằng 0, kline lấy 2 nến), Gemini viết, Claude đọc hết và cho sửa một vòng.
- **File mới:** `src/crypto_bt/bot/` (`config`, `exchange`, `fake_exchange`, `ledger`, `notify`, `runner`, `store`, `__main__`), `configs/bot_dryrun.example.yaml`, `configs/bot_testnet.example.yaml`, `tests/test_bot_*.py` (50 test). Không đụng file đóng băng 18.9. Chạy: `python -m crypto_bt.bot init|run|status|clear-fault|rearm|reset-books|drill --config <file>`.
- **Làm rõ so với SPEC 22.3 điều 3:** khi khởi động lại còn lệnh chờ, bot **tra lệnh theo mã trước** (nếu đã khớp thì ghi sổ, để một lần dừng giữa chừng không bị tính là lệch), rồi mới đối soát; lệnh sàn báo "không có" chỉ được xóa khỏi kho sau khi đối soát qua, và chỉ khi đó mới được gửi lại cùng mã. Lỗi chốt (tầng 4) chặn mọi lệnh trừ lệnh bán hết của tầng 3, và lệnh đó vẫn cần đối soát vòng đó qua.
- **Vòng sửa của Claude:** chỉ báo Telegram khi lỗi chốt **mới** xảy ra (vẫn ghi nhật ký mỗi vòng); `run` lỗi bất ngờ thì báo Telegram; thêm test cho tầng 1b và 2 chặn lệnh mua mới, dữ liệu cũ bỏ qua vòng, che token Telegram.
- **Kiểm tra:** full test 241 qua (191 cũ và 50 mới); `scripts/forward_check.py` sạch (0 lệch); kiểm đột biến: gỡ từng chốt an toàn (gửi lại mù, đối soát, giới hạn cứng, phí lạ, lỗi chặn lệnh, cầu dao chặn mua, lệch đồng hồ, dữ liệu cũ, phí trừ vào đồng cơ sở, che token, `reset-books` ở `live`) thì đều có test hỏng. Chạy thử `dry-run` thật (chỉ đọc API công khai Binance, trên bản sao nến trong thư mục tạm): `init`, 2 vòng `run` (trọng số 0 cả 5 đồng, khớp Forward), diễn tập mua rồi bán 20 USDT BTC, vòng sau đối soát qua.
- **Chưa kiểm:** chưa chạy với Testnet thật (cần khóa của Khoa, bước T3); các chi tiết API Binance (`GET /api/v3/order` theo `origClientOrderId`, mã lỗi, `NOTIONAL` tính theo giá trung bình 5 phút) chỉ dựa trên hiểu biết của Gemini và Claude, chưa đối chiếu tài liệu; Telegram chưa thử gửi thật.

## 6. Sửa theo `t1_feedback.md` và T1b (2026-12-10)

- **2.1:** thêm test `test_second_run_in_same_bar_does_not_step_kill_switch_again`. Đổi guard thành `if True:` thì test hỏng, đúng tiêu chí.
- **3.1:** `order_below_min` chỉ ghi lại khi lượng dust của đồng đó đổi, không ghi mỗi giờ.
- **3.2:** mọi dòng nhật ký đều `fsync`.
- **3.3:** sửa tiêu đề mục 5. **3.4:** không cần sửa.
- **T1b:** `scripts/r5_killswitch_sim.py --tier2`; kết quả ở `r5_report.md` mục 4.4: `donchian_v21` 10,18%, `sma_v21` 11,17%. Khoa chốt 10,18% cho `donchian_v21`; hai cấu hình mẫu đã đổi.

## 7. T2 chạy `dry-run` và sửa bộ đếm bỏ qua vòng (2026-12-11)

- `dry-run` chạy trên máy Khoa từ 2026-12-10 05:47 UTC (tác vụ `crypto-bot-dryrun`, phút 20 mỗi giờ). Cúp điện khoảng 10 tiếng chiều 2026-12-10, bật lại chạy bình thường.
- **Lỗi đã sửa:** vòng cuối trước khi máy tắt bị lỗi mạng thì thời gian máy tắt bị tính vào ngưỡng 24 giờ bỏ qua liên tục, có thể thành lỗi chốt oan. Giờ khoảng cách quá 3 giờ giữa hai lần bỏ qua được trừ ra (22.3 điều 6). Test: `test_machine_off_time_does_not_count_toward_skip_fault`.

## 8. Thử tình huống xấu và sửa hai lỗ hổng (2026-12-11)

- Thử trên `FakeExchange` (bot `dry-run` không bị đụng tới): từ chối lệnh, khớp một phần, hết thời gian chờ, dừng giữa chừng, lệnh treo, khóa bị thu hồi, lệch số dư, rớt sàn vốn; cộng 2.400 vòng lỗi ngẫu nhiên, sổ không lệch với ví lần nào.
- **Lỗi đã sửa 1:** lệnh chiến lược không khớp được (bị từ chối, hết hạn không khớp gì, và tương tự) trước đây chỉ nằm trong nhật ký. Giờ báo mỗi vòng: bán mức `ERROR` (mọi kiểu thất bại), mua mức `WARN` (chỉ khi bị từ chối hoặc không khớp gì). Lệnh bán hết của tầng 3 hết hạn không khớp gì cũng báo.
- **Lỗi đã sửa 2:** `drill` bị từ chối khi cầu dao đang chặn (lỗi chốt hoặc tầng 3: cả hai chiều; tầng 1b và tầng 2: chiều mua); chỉ bán đồng do `drill` mua; chỉ mua bằng USDT ngoài vốn chiến lược. Ở `dry-run` ví giả có đúng vốn chiến lược, nên bot thêm tiền giả riêng cho `drill`.
- Test mới ở cuối `tests/test_bot_execution.py`.
