# T1 (bot Testnet, SPEC mục 22) Feedback: kết quả xem lại và việc cần sửa trước T2

> Ngày: 2026-12-10 · Phạm vi: commit `d340708` (`src/crypto_bt/bot/`, `tests/test_bot_*.py`, `configs/bot_*.example.yaml`, `doc/SPEC.md` mục 22, `doc/v5_log.md`). Mình xem độc lập, chưa sửa gì trong repo.
> Đi kèm: `SPEC.md` mục 22, `v5_log.md`, `r5_report.md`
> Kết luận ngắn: **không có lỗi gây mất tiền, không có việc nào chặn T1b.** Có 1 việc nên làm trước T2 (mục 2.1), còn lại là việc nhỏ hoặc ghi lại cho T2 và v6.

---

## 1. Đã kiểm tra và ổn

- **241 test qua** (191 cũ + 50 mới), chạy cả bộ trên Python 3.12, khoảng 96 giây.
- **File đóng băng (SPEC 18.9) không đổi:** diff `4b7f5ee..HEAD` của `strategies/`, `ml.py`, `engine.py`, `portfolio.py`, `metrics.py`, `timeframe.py`, `forward.py`, `data.py` đều rỗng.
- **Bí mật:** `git grep` không thấy secret hard-code; `key_file` bắt buộc nằm ngoài repo (có test); journal, state và Telegram đều che secret (có test); `data/bot/` nằm trong `.gitignore`.
- **Khớp SPEC mục 22 (đọc code, đối chiếu từng điểm):**
  - Mode quyết định URL, gắn cứng; `base_url` trong YAML bị từ chối. Key Testnet và key live dùng biến môi trường khác nhau.
  - `live` cần `--live-confirmed` và file chứa đúng câu xác nhận. `reset-books` và `drill` bị chặn ở live.
  - Lệnh pending được ghi xuống đĩa **trước** khi gửi. Timeout hoặc 5xx thì query theo `origClientOrderId`, không gửi lại mù. "Not found" chỉ được xoá sau khi reconcile qua (trường hợp Testnet reset). Lệnh đã kết thúc thì ID mới (attempt counter).
  - Giới hạn chỉ áp lên lệnh **mua** (1.05x giá trị ledger mỗi lệnh, 2x equity mỗi ngày UTC); bán và flatten tier 3 không bị giới hạn; vượt ngưỡng thì latch fault.
  - Phí tính bằng asset lạ (ngoài base/quote của cặp) thì latch fault. Baseline số dư theo từng asset.
  - Kiểm tra data (liên tục, đúng bar, NaN, lệch giá, lệch đồng hồ quá 5 giây) cho ra "bỏ qua vòng, không latch"; quá 24 giờ liên tục thì latch.
  - Kill switch step một lần mỗi bar, dùng giá đóng của sàn giao dịch, trước khi đặt lệnh. `clear-fault` và `rearm` tách đúng như đã duyệt.
- **Mutation check:** sửa lần lượt 18 guard quan trọng trên bản sao, chạy lại 50 test bot: **17/18 bị test bắt.** Danh sách đã bắt: reconcile mismatch, phí lạ, giới hạn lệnh, giới hạn ngày, hard limit, flatten tier 3, fault chặn lệnh, `allow_new`, data cũ, lệch đồng hồ, skip 24 giờ, lệch giá, tái dùng ID, `--live-confirmed`, key trong repo, `reset-books` ở live, xoá pending "not found". Một cái sống sót, xem 2.1.

## 2. Việc nên sửa trước T2

### 2.1 Thêm test cho guard "step kill switch một lần mỗi bar" (chỉ cần thêm test, chưa cần đổi code)

`runner.py` khoảng dòng 1127: `if state.get("last_stepped_bar_utc") != bar_iso:`. Khi mình đổi dòng này thành `if True:`, **cả 50 test bot vẫn qua**, tức guard này chưa có test nào giữ. Nếu bot bị chạy lại hai lần trong cùng một bar (restart, Task Scheduler chạy đè), kill switch sẽ step hai lần với cùng một bar. Mình chưa phân tích hậu quả cụ thể của lần step thứ hai, nên cũng không nói được nó vô hại.

Cần: một test chạy `run` hai lần trong cùng một bar, rồi kiểm tra:
- journal chỉ có **một** sự kiện `kill_switch_step` cho bar đó;
- trạng thái kill switch (peak, mốc đầu ngày, các latch) sau lần chạy thứ hai **giống hệt** sau lần thứ nhất, kể cả khi giá đóng nhận được ở lần hai khác lần một.

Tiêu chí xong: đổi dòng 1127 thành `if True:` thì test này phải **fail**.

## 3. Việc nhỏ, làm cũng được, để sau cũng được

- **3.1 Nhiễu journal khi chỉ còn dust.** Khi target = 0 mà chỉ còn lượng dưới mức tối thiểu của sàn, mỗi giờ mỗi coin ghi một sự kiện `order_below_min` (3 chỗ trong `runner.py`, dòng khoảng 1225, 1274, 1319). Không gây hại, chỉ làm journal dày lên. Gợi ý: chỉ ghi lần đầu cho mỗi (coin, mức dust), hoặc ghi mức DEBUG.
- **3.2 Journal chỉ `flush`, không `fsync`** (`store.py` khoảng dòng 205). Mất điện đột ngột có thể mất vài dòng cuối của journal. State và lệnh pending thì ghi nguyên tử có `fsync` nên không bị ảnh hưởng. Gợi ý: `fsync` riêng cho các sự kiện quan trọng (đặt lệnh, fault).
- **3.3 `doc/v5_log.md` mục 5:** tiêu đề còn ghi "chưa commit" dù đã commit ở `d340708`.
- **3.4 `cmd_drill`** không đi qua reconcile hay kill switch. Chấp nhận được vì drill chỉ chạy ngoài live và dùng bucket riêng; chỉ ghi lại để biết.

## 4. Ghi lại cho T2 và v6 (không phải sửa code)

- **Thứ tự lịch chạy ở T2:** bot đọc nến trong `data/forward`, nên phải chạy sau `forward-update` vài phút (gợi ý chênh 5 đến 10 phút). Chạy trước thì bot skip với `forward_data_stale` (không latch, nhưng mất vòng đó).
- **Flatten tier 3 cần reconcile qua trong vòng đó** (chủ ý, có trong `v5_log`). Nếu reconcile hỏng đúng lúc đã chạm sàn thì bot không bán được. v6 cần có cách flatten thủ công.
- **Mọi latched fault chặn cả lệnh bán của chiến lược** (chỉ flatten tier 3 được miễn). Vị thế mở sẽ nằm nguyên cho tới khi `clear-fault`. Có cờ `flatten_on_fault`, mặc định false; ở Testnet nên giữ false.
- **Đổi vốn ở `live`:** `reset-books` bị chặn ở live, nên trước v6 phải có quy trình đổi vốn riêng (đã ghi ở `v5_log` mục 4, nên thêm 1 dòng vào hàng v6 của SPEC 22.6).

## 5. Chưa kiểm được

- **Hành vi Testnet thật** (cần key ở T3): `GET /api/v3/order` theo `origClientOrderId` (mock có test, endpoint chưa đối chiếu docs), giá trung bình 5 phút của NOTIONAL, mã lỗi thật, phí BNB trên Testnet, độ thật của giá Testnet.
- **Telegram:** chưa gửi thật.
- **`fake_exchange.py`:** mình chỉ xem phần xử lý trùng `clientOrderId` (đúng ngữ nghĩa Binance: chỉ từ chối khi lệnh cũ còn mở), chưa đọc hết file.
- **Log vòng review trước:** `v5_log.md` mục 5 nói đã có một vòng review và mutation test của Claude, nhưng mình không thấy vòng đó; review này là độc lập.
