# v3 Feedback — kết quả xem lại và những chỗ nhỏ cần ghi nhận

> Ngày: 2026-12-07 · Phạm vi: v3 (ML + walk-forward, nến 1 giờ) tại commit `8e47b86` (code ở `41a7572` và `4e2a975`, báo cáo `v3_report.md`)
> Đi kèm: `v3_report.md`, `SPEC.md` mục 17, `v2_1_feedback.md`
> Mục đích: ghi lại những gì mình tự kiểm tra lại và các chỗ còn lại. **Chưa sửa gì trong code hay SPEC.** Các mục đều là đề xuất để Khoa duyệt.

---

## 1. Đã kiểm tra và ổn

- **126 test qua** (chạy trên bản sao riêng, Python 3.12, scikit-learn cài từ `[ml]`).
- **Tái lập kết quả Validation từ cache trống.** Chạy lại `ml_walkforward` (`logit_l2`, H 168, vào 0.60, ra 0.50) trên Validation: lợi nhuận +55.24%, Sharpe 0.8536, sụt tối đa −26.31%, 92 lệnh, **giống từng chữ số** với `runs/20261207T100446Z_ml_walkforward_validation_1h`. Manifest của run gốc ghi commit `4e2a975`, `git_dirty = False`.
- **Đối chứng xáo nhãn tái lập được.** Sáu lần xáo nhãn đầu tiên trùng từng chữ số với sáu giá trị đầu trong `controls.json` (0.421, −0.463, 0.395, 0.943, 0.766, 0.562). Mỗi lần mất khoảng 10 giây, nên 100 lần cho `logit_l2` khoảng 17 phút.
- **Đọc code `ml.py` theo SPEC 17:**
  - Nhãn đúng bằng dấu của $\text{open}_{t+1+H}/\text{open}_{t+1}-1$.
  - Cách ly đúng: hàng huấn luyện chỉ được dùng khi nến nhãn có thời điểm ≤ thời điểm huấn luyện $T$.
  - Lịch huấn luyện lại neo theo ngày tháng và `index[0]`, không theo cuối dữ liệu.
  - Scaler nằm trong `Pipeline` nên chỉ fit trên đoạn huấn luyện.
  - Đặc trưng chỉ dùng thông tin đến hết nến $t$; nến bị lấp bị coi là thiếu khối lượng.
  - `hgb` đặt `early_stopping=False`, cả hai mô hình tất định.
  - Đối chứng xáo nhãn xáo đúng nhãn (theo khối độ dài $H$), giữ nguyên đặc trưng và mặt nạ cách ly, và không đọc hay ghi cache đĩa.
- **Số trong `v3_report.md` khớp run.** Đối chiếu: Sharpe thật 0.85, p95 xáo nhãn 1.27, trung bình 0.48, p-value 0.2, AUC gộp 0.516, DSR 0.75 với N = 9 và 0.11 với N = 144.
- **Holdout chưa chạy** (không có `holdout_lock.json`); git tree sạch.

---

## 2. Bảng tổng hợp

| # | Vấn đề | Mức | Sửa ở đâu | Ảnh hưởng kế hoạch? |
|---|---|---|---|---|
| 1 | Cache dự đoán không gắn phiên bản code: đổi đặc trưng hoặc siêu tham số thì cache cũ vẫn được dùng | **Trung bình** | `ml.py` (`walk_forward_proba`) | Không đổi số hiện tại. Cần sửa trước khi ai chỉnh code ML |
| 2 | Test cắt cụt ở cấp chiến lược chỉ đặt quanh các lần huấn luyện lại, SPEC 17.7 viết "mọi nến" | Thấp | `SPEC.md` 17.7 hoặc thêm test | Không |
| 3 | `v3_report.md` chưa nhắc baseline ngẫu nhiên theo từng coin | Thấp | `v3_report.md` mục 2.2 | Không |
| 4 | Đối chứng giá ngẫu nhiên chỉ 10 lần; cờ "suspicious" bật sai khi n quá nhỏ | Thấp | `cli.py`, `v3_report.md` | Không |

---

## 3. Chi tiết và hướng sửa

### 3.1 Cache dự đoán không gắn phiên bản code (Trung bình)

Tệp cache có đường dẫn `runs/ml_cache/{model}_H{H}_m{min_hist}/{YYYYMM}_{hash tháng}.npy`. Hash tháng là hash chuỗi của dữ liệu (thời gian, OHLCV, `filled`), nên đổi dữ liệu thì cache tự mất hiệu lực. Nhưng **không có gì trong khóa cache phụ thuộc vào code**: `features()`, `labels()`, siêu tham số trong `build_model` (độ sâu, `learning_rate`, `C`, `min_samples_leaf`, ...), `MIN_TRAIN_ROWS`, hay phiên bản scikit-learn.

Hệ quả: nếu ai đó sửa một đặc trưng hoặc một siêu tham số, `validate` vẫn đọc dự đoán cũ từ đĩa và cho ra kết quả của **mô hình cũ**, không báo gì. Điều này nguy hiểm đúng ở chỗ khó thấy nhất: người sửa thấy "kết quả không đổi" và nghĩ thay đổi vô tác dụng.

Hiện chưa gây sai: mình đã chạy lại từ cache trống và ra kết quả giống hệt, tức cache đang khớp code hiện tại.

Hướng sửa: thêm vào đường dẫn cache một chuỗi hash của mã nguồn các hàm `features`, `labels`, `build_model` (qua `inspect.getsource`), của `FEATURE_COLUMNS`, `MIN_TRAIN_ROWS` và của phiên bản scikit-learn. Sửa code (kể cả chỉ sửa comment) sẽ làm mất cache, chỉ tốn thời gian tính lại vài chục giây mỗi cấu hình, an toàn hơn nhiều. Thêm một test: đổi một siêu tham số (gắn tạm bằng patch) phải làm đường dẫn cache đổi.

### 3.2 Test cắt cụt ở cấp chiến lược chưa phủ mọi nến (Thấp)

SPEC 17.7 yêu cầu "cắt cụt tại mọi nến quyết định". Thực tế: test cho **đặc trưng** làm ở mọi nến, còn test cho **chiến lược** (`ml_walkforward`) chỉ đặt các điểm cắt quanh mỗi lần huấn luyện lại (`v3_report.md` mục 1 cũng nói vậy). Điều này vẫn đủ vì hai lý do ghép lại: dự đoán của tháng $M$ chỉ phụ thuộc dữ liệu đến thời điểm huấn luyện $T$ (đã kiểm ở các điểm cắt quanh $T$), còn đặc trưng tại mỗi nến chỉ phụ thuộc dữ liệu đến nến đó (đã kiểm ở mọi nến). Nhưng câu trong SPEC nói mạnh hơn thực tế.

Hướng sửa: sửa câu SPEC 17.7 thành "mọi nến cho đặc trưng, và các điểm quanh mỗi lần huấn luyện lại cho chiến lược", hoặc thêm một test ngẫu nhiên vài chục điểm cắt trong tháng cho chiến lược.

### 3.3 Baseline ngẫu nhiên theo từng coin chưa được nhắc (Thấp)

`validation.json` có baseline ngẫu nhiên theo từng coin (cùng số lệnh và cùng tỷ lệ thời gian giữ vị thế, 1000 lần). Phân vị lợi nhuận của mô hình: **ETH 98.8%, BNB 97.0%, XRP 90.9%, SOL 73.5%, BTC 29.0%**. Báo cáo không nhắc đến các con số này.

Không đổi kết luận, vì đối chứng xáo nhãn là phép thử mạnh hơn (nó giữ nguyên quy trình huấn luyện, chỉ bỏ thông tin), còn baseline ngẫu nhiên chỉ so với việc vào ra ngẫu nhiên. Năm coin lại tương quan mạnh với nhau, nên ba coin ở phân vị cao không phải ba bằng chứng độc lập. Nhưng nên có một dòng, để người đọc thấy mô hình có vẻ tốt hơn vào ra ngẫu nhiên ở vài coin, và vẫn không hơn được mô hình học từ nhãn vô nghĩa.

Hướng sửa: thêm 2 đến 3 câu vào `v3_report.md` mục 2.2.

### 3.4 Đối chứng giá ngẫu nhiên: ít lần chạy và cờ "suspicious" (Thấp)

Đối chứng chuỗi giá ngẫu nhiên chỉ chạy 10 lần: Sharpe trung bình −0.32, độ lệch chuẩn 0.68, nên sai số chuẩn khoảng 0.21. Đủ để nói "không thấy rò rỉ rõ" (nếu có rò rỉ lớn thì Sharpe đã dương), không đủ để loại một rò rỉ nhỏ. Mình chạy thử với n = 1 thì cờ `suspicious` bật `YES` chỉ vì độ lệch chuẩn bằng 0, đó là hiện tượng của n nhỏ chứ không phải dấu hiệu bất thường.

Hướng sửa: (a) khi n dưới 3 thì cờ `suspicious` ghi "không đủ lần chạy" thay vì YES hoặc NO; (b) trong report ghi rõ sai số chuẩn khoảng 0.21 và đối chứng này chỉ bắt được rò rỉ lớn. Chưa cần tăng lên 100 lần, vì chuỗi ngẫu nhiên tổng hợp cho cả quy trình mất thời gian đáng kể.

---

## 4. Có cần v3.1 không

**Không cần một bản v3.1 với kết quả mới.** Không điểm nào trên làm đổi số hay kết luận của v3, và luật dừng (SPEC 17.2) cấm chỉnh mô hình dựa trên kết quả Validation, nên không có gì để "cải thiện" ở phía mô hình.

Chỉ nên làm **một lần sửa nhỏ, không đổi số hiệu**:
1. **3.1** thêm phiên bản code vào khóa cache và một test (quan trọng nhất; nên làm trước khi ai đụng vào code ML, kể cả ở v4 hay hướng quản lý rủi ro).
2. **3.2, 3.3, 3.4** sửa lời trong SPEC và report, và sửa nhỏ cờ `suspicious`.

Tên "v3.1" đã được SPEC 17.3 dành cho mô hình gộp 5 coin hoặc đặc trưng chéo giữa các coin, nên đừng dùng nó cho lần sửa này, tránh lẫn. Đặt tên là "sửa nhỏ sau v3".

Điều **không** nên làm: chạy Holdout cho v3 (đã trượt m3), hoặc thử H = 24 vì lân cận đó có Sharpe 1.26 trên Validation (đúng là cách đốt dữ liệu mà 17.2 cấm).

---

## 5. Prompt giao cho AI viết code (sửa nhỏ sau v3)

> Phạm vi: chỉ mục 3.1 và 3.4 (phần code). Phần tài liệu (3.2, 3.3, và ghi chú sai số chuẩn ở 3.4) do Claude sửa trong `SPEC.md` và `v3_report.md`, **không giao cho AI**. Sau khi AI xong, Claude đọc toàn bộ diff và chạy lại test, giống các lần trước.

```text
Bối cảnh
Repo crypto_bt (Python 3.12). v3 (ML walk-forward) đã xong và đã được review. Nhiệm vụ này là
sửa nhỏ sau v3, KHÔNG làm thay đổi bất kỳ con số kết quả nào. Đọc trước: doc/v3_feedback.md
(mục 3.1 và 3.4), SPEC.md mục 17, src/crypto_bt/ml.py, tests/test_ml.py.

Ràng buộc bắt buộc
- Không đổi: features(), labels(), build_model() (siêu tham số), MIN_TRAIN_ROWS, lịch huấn luyện
  lại, cách ly nhãn, bất cứ thứ gì trong configs/v3_ml.yaml, và bất cứ file nào trong runs/.
- Không chạy --split holdout. Không tạo hay sửa runs/holdout_lock.json.
- Mọi comment, tên biến và commit message bằng tiếng Anh.
- 126 test hiện có phải vẫn qua (trừ test nào buộc phải sửa ở việc 2, hãy nêu rõ test nào).
- Không thêm phụ thuộc mới. sklearn vẫn là phụ thuộc tùy chọn: import lazily, không import ở
  cấp module.

Việc 1: gắn phiên bản code vào khóa cache dự đoán (feedback 3.1)
Vấn đề: đường dẫn cache hiện là runs/ml_cache/{model}_H{H}_m{min_hist}/{YYYYMM}_{hash tháng}.npy.
Hash tháng chỉ phụ thuộc dữ liệu, không phụ thuộc code. Nếu đổi đặc trưng hoặc siêu tham số thì
cache cũ vẫn được dùng.

Yêu cầu:
a) Thêm hàm ml_code_fingerprint() -> str (12 ký tự hex đầu của sha256) tính từ:
   - mã nguồn (inspect.getsource) của features, labels, build_model, training_mask,
     _filled_bool_array;
   - FEATURE_COLUMNS, MIN_TRAIN_ROWS (giá trị hiện tại, đọc mỗi lần gọi, không cache);
   - sklearn.__version__ (nếu không import được sklearn thì dùng chuỗi "no-sklearn", không
     được raise), numpy.__version__, pandas.__version__.
   Chỉ được cache phần băm mã nguồn của các hàm (vì getsource đọc file), phần hằng số và phiên
   bản thư viện phải được đọc lại mỗi lần để test dùng monkeypatch được.
b) Đưa fingerprint vào đường dẫn cache: runs/ml_cache/{model}_H{H}_m{min_hist}_{fingerprint}/...
   và vào memo_key của _PROBA_MEMO. Cache cũ (thư mục không có fingerprint) bị bỏ qua, KHÔNG
   xóa, KHÔNG đọc. Giữ nguyên định dạng .npy, allow_pickle=False, ghi nguyên tử (file tạm rồi
   os.replace) như hiện tại.
c) Cập nhật mọi chỗ khác dựng đường dẫn cache nếu có (ví dụ prepare_shuffle_coin_state gọi
   walk_forward_proba, kiểm tra lại cho chắc).

Test cần có (thêm vào tests/test_ml.py hoặc file mới tests/test_ml_cache_version.py):
 1. Fingerprint ổn định: hai lần gọi liên tiếp cho cùng giá trị.
 2. monkeypatch ml.MIN_TRAIN_ROWS sang giá trị khác -> fingerprint đổi.
 3. monkeypatch ml.FEATURE_COLUMNS (thêm một tên giả) -> fingerprint đổi.
 4. walk_forward_proba với cache_dir=tmp_path: file cache nằm trong thư mục có chứa
    fingerprint; sau khi monkeypatch MIN_TRAIN_ROWS thì lần gọi mới ghi vào thư mục KHÁC và
    không đọc file của thư mục cũ (kiểm tra bằng cách xóa memo qua ml.clear_memo() giữa hai lần).
 5. Hàm băm mã nguồn nhạy với nội dung: tách phần "băm danh sách chuỗi nguồn" thành hàm thuần
    (ví dụ _hash_sources(list[str]) -> str) và test rằng đổi một ký tự trong một chuỗi làm đổi hash.
 6. Hồi quy: kết quả dự đoán với cache trống và với cache đã có giống hệt nhau (test đã có tương
    tự thì giữ nguyên, chỉ cần vẫn qua).

Tiêu chí nghiệm thu việc 1 (phải chạy thật, ghi lại kết quả trong mô tả commit):
   python -m crypto_bt run --strategy ml_walkforward \
     --params '{"H":168,"model":"logit_l2","p_in":0.6,"p_out":0.5}' \
     --split validation --config configs/v3_ml.yaml
   với CRYPTO_BT_ML_CACHE trỏ tới một thư mục MỚI, TRỐNG. Danh mục phải ra đúng:
   total_return 0.5524206822054545, sharpe 0.8536445563689216, max_drawdown -0.26312674322682694,
   num_trades 92. Chạy lần thứ hai (cache đã đầy) phải ra giống hệt từng chữ số.

Việc 2: cờ "suspicious" của đối chứng giá ngẫu nhiên khi số lần chạy quá ít (feedback 3.4)
Vị trí: src/crypto_bt/cli.py quanh dòng 1890 đến 1910 (đoạn tính suspicious), và hai chỗ in ra:
cli.py khoảng dòng 2030 và validation.py khoảng dòng 1144 và 2752.

Vấn đề: với n_runs = 1 thì độ lệch chuẩn bằng 0 và nhánh abs(mean) > 0.5 bật suspicious = True
dù chỉ có một mẫu. Với n_runs < 3 không đủ dữ liệu để kết luận.

Yêu cầu:
a) Khi n_runs < 3: suspicious = None (không phải False, không phải True) và thêm trường
   "note": "insufficient_runs" vào dict kết quả.
b) Khi n_runs >= 3: giữ đúng logic hiện tại (mean > 0 và mean > 2*std/sqrt(n)), kết quả vẫn là bool.
c) Chỗ in ra (cli.py và validation.py): None được in là "n/a (n<3)", True là "YES", False là
   "NO". Báo cáo markdown cũng vậy.
d) Chỗ nào đọc rw["suspicious"] như bool (kể cả tiêu chí m1 đến m5, "verdict", điều kiện
   "all_pass") phải xử lý None mà không lỗi và KHÔNG để None làm trượt hay qua tiêu chí nào
   (đối chứng này chỉ là chẩn đoán).
e) Sửa test đang khẳng định isinstance(..., bool) (tests/test_ml.py khoảng dòng 1081) cho đúng
   với quy tắc mới và thêm test cho n=1, n=2 (None), n=3 và n=10 (bool).

Tiêu chí nghiệm thu việc 2: chạy
   python -m crypto_bt ml-controls --params '{"H":168,"model":"logit_l2","p_in":0.6,"p_out":0.5}' \
     --config configs/v3_ml.yaml --shuffle-runs 3 --random-walk-runs 1
   phải in "suspicious=n/a (n<3)" và kết thúc không lỗi. Đừng chạy với --shuffle-runs lớn, mỗi lần
   xáo nhãn mất khoảng 10 giây.

Giao nộp
- Hai commit riêng (một cho việc 1, một cho việc 2), message tiếng Anh, tham chiếu "v3 feedback 3.1"
  và "v3 feedback 3.4".
- Chạy toàn bộ pytest và ghi số test qua trong mô tả commit.
- Nếu thấy cần đổi bất cứ thứ gì nằm trong "Ràng buộc bắt buộc", DỪNG và hỏi, đừng tự đổi.
```

**Claude kiểm khi nhận diff:** chạy lại toàn bộ test; chạy lại run Validation của cấu hình đã chọn với cache trống và đối chiếu bốn con số ở việc 1; đọc diff để chắc chắn không có thay đổi nào ở `features`, `labels`, `build_model` hay `configs/v3_ml.yaml`; kiểm tra thư mục cache cũ không bị xóa.
