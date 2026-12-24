# Đánh giá Labs ngày 24/12/2026

**[Tra cứu từng nút và chức năng](2026-12-24-labs-controls.md)** có 162 mục trong 14 nhóm, kèm quyết định giữ, phát triển hoặc bỏ cách hiển thị hiện tại. Lượt kiểm tra bổ sung phát hiện Copy lấy cả phần nguồn đã ẩn trong Evidence Ledger và BibTeX bị khóa sau khi mở lại bản sửa. Ưu tiên sửa Copy cùng L1 và L2.

**Khuyến nghị giữ Labs ở giai đoạn thử nghiệm có người duyệt.** Ưu tiên bảo vệ bản gốc, sửa thông tin xác nhận gửi và khôi phục run. Về chất lượng AI, việc đáng làm nhất là phát hiện câu thiếu bằng chứng ngay sau khi viết. Ở bản thảo từ kết quả đã kiểm tra, 24 trong 32 nhận định được giao đánh giá không có đoạn nguồn nào mà bộ kiểm tra cho phép sử dụng.

Phạm vi là Labs desktop trong `python-app`, từ thiết lập tới xuất bản thảo. Đã đối chiếu hai tài liệu cục bộ `2026-12-22-senior-review.md`, `2026-12-23-research-lab-plan.md` và [nhật ký chung](WORKFLOW_PROGRESS.md). Mốc mã được rà soát là `8d5f7cc`. Lần đo tiếp theo trên `8406d55` chỉ khác nhật ký. Các liên kết mã trỏ tới phiên bản đã đọc. Báo cáo này chưa sửa mã ứng dụng.

## 1. Kết luận theo thứ tự cần xử lý

| Mức | Vị trí | Hậu quả quan sát được | Cần đạt sau khi sửa |
|---|---|---|---|
| P0 · L1 | Review → Polish | Run chỉ đọc vẫn bị ghi. Phạm vi gửi cho người phản biện AI rộng hơn mô tả | Không ghi hay gửi từ run không đủ quyền. Xác nhận đúng nội dung của cả hai bước |
| P0 · L2 | Setup → Start | Dự án khảo sát hiển thị không tìm bên ngoài dù bật tìm web. Khi dựng bản xem trước lỗi, UI vẫn khởi động worker | Một cấu hình hiệu lực từ lúc xác nhận đến lúc gửi. Thiếu xác nhận bắt buộc thì dừng |
| P1 · L3 | Saved runs → Restore | Tạo được nhánh nhưng không tìm thấy trong danh sách. Tiếp tục trực tiếp vướng tệp đầu vào | Nhánh xuất hiện, có định danh riêng và danh sách cần đối chiếu để tiếp tục |
| P1 · L4 | Saved runs → Resume | Chỉ còn duyệt vẫn cần quota. Cùng nút có thể khởi động đánh giá AI ở trạng thái khác | Ghi quyết định cục bộ và tiếp tục có chi phí là hai hành động riêng |
| P1 · L5 | Write from results | Quyền mặc định có thể không đủ cho bước sau. 24/32 câu trong mẫu không có đoạn nguồn hợp lệ | Phát hiện sớm quyền thiếu và câu chưa thể kiểm chứng, giữ quyền tối thiểu |
| P1 · L6 | Progress → Review → Writing evaluation | Khó truy từ quyết định duyệt tới từng câu có vấn đề, có tệp được chỉ dẫn nhưng không được liệt kê | Mỗi vấn đề có vị trí, lý do và cách xử lý trên đúng phiên bản |
| P2 · L7 | More → Saved runs | Mở danh sách 250 run có p95 1.631 ms từ source. Tìm theo cuối câu hỏi dài bị hụt | Đo lại p95 ≤ 500 ms trên gói chuẩn, tìm được cả phần cuối câu hỏi |

P0 là điều kiện cần trước khi dùng với tài liệu nhạy cảm. P1 ảnh hưởng khả năng hoàn tất, tiết kiệm lượt gọi và độ tin cậy khoa học. P2 ảnh hưởng thao tác khi lịch sử lớn. Mức ưu tiên là đánh giá kỹ thuật của đợt này.

## 2. Bằng chứng từ hai workflow

Đợt này dùng Qt offscreen, worker mô phỏng và phát lại bước truy xuất nguồn cục bộ. Số liệu model bên dưới lấy từ **các lượt API miễn phí đã chạy trước đó** trong [nhật ký](WORKFLOW_PROGRESS.md). Không phát sinh yêu cầu API mới. Không cộng phiên tiếp tục vào số lũy kế lần nữa.

| Hồ sơ | Yêu cầu và token lũy kế | Đã đánh giá trên số được giao | Câu có đoạn nguồn ứng viên | Kết luận từ hồ sơ |
|---|---|---|---|---|
| Research a topic · survey4 · `a1506a9` | 71 · 428.939 | 93/93 | 93/93 | 62 được hỗ trợ, 28 chưa chắc chắn, 3 bị đánh giá mâu thuẫn. 3/24 nhóm còn lỗi định dạng hoặc ràng buộc. Cờ hoàn tất kiểm tra vẫn tắt |
| Write from results · paper4 · `56ce885` | 77/80 · 380.271 | 28/32 | 8/32 | 8 được hỗ trợ. 4 câu chưa đánh giá, 27 vấn đề. Đã lưu bài sau hai vòng sửa |
| Đánh giá riêng cùng bản paper4 · audit4d → audit4e · `57fb098` | 11/16 · 15.288 token đã biết, có 2 lần hết thời gian | 32/32 | 8/32 | 8 được hỗ trợ, 24 chưa chắc chắn. Đã khôi phục đủ kết quả đánh giá. Bản thảo vẫn cần duyệt |

**Cách đọc.** Đếm trên các câu do hệ thống chọn. Một câu có thể chứa nhiều nhận định. Cột có đoạn nguồn chỉ nói bộ chọn trả ít nhất một đoạn hợp lệ để xem xét. Nhãn do quy trình tự động tạo, chưa có đối chiếu độc lập để suy ra độ chính xác khoa học. Ở survey4, 34 vấn đề gồm 31 câu và 3 nhóm chưa hợp lệ. Ở paper4, các câu chưa có kết quả được giữ ở trạng thái bất định. Tránh cộng thêm bốn câu này vào 24. Hai hồ sơ paper4 và audit4e dùng cùng bản thảo.

**Cách kiểm chứng.** Đọc loại bài từ manifest, đối chiếu mã băm văn bản với hồ sơ, so khớp danh sách câu, vị trí và phần bài. Dùng lại [cách chia nhóm của workflow](../python-app/core/crew_graph.py#L1448) và [bộ chọn trích đoạn](../python-app/core/crew_evidence.py#L152), bốn câu mỗi nhóm, tối đa 12 đoạn mỗi câu và giới hạn 18.000 ký tự cho bảng trích đoạn mỗi nhóm. Đếm riêng theo nhãn và tình trạng liên kết. Không chấm lại nội dung bằng model. Số liệu này đủ để xác định nút thắt trên hai mẫu, chưa đại diện mọi chủ đề hoặc model.

### L5 · Tại sao đánh giá đủ mà bài chưa tốt hơn

- **Write from results.** Nguồn của bài mẫu gồm hai quan sát và một bản ghi điều kiện thử. Cả 8 câu có liên kết quan sát hoặc lần thử đều nhận được đoạn ứng viên. Cả 24 câu còn lại thiếu liên kết cục bộ và nhận 0 đoạn ứng viên, kể cả sau khi hoàn tất đánh giá lại. Hai trong tám nhóm không có bất kỳ đoạn hợp lệ nào.
- [Bộ chọn câu](../python-app/core/crew_claims.py#L123) đưa cả câu chứa một chữ số vào diện kiểm tra. Chữ số có thể thuộc mã thí nghiệm, mô tả cấu hình, phép tính hoặc câu giới hạn kết luận. [Quy tắc viết](../python-app/core/crew_research.py#L19) yêu cầu giữ mã quan sát bên cạnh số đo gốc và cấm gắn nhầm mã vào suy diễn. [Bộ chọn nguồn](../python-app/core/crew_evidence.py#L166) loại nguồn cục bộ khi thiếu liên kết rõ ràng. Đây là lý do cần phân loại câu trước khi kiểm tra.
- [Vòng gọi đánh giá](../python-app/core/crew_graph.py#L1593) vẫn có đường gọi model khi danh sách đoạn rỗng. Quy tắc ràng buộc bằng chứng đúng và nên giữ. Gọi lại cùng câu với cùng tập nguồn rỗng không thể biến nó thành một kết luận có căn cứ.
- **Research a topic.** Bộ chọn trả được ứng viên cho cả 93 câu. Vẫn còn 28 câu chưa chắc chắn và 3 câu bị đánh giá mâu thuẫn. Cần xem độ phù hợp của đoạn với từng vế, đại lượng, điều kiện và phạm vi kết luận. Tăng số đoạn đơn thuần chưa giải quyết được vấn đề này.

**Đề xuất sửa theo thứ tự**

1. Sau mỗi lần viết hoặc sửa, phân loại câu thành số đo gốc, điều kiện thử, phép tính, kết quả công bố, diễn giải hoặc giới hạn. Cho phép một câu có nhiều vế. Không bỏ qua câu chỉ vì thuộc phần giới hạn.
2. Với số đo và điều kiện, kiểm tra đúng mã quan sát hoặc lần thử cùng giá trị, đơn vị, độ chính xác và phiên bản dữ liệu. Với phép tính, lưu phép toán cùng mã các đầu vào, tính lại tại máy và báo sai số. Với diễn giải, chỉ rõ căn cứ và điều chưa biết. Khi thiếu căn cứ, yêu cầu sửa câu hoặc người dùng xem lại. Không tự gắn mã của một số đo vào kết luận mới.
3. Trước khi gửi, tách câu không có nguồn hợp lệ. Ghi lý do riêng cho thiếu liên kết, thiếu nguồn, đoạn không đủ và nội dung mâu thuẫn. Giữ câu thiếu bằng chứng trong mẫu số và ở trạng thái cần xử lý. Bỏ lần gọi khi cả nhóm rỗng. Không tính việc bỏ qua là đã được model đánh giá.
4. Cho sửa từng câu ngay trong Review. Đánh giá lại câu thay đổi và các kết luận phụ thuộc. Chỉ dùng lại kết quả nếu nội dung, ngữ cảnh, nguồn, quyền, liên kết và phiên bản quy tắc vẫn khớp. [Khóa bộ nhớ đệm hiện tại](../python-app/core/crew_graph.py#L1455) gắn với toàn bài, nên sửa nhỏ cũng có thể làm mất khả năng dùng lại giữa hai phiên bản.
5. Trên survey, mở trước các mâu thuẫn, sau đó tới câu thiếu căn cứ và lỗi nhóm. Đặt câu bên cạnh đoạn trích, phạm vi tài liệu đã đọc và vị trí trong nguồn. Cho chọn thu hẹp kết luận, đổi nguồn hoặc đánh dấu cần chuyên gia.

**Nghiệm thu đề xuất.** Tạo tối thiểu 30 ca tổng hợp có nhãn người duyệt, chia đều hai workflow. Bao gồm sai đơn vị, trích đúng chữ nhưng sai kết luận, hai quan sát trong một câu, phép tính sai, giới hạn nghiên cứu và thay đổi nguồn. Đo riêng tỷ lệ bỏ sót, tỷ lệ gắn nhầm bằng chứng, số câu thiếu nguồn, số lần gọi cho nhóm rỗng, số lượt gọi và token trên mỗi câu được giải quyết. Yêu cầu 0 lần gọi cho nhóm rỗng và 0 trường hợp tự nâng câu thiếu nguồn thành được hỗ trợ trong bộ mẫu. So sánh mù trước và sau trên cùng nguồn, model và hạn mức. Không dùng tỷ lệ được hỗ trợ làm mục tiêu duy nhất.

## 3. Các lỗi có thể tái hiện và tiêu chí sửa

### L1 · Run chỉ đọc bị ghi khi Polish, trạng thái còn sót khi đổi run

**Tái hiện trên Qt.** Mở một run có bản gốc và định danh workspace khác. Open đặt cờ chỉ đọc, nhưng Polish vẫn bật. Bấm nút, đồng ý, chạy phần khởi tạo worker thật và thay bước xử lý AI bằng hàm giả. Hai tệp `context/provider.json` và `context/retention.json` xuất hiện. Khi đưa kết quả của run mới vào hàm xử lý hoàn tất, đường dẫn chuyển sang run mới nhưng cờ chỉ đọc vẫn bật. Phép thử không gửi văn bản ra mạng và không thấy bản gốc bị thay nội dung.

**Nguyên nhân.** [Open](../python-app/core/ui_main.py#L3679) đặt cờ theo run. [Polish](../python-app/core/ui_main.py#L4293) không kiểm tra cờ này. [Worker](../python-app/core/workers.py#L332) tạo Crew trong thư mục đang xem, [ghi cấu hình](../python-app/core/crew.py#L1419) trước khi [đối chiếu bản thảo](../python-app/core/crew_polish.py#L460). [Authoring](../python-app/core/research_authoring_ui.py#L171) lại dựa vào cờ này. [Đổi workspace](../python-app/core/ui_main.py#L3866) chưa xóa lựa chọn Review cũ một cách tường minh.

**Phạm vi gửi.** Hộp thoại mô tả gửi đoạn bị đánh dấu. Theo mã, [lượt sửa](../python-app/core/crew_polish.py#L352) có thể gửi tối đa 20.000 ký tự phần khối và nhận xét. Nếu sửa thành công và qua kiểm tra, [lượt phản biện](../python-app/core/crew_polish.py#L389) có thể gửi 12.000 ký tự đầu bài đã sửa cùng nhận xét cũ. Worker tạo Crew riêng, không truyền liên kết dự án vào hàm tạo như Start. Cần đối chiếu lại quyền cho bản thảo phát sinh trước khi gọi. Chưa có bằng chứng dữ liệu thực đã bị gửi ngoài ý muốn.

**Sửa và nghiệm thu.** Dùng chung một đối tượng mô tả workspace, run, lần thực thi, phiên bản, mã băm và quyền khi Open, đổi workspace, đến cổng duyệt hoặc hoàn tất. Tính lại quyền trước khi ghi và trước khi gửi trong worker. Cho xem chính xác loại nội dung, nơi nhận, số lượt tối đa và việc tra cứu tài liệu trực tuyến. Lưu lần sửa thành phiên bản riêng, giữ siêu dữ liệu ban đầu. Kiểm tra chuỗi A chỉ đọc → B mới → đổi workspace → mở lại A. Yêu cầu không thêm hoặc thay đổi tệp ở A, không gọi mạng, B vẫn sửa được khi đủ quyền và kết quả trả chậm của A không hiện ở B.

### L2 · Cấu hình hiển thị trước khi gửi chưa nhất quán

| Thao tác Qt | Điều quan sát được | Nguồn |
|---|---|---|
| Liên kết dự án tổng quan, xác thực, cấp quyền, Start research | Xác nhận hiển thị `external_search=False`, worker nhận `autonomous_web=True`. Có đường thực thi gọi bộ tìm kiếm ngoài với cấu hình thông thường | [Dựng xác nhận](../python-app/core/ui_main.py#L3943), [cấu hình](../python-app/core/labs_ui.py#L27), [tìm nguồn](../python-app/core/crew_literature.py#L185) |
| Dự án kết quả đủ quyền, mô phỏng lỗi đọc khi dựng xác nhận | Không hiện xác nhận, một worker giả được khởi động. Lỗi bị chuyển thành mã băm rỗng và khâu xác nhận phụ thuộc mã này | [Bắt lỗi](../python-app/core/ui_main.py#L3952), [Start](../python-app/core/ui_main.py#L4077), [worker](../python-app/core/workers.py#L274) |
| Chủ đề tự do có tệp và ngữ cảnh chat | Có cảnh báo tệp ở Setup nhưng không qua cùng màn hình xác nhận cuối. Một worker giả khởi động | [Setup](../python-app/core/labs_ui.py#L280), [đầu vào worker](../python-app/core/ui_main.py#L4116) |

Việc worker khởi động chưa chứng minh đã có truyền dữ liệu. [Kiểm tra quyền dự án](../python-app/core/crew_research.py#L83) vẫn tồn tại. Tìm web có thể gửi truy vấn ra dịch vụ khác, không thể từ cờ này suy ra toàn bộ tài liệu được gửi cho công cụ tìm kiếm.

**Sửa và nghiệm thu.** Dùng cấu hình hiệu lực duy nhất để dựng cả hộp thoại lẫn worker. Tách nơi nhận nội dung, nơi nhận truy vấn tìm kiếm, tệp, chat, nguồn chọn trước, quyền dùng kết quả trung gian, giới hạn và chính sách lưu. Nếu cần xác nhận mà dựng không được thì hiện lỗi và giữ nguyên Setup. Khi thay đổi nội dung tệp, nơi nhận hoặc quyền giữa lúc xem và gửi, buộc xác nhận lại. Kiểm tra cả nút hủy, lỗi đọc, đổi tệp cùng tên và thu hồi quyền. Đếm 0 yêu cầu ra ngoài cho mỗi ca bị chặn.

### L3 · Restore thành công trên đĩa nhưng không dùng tiếp được từ Saved runs

**Tái hiện trên Qt.** Sao chép run có checkpoint hợp lệ từ A vào danh sách của B. Chọn Restore as new run và xác nhận. Một nhánh được tạo. Sau Refresh, toàn bộ danh sách có 0 nhánh đó. Gọi hàm tiếp tục trực tiếp với B trên mẫu này dừng vì thiếu tệp. Đây là hai bước hỏng riêng.

- [Restore](../python-app/core/workspace_branch.py#L383) tạo `branch-*`. [Danh sách](../python-app/core/ui_main.py#L3427) và [Data & retention](../python-app/core/privacy_retention_ui.py#L164) lọc `run-*`. [Nút Restore](../python-app/core/ui_main.py#L3789) chỉ làm mới và hiện thông báo.
- [Bản sao](../python-app/core/workspace_branch.py#L386) giữ hồ sơ lịch sử, sửa một phần thông tin checkpoint và không chuyển nguyên quyền của A. Trong ca thử, định danh run trong trạng thái cũ khác tên nhánh. [Kiểm tra khi Resume](../python-app/core/crew_state.py#L185) còn phụ thuộc dữ liệu ở B. Không nên tự động cấp lại quyền hoặc chép dữ liệu gốc chỉ để làm nút Resume hoạt động.
- [Định danh workspace](../python-app/core/run_spec.py#L43) còn phụ thuộc đường dẫn. Di chuyển có thể đổi danh tính, còn tạo lại thư mục trùng tên có thể dùng lại danh tính cũ.

**Sửa và nghiệm thu.** Dùng chung hàm liệt kê run cho lịch sử và quản lý dữ liệu, đọc cả nhánh đã có. Tách ID nhánh mới khỏi ID nguồn, giữ biên nhận gốc bất biến. Sau Restore, chọn đúng nhánh và hiển thị danh sách tệp cần tìm lại, kiểm tra tính toàn vẹn, quyền cần cấp lại và ngân sách còn. Dùng định danh workspace lưu bền với quy trình xử lý bản sao. Thử đóng app, mở lại, lọc, Open, đối chiếu đủ rồi Resume. A phải nguyên vẹn, B không tự có quyền gửi dữ liệu hay chạy mã.

### L4 · Phân biệt chờ quyết định và tiếp tục có chi phí

**Tái hiện trên Qt.** Với checkpoint chỉ còn cổng chất lượng, đã dùng 1/1 yêu cầu và quota ngày bằng 0, Resume vẫn bật. Bấm nút hiện cảnh báo hết quota, không mở được bước duyệt. Khi đặt Setup thành 400, cấu hình xem trước nội bộ cho lần tiếp tục ghi 400. [Worker vẫn đọc lại giới hạn đã lưu](../python-app/core/workers.py#L247). Phép thử không cho thấy vượt ngân sách.

[Quy tắc bật nút](../python-app/core/ui_main.py#L3599) đã có ngoại lệ cho cổng cuối. [Quy tắc khởi động](../python-app/core/ui_main.py#L4062) vẫn đòi khóa và quota. [Cấu hình Resume](../python-app/core/ui_main.py#L3892) lấy một số trường từ Setup hiện tại. [Nhánh cần duyệt sau khi chạy xong](../python-app/core/crew_graph.py#L2538) lại có thể chạy reviewer và vòng sửa mới.

**Sửa và nghiệm thu.** Hiển thị hành động theo checkpoint đã xác minh. Khi chỉ còn quyết định cuối, cho mở bản đã lưu và ghi quyết định cục bộ sau khi kiểm tra phiên bản, quyền ghi và mã băm. Không tạo client model. Khi phải chạy lại AI, hiển thị bước bắt đầu, dữ liệu gửi, số lượt đã dùng, còn lại, lượt đang giữ chỗ và ước tính chi phí vòng kế tiếp từ checkpoint. Xác nhận trước khi gửi. Thử quota 0, không khóa, thay đổi Setup, thiếu bản thảo, tệp đổi và tiếp tục hai lần. Cổng cuối phải ghi một quyết định hợp lệ với 0 yêu cầu mạng.

### L5 · Bước cấp quyền chưa cho biết có viết tiếp được không

Trong thử nghiệm Qt, sau khi duyệt quan sát và cấp quyền mặc định, ô **Allow derived context from authorized ancestors** vẫn tắt, Start writing vẫn tạo worker. [Bước chuẩn bị](../python-app/core/research_materials_ui.py#L425) kiểm tra dữ liệu có thể gửi ban đầu. [Bước dùng phân tích phát sinh](../python-app/core/crew_research.py#L122) yêu cầu thêm quyền, đúng như [kiểm thử hiện tại](../python-app/tests/test_existing_results_pipeline.py#L344).

Hiển thị trước bước nào được phép chạy, bước nào phải dừng và lý do. Cho quay lại đúng dòng cần cấp quyền hoặc tiếp tục phần cục bộ có ích. Không mặc định bật quyền. Kiểm tra cả trường hợp thu hồi sau khi khởi động và trước khi thử lại. Đây là vấn đề khác với việc thiếu đoạn nguồn ở mục 2.

### L6 · Người duyệt thiếu thông tin để ra quyết định

**Đọc mã.** [Bốn cổng duyệt](../python-app/core/crew_graph.py#L2206) gồm hướng nghiên cứu, chọn nguồn, kế hoạch và bản thảo. [Giao diện cổng](../python-app/core/ui_main.py#L4376) lấy tối đa 12 mục, liệt kê tên tệp và số lượt đã dùng. Có ba điểm cần sửa.

1. **Dừng và từ chối.** [Stop here](../python-app/core/ui_main.py#L2525) truyền quyết định âm và [ghi rejected](../python-app/core/crew_graph.py#L2346). Đổi tên thành Reject and stop, thêm Save and review later để giữ trạng thái chờ. Ở cổng cuối, cho biết quyết định áp dụng cho bản gốc hiện tại và tách biệt với phê duyệt nộp bài.
2. **Xem tài liệu được chỉ định.** Cổng kế hoạch hướng dẫn tìm `03b_critic_plan.json` nhưng [danh mục Run artifacts](../python-app/core/crew_graph.py#L40) thiếu tên này. Cả `08f_validation.json` được ghi ở [kiểm tra cuối](../python-app/core/crew_graph.py#L2669) cũng chưa có trong danh mục. Cùng một danh sách phải cấp dữ liệu cho cổng và trình xem. Cho mở trực tiếp tài liệu đang tồn tại. Nếu thiếu, nêu lý do.
3. **Kết luận gắn với bằng chứng.** [Cổng cuối](../python-app/core/crew_graph.py#L2255) có trạng thái, lý do và cảnh báo nhưng thiếu các số đếm riêng ở mục 2. [Writing evaluation](../python-app/core/research_quality_data.py#L33) có phát hiện về dữ liệu, số đo và [vị trí nguồn](../python-app/core/research_quality_data.py#L124). Danh sách này chưa đưa trực tiếp từng nhận định từ `08d_article_audit.json` vào luồng xem xét. Đọc JSON trong Artifacts vẫn là thao tác thủ công.

**Nghiệm thu.** Ngay tại Review, hiển thị số được giao, đã đánh giá, có bằng chứng hỗ trợ, chưa chắc chắn, mâu thuẫn và lỗi nhóm. Tách số liệu về từng câu khỏi số lỗi kỹ thuật. Chọn một mục phải tới đúng câu và đoạn nguồn tương ứng, kể cả khi câu lặp lại. Đổi phiên bản phải vô hiệu đánh giá cũ khi mã băm khác. Thử cả mốc có tệp thiếu, tạm dừng, từ chối, tiếp tục, duyệt bản gốc và xuất bản sửa.

### L7 · Tìm và mở run dài

**Đã đo.** Windows 10 19045, Core i5-1135G7, RAM khoảng 8 GiB, Qt offscreen 1280 × 720, chạy từ mã nguồn. Tạo 250 manifest có header hợp lệ, câu hỏi dài và dấu tìm kiếm ở cuối. Từ Setup kích hoạt More → Saved runs, xử lý sự kiện Qt đến khi danh sách có mục và Open khả dụng. Với 50 lần mở, trung vị **1.302,5 ms**, p95 **1.631 ms** theo mẫu thứ 48 khi sắp tăng dần, lớn nhất **5.062 ms**. Mốc đề xuất là 500 ms. Đây là phép đo trên máy phát triển, chưa phải số nghiệm thu của gói Windows. Phép đo Refresh thuần trong nhật ký có cách tính khác.

[Đổi trang](../python-app/core/ui_main.py#L3094) gọi [quét thư mục và đọc header](../python-app/core/ui_main.py#L3419) trên luồng giao diện trước khi phân trang. [Header](../python-app/core/run_history.py#L52) rút câu hỏi xuống 256 ký tự. [Bộ lọc](../python-app/core/ui_main.py#L3490) chỉ so khớp nhãn câu hỏi này và tên thư mục. Dấu tìm kiếm cuối câu vắng ở 250/250 hàng. Khi Open, [kiểm tra workspace](../python-app/core/ui_main.py#L3680) và [đọc các phiên bản bài](../python-app/core/ui_main.py#L4657) vẫn có phần đồng bộ. Chưa đo riêng thời gian Open bản thảo dài.

**Đề xuất.** Hiển thị trang đầu từ bộ chỉ mục nhẹ, làm mới thay đổi ở nền, hủy kết quả cũ khi đổi workspace hoặc lựa chọn. Tách nhãn ngắn khỏi dữ liệu dùng để tìm kiếm, tuân thủ chế độ lưu tối thiểu. Giữ bước xác minh hồ sơ gốc trước thao tác ghi. Chỉ dùng chỉ mục để đọc danh sách. Đo lại 50 lần trên bản đóng gói, kiểm tra tìm được mục 1, 101 và 250 theo đầu và cuối câu, không đọc nội dung artifact trước khi mở, không hiển thị nhầm A sau khi chuyển sang B.

## 4. Rà soát nút và luồng thao tác

Đây là bản đồ chức năng qua mã giao diện và các hàm xử lý. Các tình huống được chạy trên Qt đã ghi riêng ở trên. Các công cụ nâng cao được đọc mã, chưa thực thi toàn bộ trong đợt này.

| Khu vực và thao tác | Chức năng hiện tại | Cải thiện ưu tiên |
|---|---|---|
| [Setup, Progress, Review, More](../python-app/core/ui_main.py#L2198) | Start thay tên theo chế độ. Stop dừng công việc đang chạy. More mở lịch sử và công cụ | Giữ hai lựa chọn chính. Hiện ngay run đang xem, workspace, phiên bản và nút trở lại run chờ quyết định |
| [Research a topic](../python-app/core/labs_ui.py#L20) · Attach files, Remove from this run, Preview, × | Nghiên cứu chủ đề, có thể kèm tệp, ngữ cảnh chat và nguồn đã chọn. Bật tìm kiếm tự động | Hiện danh sách đầu vào cuối cùng cùng phạm vi tìm web. Phân biệt bỏ khỏi lượt chạy với xóa tệp |
| [Write from results](../python-app/core/research_materials_ui.py#L425) · Review materials, Start writing | Dùng dự án, dữ liệu đã đóng băng và quan sát được duyệt. Nhánh tài liệu dùng nguồn nhập sẵn | Hiện tiến độ từng điều kiện và liên kết tới bước thiếu. Kiểm tra quyền dùng tiếp dữ liệu phát sinh trước khi tiêu lượt |
| [Limits](../python-app/core/labs_ui.py#L300) · số từ, số yêu cầu | Mục tiêu 3.000, 6.000 hoặc 12.000 từ. Giới hạn 20–400 lượt. Cấu hình mặc định còn có 1 triệu token và 1.200 giây chạy | Hiện ngân sách hiệu lực và phần dành cho kiểm tra cuối. Cảnh báo mục tiêu quá lớn theo số nguồn và số liệu có sẵn |
| [Data & retention](../python-app/core/privacy_retention_ui.py#L68) · Refresh, Preview cleanup, Cancel cleanup, Confirm cleanup, Preview bundle, Export locally | Chọn run, xem trước dọn dữ liệu và xuất gói cục bộ | Hiển thị cả nhánh khôi phục. Báo rõ thứ sẽ mất và tác động lên khả năng mở lại hoặc kiểm chứng |
| [Workspace files](../python-app/core/workspace_ui.py#L58) · Create, Locate, Open Folder, New file, Reload, Clear inputs, Save, Use in run, Open | Chuyển workspace, soạn tệp và chọn tệp đầu vào | Khi đổi workspace, làm sạch lựa chọn cũ ở Review, Writing evaluation và Export. Hiện đường dẫn tương đối nếu hai tệp trùng tên |
| [Research materials](../python-app/core/research_materials_ui.py#L66) · Load/Save project, Use this project, Add/Remove, Validate / freeze, Approve, Grant, Revoke | Khóa câu hỏi theo dự án. Tách duyệt số đo khỏi quyền gửi | Mỗi mục cần cho biết ai duyệt, gửi cho ai, được dùng tới bước nào và khi nào cần xác thực lại |
| [Progress và cổng duyệt](../python-app/core/ui_main.py#L4376) · Step details, Approve & continue, Stop here, Pause and create experiment notes | Xem diễn biến và quyết định. Chỉ có tùy chọn ghi chú thí nghiệm tại cổng kế hoạch | Thêm hành động để duyệt sau ở cả bốn cổng, chỉ rõ việc sắp chạy và số lượt còn lại. Ghi chú không được tự khởi động mã |
| [Kết quả lưu](../python-app/core/labs_ui.py#L78) · Results folder, Open folder, Update history | Mở thư mục và sửa chỉ mục riêng khi cần | Giữ cơ chế này. Trên lỗi cần cho biết đường dẫn, thứ đã lưu và khả năng Resume |
| [Saved runs](../python-app/core/ui_main.py#L2404) · tìm, lọc dự án và trạng thái, Previous, Next, Open, Resume, Restore as new run, Refresh | Danh sách phân trang, đọc bản cũ và phục hồi | Đưa run đang chờ lên đầu. Mỗi hàng ghi bước tiếp, hạn mức và lý do khóa. Tự chọn nhánh mới |
| [Review và Report options](../python-app/core/ui_main.py#L2555) · Original/Revised draft, Draft checks and formats, Run artifacts | Đổi bản, đọc báo cáo, xem hồ sơ chi tiết khi mở rộng | Hiển thị phần khác biệt, bằng chứng thay đổi và trạng thái kiểm tra riêng từng bản. Cho mở thẳng câu có vấn đề |
| [Check draft locally và Polish original with AI](../python-app/core/ui_main.py#L4263) · số vòng, mẫu, BibTeX, RIS, LaTeX, Export Report .md, Export PDF | Kiểm tra cục bộ, sửa từ bản gốc, xuất tài liệu và trích dẫn | Hiện bản dùng làm đầu vào cho mỗi nút, đặc biệt khi đang đọc bản sửa. Nêu rõ xử lý mạng và quyền ghi. Không kế thừa trạng thái duyệt của bản khác |
| [Experiments](../python-app/core/ui_main.py#L2418) · tạo ghi chú, Review and run a script, Run fixed CSV regression batch | Ghi chú và thực thi có quy trình riêng. Hai workflow chính mặc định tắt chạy mã | Giữ tách biệt. Sau khi chạy, đưa người dùng tới bước xem và duyệt số liệu, ghi rõ nguồn do người dùng báo cáo hay do công cụ chạy |
| [Export and formatting](../python-app/core/research_authoring_ui.py#L70) · Render local plot, runtime, Compile, Cancel, Grant, Record human submission approval, Export | Tạo hình, biên dịch, cấp quyền tài sản và đóng gói | Hiện phiên bản, các kiểm tra còn thiếu và phạm vi phê duyệt trước khi đóng gói. Tách xuất nháp khỏi nộp bài |
| [Writing evaluation](../python-app/core/research_quality_ui.py#L19) · Load / refresh, Compare, Record human A/tie/B, Grant, Export blinded review, Open paired review folder, Unscored draft note, Stop | Xem chất lượng, so sánh cặp, ghi nhận người duyệt | Đưa lỗi cần xử lý của bài hiện tại ra Review. Giữ so sánh cặp trong công cụ nâng cao. Gắn điểm với đúng tài liệu |
| [Models and roles, Request usage](../python-app/core/ui_main.py#L2818) · tự cập nhật, Refresh free catalog, Manage my pool, View model test log, Refresh OpenRouter quota | Chọn pool, vai trò, xem nhật ký thử model và hạn mức | Cho xem model thực dùng từng bước, số lần đổi model và số lần thử lại. Phân biệt quota ngày với giới hạn của run |
| [Experimental engine](../python-app/core/orchestra_ui.py#L15) · Prepare, Check, Run, Stop, Open engine artifact. [Benchmark](../python-app/core/ui_main.py#L2465) khi có công cụ phát triển | Chọn runtime và model thử nghiệm. Benchmark phụ thuộc bản phát triển | Hiện rõ engine, định dạng kết quả và khả năng tiếp tục trước khi chạy. Giữ thử nghiệm ngoài đường chạy mặc định |

## 5. So với review 22/12 và kế hoạch thực hiện

| Điểm cũ | Đánh giá lại |
|---|---|
| C1 · Câu hỏi trên Setup khác câu gửi | Đã cải thiện bằng [trạng thái Setup](../python-app/core/labs_presenter.py#L49) và [ràng buộc dự án](../python-app/core/research_materials_ui.py#L269). Giữ kiểm tra thay đổi dữ liệu tới lúc gửi. L2 là sai lệch khác |
| C2 · Ngân sách và trạng thái | [RunSummary](../python-app/core/run_summary.py#L143) và [Quality](../python-app/core/research_quality_data.py#L111) đã phân biệt chạy xong, tình trạng bản thảo và số lượt. Còn thiếu phân tích tới từng câu ở L6 |
| C3 · Cập nhật lịch sử lỗi | [Thông báo lưu](../python-app/core/labs_ui.py#L78) đã có sửa lịch sử riêng. Giữ kiểm thử hồi quy |
| C4 · Lịch sử lớn | Đã có header, lọc, phân trang và [đọc artifact theo yêu cầu](../python-app/core/ui_main.py#L4818). Đo thực tế và tìm kiếm phần cuối vẫn còn vấn đề L7 |
| D1 và D2 · Ghi đồng thời, di chuyển dữ liệu | Đã có [khóa hồ sơ](../python-app/core/profile_lock.py#L24) và kiểm tra workspace. Chưa kiểm chứng lại nhiều tiến trình trong lượt này. Khôi phục xuyên workspace còn vướng L1 và L3 |
| R1 và R2 · Phụ thuộc, đóng gói | Xem các lần dựng trước ở nhật ký. Không mở rộng kết luận của review Labs sang phát hành toàn ứng dụng |

### Kế hoạch sửa theo mốc

| Mốc đề xuất | Việc làm và điều kiện kết thúc |
|---|---|
| 1 · Quyền và dữ liệu | Viết ca hồi quy bấm nút cho L1 và L2 trước khi sửa. Kiểm tra cả giao diện, worker, số lần gửi và số tệp thay đổi. Bổ sung kiểm tra quyền dùng phân tích trung gian ở L5 |
| 2 · Lịch sử và tiếp tục | Sửa L3 và L4. Đóng mở lại workspace A/B, nhận diện nhánh, duyệt cổng cuối với 0 yêu cầu, tiếp tục AI đúng ngân sách. Sau đó tối ưu L7 và đo cùng cấu hình |
| 3 · Chất lượng AI | Triển khai kiểm tra liên kết ở L5 trước vòng đánh giá. Đưa kết quả tới Review theo L6. Đo trên bộ có nhãn, sau đó chạy hai workflow với API miễn phí và đầu vào tổng hợp hoặc công khai theo cùng cấu hình |
| 4 · Tách phần điều phối | Chuyển quy tắc xác định hành động, cấu hình gửi, quyền và ngân sách ra khỏi Qt theo từng luồng đã có kiểm thử. Giữ giao diện chịu trách nhiệm hiển thị. Chạy lại toàn bộ bộ kiểm thử và hai dạng gói Windows trên cùng commit ứng viên |

**Giới hạn kiểm chứng.** Đã chạy 13 tệp kiểm thử liên quan bằng trình chạy offline, 257 đạt, 2 bỏ qua vì thiếu biên nhận lưu cục bộ, 42 kiểm thử con đạt. Các kịch bản bổ sung dùng workspace tạm và dữ liệu tổng hợp, chưa được đưa vào bộ kiểm thử chính thức. Các lỗi ở kịch bản đo và cách chạy lại được ghi trong [nhật ký](WORKFLOW_PROGRESS.md). Chưa có kiểm thử thủ công đầy đủ trên màn hình thật, xác nhận bằng model mới, so sánh mù với người duyệt, biên dịch tài liệu, chạy engine thử nghiệm hoặc dựng lại gói trong đợt này. Chưa đủ căn cứ để duyệt khoa học hay công bố bản thảo.
