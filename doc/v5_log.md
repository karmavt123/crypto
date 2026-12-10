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

- `tests/test_killswitch.py`: 18 qua (15 cũ và 3 mới). Full test: xem mục 4.
- `doc/SPEC.md` giữ CRLF (số dòng CRLF bằng số dòng LF, không ký tự điều khiển lạ); `git diff --ignore-space-at-eol` chỉ có mục 22 và `killswitch.py`, test, script mới.
- **Chưa kiểm:** (a) endpoint tra lệnh theo `origClientOrderId`: trang tài liệu Binance mình đọc chỉ liệt kê tên (Gemini đối chiếu ở T1); (b) Testnet có áp phí bằng BNB hay không, và giá Testnet có khớp thị trường thật không: tài liệu không nói; (c) toàn bộ phần bot (T1) chưa có code, mọi điều khoản mới chỉ được kiểm bằng đọc.

## 4. Quyết định của Khoa (2026-12-10)

1. Hệ số giới hạn ngày: **2** (mục 2.2).
2. Các điều 13 đến 15 và bước T1b: đã đọc lại, giữ như trên. Ghi chú cho v6: ở `live`, nạp hoặc rút tiền giữa chừng làm đối soát lệch mà `reset-books` bị từ chối, nên trước v6 cần quy trình riêng (ví dụ `reset-books` ở `live` khi có file xác nhận).
3. Nếu ổn, bước kế tiếp là prompt cho Gemini viết T1 (kèm mục 3(a) để đối chiếu tài liệu).
