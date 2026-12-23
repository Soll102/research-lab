# QA-01 · Đối chiếu số đo bài viết

Từ `python-app/`, chạy `python -I -B -m pytest -q tests/test_article_measurement_receipt.py`
(pytest, NumPy). Test tự tạo phiếu và bộ lưu trữ giả, không dò dữ liệu qua biến môi trường.
Hai câu hỏi, hai lượt, ba chuyên gia; bảng đầu vào của `core.crew_results.render` được
đếm tay, độc lập với phép dựng lại từ phiếu. S1 giữ hòa, S2 loại cặp có hòa. Hai đầu
khoảng bootstrap tương ứng với lấy lặp toàn câu thứ nhất hoặc toàn câu thứ hai.

| Ca cũ và ca chạy lại | Điều phải phát hiện |
|---|---|
| `none` | Đúng cả 8 ô và 9 cột, chấp nhận tỷ lệ đúng |
| `coherent_wrong_counts` | Đổi mẫu số và tính lại % vẫn không khớp phiếu |
| `swapped_group` | Đổi nhóm, trùng khóa |
| `missing_cell` | Thiếu Human/human, lượt 2, S2 |
| `bad_fraction` | `a/n (p%)` sai |
| `bad_inverse` | `p% (a/n)` sai |
| `bad_verbal` | `a agreeing comparisons out of n eligible (p%)` sai, có dấu phân cách hàng nghìn |

## Lịch sử — lệnh riêng, chỉ đọc, ngoại tuyến

```powershell
python -I -B -X utf8 benchmarks/replication/measurement_history.py --root '<thu-muc-da-duyet>' --manifest-sha256 '<sha256-da-duyet>'
```

Dùng bản sao được duyệt ngoài Git. Lấy SHA-256 của **chính các byte** `measurement_manifest.json`
từ nguồn tin cậy độc lập, không tự tin cậy hash tính lại từ gói đang kiểm. Manifest ở gốc có dạng
`{"schema":1,"files":{"run/05_results.json":"<sha256>",...}}` (đường dẫn tương đối dùng `/`,
SHA-256 hex thường). Liệt kê **tất cả** các tệp dưới đây, không liệt kê chính manifest:

- `source_manifest.json` và mọi `files[].path` của nó, gồm `data/human_judgments.jsonl` và `data/gpt4_pair_judgments.jsonl`.
- Trong `run/`: `00_workspace_inputs.json`, `04_experiment.py` (chỉ băm), `04c_code_conformance.json`, `05_results.json`, `08_report.md` và `lab_independent_verification.json`.
- Với từng mục trong `00_workspace_inputs.json`: `<path>`, `run/<snapshot>` và `workdir/<snapshot>`. Không dùng `workdir` tuyệt đối cũ trong kết quả.

Bắt buộc có metadata kiểm chứng độc lập đã duyệt (`all_checks_pass`, `bindings` của mã,
kết quả, danh sách đầu vào và 8 `cells[].fresh_measurements`). Đối chiếu lại từ phiếu,
5.000 lần lấy mẫu theo câu hỏi, seed `20261106`. Không tạo lại receipt, không chạy mã lưu trữ.
`0` = báo cáo và 7 ca đạt; `1` = sai kết quả/bài viết/hồi quy; `2` = `blocked` nếu thiếu,
sai hash hoặc không đủ bằng chứng. Test bộ giả không chứng nhận bộ lịch sử thật.
