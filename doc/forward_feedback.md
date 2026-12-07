# Forward test (SPEC 18, bước F1) Feedback — kết quả xem lại và việc cần sửa trước khi bắt đầu

> Ngày: 2026-12-08 · Phạm vi: `src/crypto_bt/forward.py`, `tests/test_forward.py`, `configs/forward_registry.yaml` và phần nối vào `cli.py`. Tất cả **chưa commit** lúc xem; `data/forward/` chưa tồn tại (đồng hồ Forward chưa bắt đầu).
> Đi kèm: `SPEC.md` mục 18, `v3_feedback.md`
> Mục đích: ghi lại những gì mình tự kiểm tra và các chỗ còn lại. **Chưa sửa gì trong code.** Mục 2.1 cần sửa **trước** `forward-init`.

---

## 1. Đã kiểm tra và ổn

- **148 test qua** (cả bộ, chạy trên bản sao riêng, Python 3.12; riêng `test_forward.py` là 13 test).
- **Khớp SPEC mục 18:**
  - Dữ liệu forward nằm trong `data/forward/`, không ghi vào `data/processed/` (có test).
  - Chỉ nhận nến đã đóng (có test); chạy lặp lại không đổi gì (có test); bù khoảng trống cho kết quả giống chạy liên tục (có test).
  - Một coin lỗi không làm hỏng các coin khác (có test).
  - Mỗi lần cập nhật kiểm tra các nến cũ không bị đổi (`_assert_prefix_unchanged`).
  - Mô phỏng dùng đúng `engine.run`, cùng phí và trượt giá của registry, bắt đầu ở trạng thái phẳng; vị thế đầu của buy and hold vào ở giá mở nến kế tiếp (có test).
  - Báo cáo có cổng h1 đến h4 (dùng chính hàm `holdout_gate` của v2.1), thời gian giữ vị thế, cảnh báo mẫu nhỏ dưới 30 lệnh, và bootstrap so với buy and hold cùng độ biến động **chỉ tính từ ngày 92** (có test).
  - Báo cáo ghi nhãn "thông tin, không phải cổng", N = 4 (không tính `bh`), và quy tắc "không chọn người thắng" ở mục "Reading Rule".
- **Registry khớp bảng 18.2** (`donchian` 720/336/0, `sma_cross` 24/1200/0.01, `rsi_mr` 24/25/50, `ml_walkforward` `logit_l2` H 168 vào 0.6 ra 0.5, phí 0.1% và trượt giá 0.05% mỗi chiều).
- **`init` chặn đúng:** từ chối khi `state.json` đã có, và từ chối khi registry chưa được commit trong git.

---

## 2. Bảng tổng hợp

| # | Vấn đề | Mức | Sửa ở đâu | Cần làm trước init? |
|---|---|---|---|---|
| 1 | Khóa registry bằng hash byte thô: đổi xuống dòng LF/CRLF làm `forward-update` từ chối chạy dù không ai sửa registry | **Trung bình** | `forward.py` (`registry_sha256`) | **Có** |
| 2 | Đường dẫn mặc định đều tương đối, Task Scheduler phải đặt thư mục chạy đúng | Thấp | hướng dẫn F2 | Không, nhưng phải có trước khi đặt lịch |
| 3 | Cache ML mỗi giờ ghi thêm một file nhỏ cho tháng hiện tại | Thấp | không cần sửa ngay | Không |
| 4 | Commit từ VM sẽ thấy cả file đổi (CRLF), `cli.py` | Thấp | cách commit | Không |

---

## 3. Chi tiết và hướng sửa

### 3.1 Khóa registry bằng hash byte thô (Trung bình)

`registry_sha256(path)` gọi `data.file_sha256`, tức hash **từng byte** của file. `forward-init` ghi hash đó vào `state.json`, và mọi lần `forward-update` hoặc `forward-report` so lại; khác thì **từ chối chạy** (SPEC 18.3).

Mình thử: cùng một nội dung registry, một bản kết thúc dòng bằng LF và một bản bằng CRLF cho hash khác nhau (`3eb2b09dba...` so với `5ceaab00c2...`), trong khi YAML đọc ra **giống hệt** nhau. Repo này đã có sẵn tình huống như vậy: trên máy của Khoa, `cli.py` và `SPEC.md` đang ở dạng CRLF còn bản trong git là LF (Git trên Windows tự chuyển khi checkout). Nếu `forward_registry.yaml` bị chuyển như vậy sau khi đã `init` (checkout, pull, đổi nhánh, hay mở và lưu bằng trình soạn thảo Windows), `forward-update` sẽ báo "registry bị sửa" và dừng, dù không ai đổi gì. Dưới Task Scheduler thì không ai thấy; dữ liệu không mất vì lần sau tự bù, nhưng logger dừng im lặng cho đến khi có người để ý, và để "sửa" thì phải gỡ khóa, đúng điều khóa này sinh ra để ngăn.

Hướng sửa: băm sau khi chuẩn hóa xuống dòng (đổi `\r\n` và `\r` đơn lẻ thành `\n`). Hash vẫn đổi khi nội dung đổi, nhưng không đổi khi chỉ khác kiểu xuống dòng. Phải làm **trước** `forward-init`, vì `init` ghi hash vào `state.json`; đổi cách băm sau đó thì state cũ không còn khớp. Hiện chưa có `data/forward/` nên không cần chuyển dữ liệu cũ.

### 3.2 Đường dẫn tương đối (Thấp)

`data/forward`, `runs/ml_cache` và lệnh `git` (kiểm tra "registry đã commit", lấy commit hash) đều dùng đường dẫn tương đối theo thư mục chạy. Dưới Task Scheduler, nếu "Start in" không phải thư mục gốc repo thì dữ liệu ghi sai chỗ hoặc `init` báo registry chưa commit. Không phải lỗi code; cần ghi rõ trong hướng dẫn F2: "Start in" = `D:\Projects\crypto`, và dùng đúng Python của môi trường đã cài `pip install -e .[ml]`.

### 3.3 Cache ML tích tụ (Thấp)

Mỗi lần cập nhật, dữ liệu của tháng hiện tại thêm một nến nên hash tháng đổi, `ml_v3` huấn luyện lại tháng đó (khoảng 6 giây mỗi coin) và ghi một file `.npy` nhỏ (vài KB) mới. Khoảng vài nghìn file nhỏ mỗi tháng. Không sai và vô hại ở quy mô này. Nếu sau này muốn gọn thì xóa các file cache của tháng hiện tại trước khi chạy; chưa cần làm.

### 3.4 Cách commit (Thấp)

Diff thật của `cli.py` chỉ khoảng 88 dòng (thêm ba lệnh `forward-init`, `forward-update`, `forward-report`). Nhưng nhìn từ VM (không bật tự chuyển xuống dòng) sẽ thấy cả file đổi. Hãy commit từ Git trên Windows. Muốn kiểm tra diff thật thì dùng `git diff --ignore-space-at-eol`.

---

## 4. Thứ tự đề xuất

1. **3.1** sửa hash registry (prompt ở mục 5).
2. Commit: `forward.py`, `tests/test_forward.py`, `cli.py`, `configs/forward_registry.yaml`, `SPEC.md` mục 18, từ Git trên Windows.
3. `forward-init`, rồi `forward-update` chạy tay một lần, xem `data/forward/update_log.jsonl`.
4. Đặt Task Scheduler chạy mỗi giờ, phút 10, với "Start in" như 3.2. Sau 1 đến 2 ngày, kiểm tra `update_log.jsonl` và `forward-report` thử.
5. Báo cáo định kỳ mỗi tháng (F4).

---

## 5. Prompt giao cho AI viết code (sửa hash registry)

> Phạm vi: chỉ mục 3.1. Phần tài liệu (câu mô tả trong SPEC 18.3) do Claude sửa. Sau khi AI xong, Claude đọc diff và chạy lại test.

```text
Bối cảnh
Repo crypto_bt (Python 3.12). Module src/crypto_bt/forward.py (Forward test, SPEC mục 18) đã xong
nhưng chưa commit và CHƯA chạy forward-init, nên chưa có thư mục data/forward/. Nhiệm vụ này sửa
một lỗi nhỏ trước khi bắt đầu. Đọc trước: doc/forward_feedback.md (mục 3.1), doc/SPEC.md mục 18.

Vấn đề
registry_sha256(path) hiện băm byte thô của file registry (data.file_sha256). Cùng nội dung nhưng
khác kiểu xuống dòng (LF so với CRLF, do Git trên Windows tự chuyển) cho hash khác nhau, nên
forward-update và forward-report từ chối chạy vì tưởng registry đã bị sửa.

Ràng buộc bắt buộc
- Chỉ đổi cách tính hash registry và test liên quan. Không đổi: logic update, simulate, report,
  load_registry, cấu trúc state.json, nội dung configs/forward_registry.yaml, bất cứ file nào
  trong runs/ hay data/.
- Không chạy forward-init, không tạo thư mục data/forward/ thật (test dùng tmp_path).
- Mọi comment, tên biến và commit message bằng tiếng Anh.
- Toàn bộ test hiện có (148) phải vẫn qua.

Yêu cầu
a) registry_sha256(path): đọc byte của file, thay mọi b"\r\n" bằng b"\n" rồi thay b"\r" còn lại
   bằng b"\n", rồi sha256 trên kết quả. Giữ chữ ký hàm và kiểu trả về (chuỗi hex 64 ký tự).
   Ghi một docstring ngắn nói lý do (Windows line-ending conversion).
b) Chỗ nào khác trong forward.py hoặc cli.py tính hash registry cho state hoặc so sánh thì phải
   dùng cùng hàm này (kiểm tra bằng grep, đừng tạo hàm băm thứ hai).

Test cần có (trong tests/test_forward.py):
 1. Cùng nội dung, một file LF và một file CRLF (và một file trộn CR đơn lẻ) cho CÙNG hash.
 2. Đổi một ký tự nội dung (không phải xuống dòng) cho hash KHÁC.
 3. Hồi quy mức tích hợp: forward-init với registry LF (dữ liệu giả nhỏ như các test hiện có),
    sau đó ghi đè file registry thành CRLF với cùng nội dung, rồi update() KHÔNG raise.
 4. Sau init, sửa một tham số thật trong registry (ví dụ n_entry 720 thành 721) thì update()
    raise đúng RuntimeError "Registry SHA-256 mismatch" (test này có thể đã tồn tại, giữ nguyên
    và đảm bảo vẫn qua).

Tiêu chí nghiệm thu (chạy thật, ghi lại kết quả trong mô tả commit)
- pytest toàn bộ: số test qua phải là 148 cộng thêm số test mới, 0 lỗi.
- Một đoạn Python ngắn: tạo hai bản của configs/forward_registry.yaml (một LF, một CRLF) trong
  thư mục tạm, in ra hai hash và xác nhận bằng nhau.

Giao nộp
- Một commit, message tiếng Anh, tham chiếu "forward feedback 3.1".
- Nếu thấy cần đổi bất cứ thứ gì nằm trong "Ràng buộc bắt buộc", DỪNG và hỏi.
```

**Claude kiểm khi nhận diff:** chạy lại toàn bộ test; xác nhận hash LF và CRLF của registry thật bằng nhau; đọc diff để chắc chắn chỉ `registry_sha256` và test bị đổi; kiểm tra `state.json` vẫn dùng đúng hàm này.
