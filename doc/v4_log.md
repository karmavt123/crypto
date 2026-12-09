# Nhật ký thay đổi v4 (sau review kết quả)

> Ngày: 2026-12-09 · Nguồn yêu cầu: `doc/v4_result_feedback.md` (mục 3.1 đến 3.4, prompt ở mục 5) · Người sửa: Claude, theo yêu cầu của Khoa.
> Phạm vi: bốn sửa nhỏ, **không đổi kết quả hay kết luận của v4** (không cấu hình nào qua 21.6). Không chạy Holdout, không đổi `configs/v4.yaml`, không đổi tiêu chí 21.6, không đụng file đóng băng ở SPEC 18.9. Chưa commit.

## 1. Danh sách thay đổi

| # | Việc | File | Lý do |
|---|---|---|---|
| 1 | `v4-holdout` tự tính lại phán quyết 21.6 trên Train và Validation và **từ chối** nếu cấu hình không đủ điều kiện, trước khi chạm vào dữ liệu Holdout hoặc ghi `holdout_lock.json` | `src/crypto_bt/v4.py`, `tests/test_v4.py` | Trước đây lệnh chạy được cho cả `E0`/`E1` đã trượt q2, và khóa một lần sẽ bị đốt oan |
| 2 | Sửa mục 6.2: sai số chuẩn của +15 bps là 9.3 bps (1.6 SE), khoảng tin cậy theo tháng chứa 0; thêm thống kê cả họ Donchian; hạ lời giải thích "giá đi tiếp sau phá đỉnh" | `doc/v4_report.md` | Báo cáo ghi sai SE (6 bps, "2 SE") và đưa một cơ chế mà dữ liệu cả họ không ủng hộ |
| 3 | Thêm vào mục 4 đoạn và bảng khoảng tin cậy khác biệt Sharpe (bootstrap khối có ghép cặp) | `doc/v4_report.md` | Cho người đọc thấy q2 nằm trong nhiễu. Không đổi phán quyết |
| 4 | Sửa câu dự đoán "bật khoảng một nửa thời gian ở mọi giai đoạn" ở 21.4 thành số đo thật (26 đến 70% số giờ) | `doc/SPEC.md` (giữ CRLF) | Tài liệu không nên giữ một dự đoán đã bị đo bác. Không sửa tiêu chí, chỉ sửa câu mô tả |
| 5 | Thêm script tái lập số liệu của mục 2 và 3 | `scripts/v4_diag.py` (mới) | Để các số trong báo cáo chạy lại được: `python scripts/v4_diag.py` |
| 6 | Ghi lại bản review kết quả v4 (đã có sẵn, chưa theo dõi bởi git) | `doc/v4_result_feedback.md` (mới) | Chỉ chỉnh vài số cho khớp với script (xem 3 bên dưới) |

## 2. Chi tiết

### 2.1 Rào `v4-holdout` (việc 1)

- Hàm mới `_require_eligible_for_holdout` trong `v4.py`, gọi từ `holdout_run` sau khi đã qua mọi kiểm tra cũ (cấu hình hợp lệ, git sạch, có `holdout_end`, khóa một lần, dữ liệu 1h và 15 phút phủ tới hết Holdout) và **trước** khi chuẩn bị lát cắt Holdout hay ghi bất cứ file nào.
- Nó gọi `evaluate(...)` cho `train` và `validation` (dùng lại dữ liệu đã nạp) rồi `verdict(...)`. Kết quả tính lại từ dữ liệu, không đọc từ file nào.
- Từ chối bằng `RuntimeError`, thông báo nêu tiêu chí trượt (ví dụ `q2`, hoặc `E1 vs E0`). Cấu hình không có phán quyết cũng bị từ chối.
- Chi phí: thêm khoảng một phút mỗi lần chạy `v4-holdout`.
- Test mới `test_v4_holdout_refuses_config_not_eligible_under_21_6`: (a) `E0` trượt q2: bị từ chối, thông báo có `q2`, chỉ `train` và `validation` được đánh giá, không có `holdout_lock.json` và không có thư mục `*_v4_holdout_*`; (b) `E1` trượt phán quyết E1 so với E0: bị từ chối; (c) qua CLI: mã thoát 1, lỗi trên stderr, không ghi gì; (d) cấu hình không có phán quyết: bị từ chối; (e) cùng dữ liệu nhưng đủ điều kiện: chạy được và lúc đó mới ghi khóa. Test cũ `test_v4_holdout_guardrails_and_one_shot_lock` giữ nguyên logic; từ bước 6 trở đi nó khai báo cấu hình đủ điều kiện (thay `evaluate` và `verdict` bằng bản giả có chủ đích), vì các bước 1 đến 5 kiểm các rào có sẵn và phải bị từ chối trước rào mới.
- Kiểm thật: gọi `_require_eligible_for_holdout` với `verdict` thật trên dữ liệu thật (chỉ Train và Validation): `E0` bị từ chối (trượt q2), `E1` bị từ chối (trượt q2 và E1 so với E0); không có `runs/holdout_lock.json`.
- Giới hạn: các test dùng bản giả của `verdict`; trường hợp "đủ điều kiện thì chạy" chỉ kiểm bằng bản giả vì hiện không cấu hình thật nào đủ điều kiện. Mình chưa chạy `v4-holdout` thật trên Holdout (đúng quy định).

### 2.2 Báo cáo mục 6.2 và mục 4 (việc 2, 3)

Số liệu lấy từ `scripts/v4_diag.py` (seed 42, 2000 lần, khối trung bình 20), chạy ngày 2026-12-09:

- `donchian_v21`, `L15`, Train: 234 lệnh (mua 119, bán 115), trung bình +15.2 bps, độ lệch chuẩn 142 bps, SE 9.3 bps (1.6 SE), khoảng tin cậy theo tháng 95% [−4.2, +36.5] bps.
- `donchian_v21`, `L15`, Validation: 124 lệnh, −4.2 bps, SE 5.5 bps, [−15.5, +8.9] bps.
- Cả họ Donchian của lưới v2.1 (51 cấu hình, đều có ít nhất 30 lệnh): Train trung vị −1.4 bps, 37% bất lợi, `donchian_v21` hạng 6/51; Validation trung vị −5.4 bps, 18% bất lợi, hạng 19/51.
- Khác biệt Sharpe: bảng 6 dòng trong mục 4 của báo cáo (Validation: `E0` − `donchian_v21` −0.16 [−0.75, +0.53]; Train: `E1` − `E0` +0.16 [−0.01, +0.31]; các dòng còn lại trong báo cáo).

### 2.3 SPEC 21.4 (việc 4)

Một câu được thay: "bật khoảng một nửa thời gian ở mọi giai đoạn" thành "bật theo thị trường (đo được 26 đến 70% số giờ tùy đồng và giai đoạn, xem `doc/v4_report.md` mục 5.5)". File vẫn CRLF (954 dòng trước và sau), không có ký tự điều khiển lạ, `git diff --ignore-space-at-eol` chỉ hiện đúng một dòng đổi.

## 3. Điều chỉnh so với bản feedback đầu

Khi chạy lại bằng script, vài số khác chút so với bản review viết trước (do mình từng tự loại 4 lệnh nến lấp và dùng cách lấy mẫu bootstrap khác). Báo cáo dùng số của script; `doc/v4_result_feedback.md` đã sửa cho khớp:

| Số | Trong feedback cũ | Script (dùng trong báo cáo) |
|---|---|---|
| Validation, trượt giá `donchian_v21` | −4.9 bps [−17.9, +8.0] | −4.2 bps [−15.5, +8.9] (khớp con số sẵn có của báo cáo) |
| Train, khoảng tin cậy theo tháng | [−4.2, +36.3] | [−4.2, +36.5] |
| Validation, trung vị cả họ | −5.8 bps, 16% bất lợi | −5.4 bps, 18% bất lợi, hạng 19/51 |

Không số nào đổi kết luận.

## 4. Kiểm tra

- Test: **173 qua** (26 ML, 135 test còn lại, 12 test v4: 11 cũ cộng 1 mới), môi trường Python 3.12 mới. Trước sửa là 172.
- `git diff --ignore-space-at-eol --stat`: chỉ `doc/SPEC.md` (1 dòng), `doc/v4_report.md`, `src/crypto_bt/v4.py`, `tests/test_v4.py`; file mới chưa theo dõi: `doc/v4_log.md`, `doc/v4_result_feedback.md`, `scripts/v4_diag.py`.
- Không file đóng băng 18.9 nào đổi. Không có `runs/holdout_lock.json`.
- `scripts/v4_diag.py` chạy được cả hai phần và các số bảng Sharpe trùng với số mình đã tính trước đó ở cả 6 dòng.

## 5. Chưa kiểm được

- Chưa chạy `v4-holdout` thật trên Holdout (cố ý). Nhánh "đủ điều kiện" chỉ kiểm bằng bản giả vì chưa có cấu hình thật nào đủ điều kiện.
- `scripts/v4_diag.py` dùng lại code v4 (trọng số, giá khớp, bộ chạy danh mục), nên nó kiểm bootstrap và thống kê, không kiểm độc lập lại phần mô phỏng; phần đó đã được tính lại độc lập ở lần review trước (E0, E1, `L15`).
- `scripts/forward_check.py` vẫn cần mạng để chạy; không chạy ở đây.
