# NewsReports — bản PySide6 (nhẹ, 1 người dùng)

Desktop app thu thập tin công nghệ + GitHub trending + AI chat OpenRouter.

```
python-app/
  app.py            ← chạy file này
  core/
    ui_main.py      ← giao diện (sidebar + 7 trang)
    services.py     ← gọi API: tin tức, trending, papers, OpenRouter
    md.py           ← markdown → HTML an toàn cho câu trả lời AI
    chat.py         ← BlockStream: chuyển text streaming thành khối để hiện
    budget.py       ← hạn mức request (20/phút, 1000/ngày UTC) + catalog model
    crew.py         ← engine: ask/budget/fallback/chống bịa + các stage tái dùng
    crew_graph.py   ← sơ đồ DAG 10 node + vòng revise
    crew_tools.py   ← tool cho Data Agent (paper/news/trending, không tốn quota)
    storage.py      ← store.json: cache, bookmark, cuộc trò chuyện, quota, runs
    workers.py      ← QThread cho tác vụ mạng / crew
    theme.qss       ← giao diện Slate
  app.ico           ← icon radar (dùng khi đóng gói exe)
  .env              ← key của bạn (không push git)
  .env.example      ← mẫu config
  requirements.txt
  build_exe.ps1     ← hướng dẫn đóng gói .exe
```

## Chạy

```powershell
cd python-app
python -m pip install -r requirements.txt
python app.py
```

## Tính năng

- **Tin tức** (HackerNews + Dev.to): badge nguồn màu, tìm kiếm debounce 300ms, chọn nhiều tin, bookmark (☆)
- **Trending**: scrape trực tiếp `github.com/trending` → khớp 1:1 với web, có "+N sao" trong kỳ; fallback Search API khi mạng lỗi; ô tìm kiếm repo (Enter, lọc theo ngôn ngữ đang chọn, ✕ để về trending)
- **Papers nghiên cứu**: 4 nguồn free không key — arXiv (mới nhất), HuggingFace Daily Papers (hot trong ngày), Semantic Scholar & OpenAlex (nhiều trích dẫn); tìm theo chủ đề + lọc năm; mở PDF từ thẻ; chọn paper để AI xử lý
- **Đã lưu**: tập hợp tin + paper đã bookmark
- Theme: Slate (than trung tính + nhấn xanh `#378ADD`) — đổi màu chỉ cần sửa `core/theme.qss` + `SOURCE_COLORS` trong `core/ui_main.py`

## Trang AI — sửa mới

Ba điểm đổi lớn so với bản cũ:

**1. Không in từng chữ nữa — hiện theo đoạn.**
Bản cũ vẽ lại cả nhãn mỗi ~90ms nên nhìn AI gõ từng ký tự. Giờ mạng vẫn stream
(để biết AI còn sống, bấm **Dừng** được) nhưng phần hiển thị đi qua
`core/chat.py:BlockStream` — chỉ nhả khối **đã hoàn chỉnh** (tiêu đề / gạch đầu
dòng / đoạn / trích dẫn / khối code), mỗi khối **thêm vào 1 lần**, không bao giờ
sửa lại nội dung đã hiện. Còn dòng nào đang dang dấu `**` thì giữ lại chờ chunk
sau; đã im lặng 0,55s mà vẫn chưa đóng dấu thì chốt bớt đoạn để có phản hồi.
Trong lúc chờ có dòng "AI đang nghĩ…" thay cho việc in chữ tạm.

**2. Hết lỗi ký tự markdown.**
`core/md.py` tự dựng HTML (không dùng thư viện ngoài) theo 2 nguyên tắc:
*chỉ render dấu đã cân bằng* và *dấu thừa thì bỏ chứ không để lọt ra UI*. Nên
`**dang` hiện thành "dang" thay vì nuốt hết phần còn lại của văn bản; `**` / `` ``` ``
lơ lửng không bao giờ xuất hiện; HTML luôn được escape trước khi chèn. Nút **Copy**
cho ra bản text thuần đã dọn dấu (nhưng giữ nguyên dấu bên trong code).
Prompt cũng được siết lại: yêu cầu Markdown chuẩn, cấm dấu thừa, cấm bảng.

**3. Lịch sử thành nhiều cuộc trò chuyện (ChatGPT-style).**
Cột trái của trang AI: nút **+ Chat mới**, ô tìm kiếm (không dấu vẫn ra, tìm cả
trong nội dung tin nhắn), danh sách cuộc trò chuyện; menu `⋯` mỗi dòng gồm
**Đổi tên / Xuất ra .md / Xóa**. Cuộc trò chuyện đang mở được khôi phục khi mở lại
app; lịch sử của bản cũ (1 luồng `ai_history`) tự chuyển thành một cuộc trò chuyện
" Lịch sử cũ" đúng 1 lần.

Kèm theo: hội thoại nhiều lượt thật (lượt hỏi tiếp mang theo chính các lượt trước
của cuộc trò chuyện, không chỉ câu trả lời gần nhất), nút **Dừng**, ghi chú
"đã dừng / bị cắt do giới hạn độ dài" kèm nút **Thử lại** / **Hỏi tiếp**, ô nhập
nhiều dòng (Enter gửi · Shift+Enter xuống dòng), combo **độ dài** (Nhanh/Vừa/Sâu →
`max_tokens`, chặn model free kéo dài không dứt), combo model ngay trên trang,
màn trống có 4 câu gợi ý bấm một cái là chạy.

**Nối sang Labs:** mỗi câu trả lời AI có nút **→ Labs** — bấm là mang câu hỏi,
vài lượt hội thoại gần nhất và các mục đang chọn (tin/repo/paper) sang trang Labs
làm ngữ cảnh nghiên cứu. Câu hỏi được điền sẵn (không ghi đè nếu bạn đã gõ),
paper đã chọn đi thẳng vào pool ứng viên rồi vẫn qua bước lọc chấm điểm như
thường. Ngữ cảnh lưu thành artifact `00_chat_context.md` để mở lại vẫn biết
lượt chạy này từ đâu mà ra.

## Trang Labs — nghiên cứu & viết báo cáo khoa học tự động theo sơ đồ DAG

Nhập một câu hỏi nghiên cứu → crew chạy theo sơ đồ 10 node (`core/crew_graph.py`):

```
Manager (chia nhỏ câu hỏi, lập roadmap JSON)
 ├─ Literature (paper + rà soát) ─┐
 ├─ Data (tin tức + trending) ────┤ song song
 └─ Experiment (viết + chạy code) ┘
        │
   Evidence (khẳng định ↔ trích dẫn nguyên văn, kiểm bằng code)
        │
   Synthesizer (pattern, gap, câu hỏi mở xếp hạng)
        ├─ Critic (chấm kế hoạch + phản biện) ─┐
        └─ Idea (giả thuyết mới) ──────────────┘ song song
        │
   Writer (báo cáo) → Reviewer (Accept / Revise, tối đa 2 vòng)
```

Nguyên tắc giữ từ bản tuyến tính (đã đo thật): mọi lệnh gọi LLM đều qua
`Crew.ask()` (ngân sách, fallback model, tự thử lại, cooldown); artifact nào
cần máy đọc thì có **mặc định an toàn khi parse hỏng** — roadmap hỏng thì dùng
roadmap mặc định, reviewer hỏng thì Accept kèm cảnh báo, không bao giờ để một
câu JSON lỗi làm hỏng cả lượt. Vòng Revise bị khoá cứng ở 2 vòng (model free
khó hội tụ, mỗi vòng tốn 2 request), và **dừng sớm ngay khi reviewer lặp lại
đúng yêu cầu cũ** — gặp thật khi reviewer đòi "chạy thí nghiệm thật" ở cả 2
vòng trong khi đang ở chế độ chỉ-đọc (yêu cầu kiểu này không bao giờ thoả mãn
được, chạy tiếp chỉ đốt request). Output thô của manager lưu ở
`00b_manager_raw.md` để chẩn đoán vì sao parse hỏng (gặp thật: model trả JSON
đẹp nhưng thừa một dấu `}` ở cuối — `extract_json` giờ quét cân bằng ngoặc nên
đọc được).

Mọi kết quả nằm ở `%LOCALAPPDATA%\NewsReports\crew\run-YYYYmmdd-HHMMSS\`
(`roadmap.json`, `01_papers.json`, `02_literature.md`, `02b_data.md`,
`03_proposal.md`, `04_experiment.py`, `05_results.json`, `06_analysis.md`,
`evidence.json`, `synthesis.md`, `07_review.md`, `ideas.md`, `08_report.md`,
`peer_review.json`, `run.json`).

**Loại nhiệm vụ** (combo trên trang Crew): `research` giữ nguyên DAG 10 node có
code; `paper` viết theo khung bài báo khoa học (Tóm tắt → Giới thiệu →
Tổng quan → Phương pháp → Kết quả & Thảo luận → Hạn chế →
Kết luận → Tài liệu tham khảo); `forecast` bỏ node code/chạy/phân tích
(rẻ hơn vài request), viết theo khung dự báo 5–10 năm (Hiện trạng →
Kịch bản cơ sở/lạc quan/bi quan → Mốc thời gian → Rủi ro & cơ hội
→ Khuyến nghị → Giới hạn → Nguồn tham khảo), mọi con số đều
ghi rõ ước tính + banner ước tính đầu bài. Ngôn ngữ bài
viết theo câu hỏi (có dấu tiếng Việt → viết tiếng Việt).

**Truy vấn 8 nguồn + rerank 2 vòng** (`core/crew_tools.py`, `Crew.stage1_papers`):
arXiv, Semantic Scholar, OpenAlex, HF, Crossref, PubMed, Europe PMC, DOAJ (mỗi nguồn bọc
lỗi riêng; nguồn kén tiếng Việt dùng bản từ khoá latin). Vòng A
(0 request): chấm rẻ bằng code (khớp từ khoá tiêu đề ×3 + độ
mới + venue + log trích dẫn), giữ seed của người dùng, cắt top
`max_papers × 2`. Vòng B (judge LLM, chia đợt 12 mục/1 request): chấm 0–5 +
lý do, gộp theo `scored_keep` + trần mỗi nguồn không quá nửa (ađa dạng
nguồn).

**Pool model free** (`core/budget.py`): 10 model giá 0/0 (dots-3-note, ling-3.1-flash,
north-mini-code, laguna-s/xs, lfm-2.5, ling-3.0-sante, apodex-1.1-mini, gemma-4 26B/31B).
App tự quét `GET /api/v1/models` lúc mở (không tốn quota, chỉ nhận id `:free`
giá 0, bỏ qua inkling/nemotron-3), model mới tự vào cuối hàng dự phòng;
tắt ở Cài đặt hoặc nút "Quét model mới ngay". `glm-5.2:free` đã chết (10/2026) nên bị loại khỏi mọi vai trò; đo thật cùng đợt: `ling-3.1-flash` 403 "Key limit exceeded" cả 3 lần nên rớt cuối mọi hàng (cơ chế skip 403 tự bỏ qua chỉ tốn 1 request), `gemma-4` hay 429 nên chỉ đứng slot dự phòng, `apodex-1.1-mini` 3/3 lượt live nên lên slot 2, dots-3-note giữ slot 1.

**Hiện suy nghĩ AI** (checkbox trên trang Crew, mặc định TẮaT): bật TRƯỚC
khi bấm chạy thì mỗi bước hiện thêm thẻ chi tiết (model nào, nghĩ
gì, trả ra gì — cắt 3000 ký tự, xem full trong artifact). Bật giữa chừng
chỉ thấy các bước sau đó (reasoning bước cũ không lấy lại
được), và tốn thêm token mỗi request.

**Xuất PDF** (nút cạnh "Xuất báo cáo .md" trên trang Crew): Markdown → HTML
(lib `markdown` đã có sẵn) → in qua QPrinter của PySide6, không cài thêm gì,
font tiếng Việt theo hệ thống.

**Thử model nhanh** (mục Cài đặt): nhập model id bất kỳ → Gọi thử
1 request, báo SỐNG/không + ms. Model chat dùng `probe_model`; model ra quyết
định (báo 400 decisions) tự rơi sang `probe_decisions` (endpoint
`/api/alpha/decisions`). Đo thật: `respan/span-01-lite:free` (state dạng
{input, output} + câu hỏi noul, trả xác suất) và
`inception/mercury-decide:free` (state tự do + score/choice/noul kèm probabilities)
đều SỐNG, cost=0. Chúng không nằm trong `/models` công khai (endpoint alpha).

**Chống chữ lạ** (gặp thật: model viết `làm剧剧本 chệch hướng`):
`harden_report` quét chữ Hán (U+3400–U+9FFF + Compat), thay bằng `[lỗi font]`,
reviewer thấy cờ thì bắt verdict Revise + viết lại (tối đa 2 vòng như cũ);
hết revise mà còn sót thì báo cáo giữ banner đỏ chứ không im lặng.

**Tự mở rộng khi mỏng** (`Crew.stage1_papers`): giữ < 1/3 pool thì tra bổ sung
đúng 1 đợt (truy vấn `systematic review` / `recent advances`, mỗi nguồn 4),
prefilter + judge RIÊNG phần mới (idx nối tiếp toàn cục để khớp đúng paper),
gộp chung khi lọc cuối; kết quả ghi vào `01b_pool.json` (khóa `expand_queries`).

**Deep mode** (checkbox trên trang Crew, mặc định TẮaT): mỗi nguồn tra 18
(pool ~150 sau khử trùng) + triage bằng `inception/mercury-decide:free` trước vòng
judge. Triage: mỗi paper 1 câu score 0–5, gộp 25 câu/request (~1.5s), giữ
điểm ≥ 1.0 (thang mercury bị nén), top 40 vào judge. Tốn thêm ~4-6 request/lượt.
Model triage không nằm trong `/models` công khai (endpoint alpha) nhưng gọi thật
cost=0; hỏng thì judge thẳng prefilter (không sập lượt).

**Cổng kiểm trích dẫn bằng code, 0 request** (`coverage_gaps`): trích dẫn `[n]`
vượt danh mục là bịa — reviewer tự động nhận must_fix; paper nào
chưa được trích lần nào thì reviewer phải hỏi (trích hay ghi rõ vì sao giữ).

**Quản lý hạn mức** (`core/budget.py`) — đây là phần được làm cẩn thận nhất:

- Tự chờ thay vì đâm 429: **18 request/phút** (chừa 2 dưới trần 20 của OpenRouter).
- Chặn theo **ngày UTC**: quota 1000 request, crew chỉ được dùng `1000 − 60` (phần
  còn lại giữ cho chat thường, để không bị "hết quota" giữa lúc hỏi bài). Quota
  **reset 0h UTC = 7h sáng giờ Việt Nam**.
- Đếm **lưu vào store.json** theo ngày UTC, mở lại app không bị đếm lại từ 0; ghi
  hỏng thì báo đỏ chứ không nuốt lỗi.
- Nút **Làm mới hạn mức** đọc số thật từ `GET /api/v1/key` và lấy giá trị **lớn
  hơn** số đếm cục bộ (vì key có thể đã dùng ở chỗ khác).
- Phân bổ theo model / chặng / vai trò, hiện ngay trên đầu trang.

**Model** (`budget.FREE_MODELS` / `budget.ROLE_MODELS`) — xếp theo **đo thật**, không
phải trực giác: dùng 7 model `:free`, mỗi vai trò ≥2 model dự phòng vì
model free hay trả `429 temporarily rate-limited upstream`. Ba bài học sau khi
chạy thật:
- `dots-studio/dots-3-note-preview:free` ổn định nhất (7/7 lượt) → gánh kế hoạch,
  critic, báo cáo.
- `inclusionai/ling-3.1-flash` (thay `stealth/space-bunny-alpha`; ctx 262k,
  output tối đa 32k — **không giao việc cần trả lời rất dài một mình**).
- `liquid/lfm-2.5-2.6b:free` chỉ trả được 8.192 token → chỉ giao việc trích xuất.
- **Đã loại**: `stealth/space-bunny-alpha` (thay bằng ling-3.1-flash),
  `thinkingmachines/inkling:free` (OpenRouter trả 403 "only available
  on agentic harnesses") và toàn bộ dòng `nvidia/nemotron-*` (theo yêu cầu của bạn).

**Chất lượng tài liệu nền** — đo thật cho thấy đây là nơi dễ hỏng nhất: một lượt
chạy thật từng giữ 2/14 ứng viên, trong đó có bài về y tế hoàn toàn lạc đề, rồi viết
ra báo cáo 20k ký tử như thể đã đủ căn cứ. Đã sửa:

- Tra **cả 4 nguồn của trang Papers** (`crew_tools.tool_search_papers`), mỗi nguồn
  một vai trò riêng: **arXiv** (mới nhất theo chủ đề) + **Semantic Scholar** (lọc
  theo số trích dẫn) + **OpenAlex** (tìm tốt với câu hỏi tự nhiên dài; abstract
  được dựng lại từ `abstract_inverted_index`) + **HF Papers search** (tìm theo từ
  khoá, kèm upvote cộng đồng — khác với HF Daily vốn chỉ lấy paper hot theo ngày).
  Mỗi nguồn lỗi riêng không làm hỏng cả lượt; khử trùng qua arXiv id (bỏ hậu tố
  version), DOI và tiêu đề chuẩn hoá.
- arXiv tự **giãn cách ≥2s** giữa 2 lần gọi + thử lại 1 lần (đúng yêu cầu của
  arXiv, sửa lỗi timeout đã gặp thật giữa lượt chạy).
- Truy vấn được **rút từ câu hỏi** thay vì gửi nguyên văn (`crew.keyword_query`):
  bỏ từ chức + từ báo, giữ từ khoá kỹ thuật và số, ưu tiên từ thuần latin khi câu
  hỏi song ngữ (arXiv lập chỉ mục tiếng Anh). `Research the evolution from GPT-1 to
  GPT-5 and open-source LLMs.` → `evolution GPT-1 GPT-5 open-source llms`.
- Bỏ ràng buộc "giữ ít nhất 1 paper" — chính nó khiến model phải giữ bài ngoài lề;
  cơ chế fallback (chọn theo năm gần + số trích dẫn) đã lo phần này tốt hơn.
- Bước lọc chuyển sang `dots-3-note-preview` thay vì `lfm-2.5` (model yếu nhất) —
  đây là cổng chất lượng của cả lượt chạy.
- Bộ lọc **chấm điểm 0–5 thay vì giữ/bỏ nhị phân** (`crew.scored_keep`): giữ điểm
  ≥3, thiếu so với sàn 3 thì lấy thêm bài điểm cao nhất (đánh dấu `below_bar`),
  không bao giờ vượt `max_papers`. Output thô của model lưu ở `01c_filter_raw.md`
  để chẩn đoán vì sao giữ/bỏ.
- **Cảnh báo cơ sở tài liệu mỏng**: giữ được dưới 1/3 số ứng viên → ghi cảnh báo
  ngay đầu báo cáo, nội dung ghi ở `08b_warnings.txt`. Pool ứng viên thô (kèm
  nguồn gốc từng bài) lưu ở `01b_pool.json` để biết nguồn nào đóng góp gì.

Kết quả sau khi sửa, cùng đề tài đó: **12 ứng viên → giữ 6 paper đều liên quan**
(thay cho 2 trong đó 1 lạc đề), lượt chạy **201s / 7 request** (trước 336s).

**Thí nghiệm chạy được thật** — lượt của bạn chết vì `import pandas` trong khi
setup chưa có pandas. Đã khóa 3 chỗ: (1) `sandbox.WSL_PKGS` gồm đủ
numpy/scipy/sklearn/pandas/matplotlib, nút setup cài đúng danh sách này;
(2) scanner chặn import chưa cài (torch/gymnasium/transformers...);
(3) prompt coder + checklist critic ràng đúng allowlist. Ngoài ra code crash vì
lỗi logic được **tự sửa 1 vòng** — trừ lỗi thiếu gói (nhận diện qua
`No module named 'X'`, kể cả khi code tự bắt lỗi rồi in `ERROR: ...` thay vì để
traceback; trường hợp này ghi rõ tên gói thiếu và bỏ qua sửa vì sandbox cắt
mạng nên sửa vô ích).

**Ngân sách token** — không dùng con số cố định, vì cùng một vai trò "critic" có
prompt khác nhau rất xa:

- `want = ngưỡng của vai trò + ước lượng token của prompt`, có trần theo `max_out`
  của từng model.
- `budget.TokenMemory` nhớ số token thực tế mỗi cặp (model, vai trò), cộng 15% biên
  → lượt sau khỏi phải mất một request + nửa phút chỉ để thử lại vì bị cắt. Số liệu
  này lưu trong `store.json`, xem bằng `budget.TokenMemory().all()`.
- Vẫn giữ cơ chế thử lại 1 lần ×1,8 khi `finish_reason=length`; bị cắt 2 lần thì
  trả kết quả có kèm ghi chú `⚠ bị cắt` thay vì lặp vô hạn.

Đo trước/sau với đề tài của bạn: critic cuối trước đây bị cắt ở 6.000 token rồi
phải nới lên 10.800 (mất 54s + 1 request); sau khi sửa ra ngay ở lệnh đầu.

**Chế độ "max"** (tick trên trang Crew, mặc định TẮT): mọi vai trò chạy
`reasoning.effort=high` với ngân sách tối đa (mặc định 32k token/bước, có trần theo
`max_out` từng model) và trả cả reasoning về để **đo được** model suy nghĩ bao nhiêu.
Trên model `:free` thì token không tốn tiền — chỉ có số request bị chặn — nên thí
nghiệm này gần như miễn phí; ràng buộc thật là **thời gian** (524k token ở ~40 token/s
là vài tiếng), nên có trần phút mỗi bước.

Kết quả đo thật (cùng một đề tài, chỉ khác chế độ):

| | bình thường | max |
|---|---|---|
| thời gian | 202s | 568s (2,8×) |
| request | 7 | 7 (như nhau) |
| token | 57.705 | 112.211 (1,9×) |
| tài liệu rà soát | 14,6 kB | 21,9 kB |
| báo cáo cuối | 6,4 kB | 13,3 kB |
| **điểm critic tự chấm** | **14/20** | **13/20** |

Tức là **gấp đôi lượng tính không làm chất lượng tốt hơn** (điểm critic giảm nhẹ, số
paper giữ được còn ít đi) — chỉ tốn thêm thời gian và câu chữ dài hơn. Bật chế độ này
khi muốn xem "max" được gì, không phải để chạy hằng ngày. Lưu ý: đây là mỗi
chế độ 1 lượt (n=1) nên chỉ nên đọc là xu hướng, chưa phải kết luận thống kê.

**Báo cáo chuẩn khoa học** — template 9 mục (Tóm tắt/Abstract, Giới thiệu, Tài liệu
liên quan, Phương pháp, Thí nghiệm, Kết quả, Thảo luận, Hạn chế, Kết luận +
Tài liệu tham khảo) được **định nghĩa một lần** (`crew.REPORT_SECTIONS`): prompt
của writer và matcher của `harden_report` cùng dùng nó, nên đổi tên/đánh số mục
không bao giờ làm quy tắc chống bịa trượt mục tiêu nữa (lỗi đã gặp thật: prompt
ghi "## 4. Kết quả" trong khi template đã là "## 5"). Code thí nghiệm phải vẽ
`figure.png` khi có số liệu so sánh (được copy về từ jail, báo cáo nhúng ảnh);
reviewer chấm 0–100, **dưới 70 thì gắn banner "chưa đạt chuẩn xuất bản"** ngay
đầu file. Mỗi lượt chạy sinh kèm `REPRODUCE.md` (câu hỏi, lệnh chạy, môi trường,
số liệu) để ai cầm thư mục run cũng chạy lại được.
lần chạy thật đầu tiên đã ra báo cáo có bảng `nDCG@10 68,1 → 72,3, p<0,01` trong
khi thí nghiệm **chưa chạy**, kèm tham khảo bịa (`arXiv:2310.12345`). Lượt chạy
thứ hai lộ thêm: model giấu số bịa trong mục con `### 4.2 ... Kết quả` (matcher
`##` bỏ sót `###`) và viết "các kết quả đã khẳng định giả thuyết" ở Thảo luận/
Kết luận trong khi stdout chỉ có một dòng ERROR. Nên khi chưa có số liệu thật:
- thay cả **Tóm tắt** lẫn mục **Kết quả**, **mọi mục con `###...kết quả`**, và toàn
  bộ mục **Thảo luận** (không số liệu thì không thể có thảo luận về phát hiện);
- mục **Kết luận** giữ khung + phần "hướng tiếp theo", thay phần còn lại;
- mục Tài liệu tham khảo → thay bằng đúng paper đã tra về (có URL thật).

**Chạy code AI viết: MẶC ĐỊNH TẮT.** Bật cần tick và xác nhận. Khi bật, code chạy
trong sandbox 3 tầng (`core/sandbox.py`), tự chọn theo máy:

| tầng | cách ly | khi nào dùng |
|---|---|---|
| `wsl` | user Linux riêng + venv riêng + **cắt mạng** (`unshare -n`) + hạ quyền (`setpriv`) + timeout | WSL có sẵn; cần bấm **Chuẩn bị sandbox** một lần (tạo user `crewjail` + venv + cài numpy/scipy/scikit-learn/pandas/matplotlib + **kiểm chứng từng gói**) |
| `docker` | `--network none --read-only`, RAM 1g, CPU 2 | tự dùng khi `docker info` chạy được |
| `subprocess` | tiến trình `-I`, cwd riêng, env tối thiểu, timeout | luôn có; **yếu nhất — không chặn mạng/file hệ thống** |

Nút setup hiện đúng lệnh trước khi chạy, xong thì **kiểm chứng từng gói import được
rồi mới báo sẵn sàng** (tránh "thành công giả" như lần trước: user tạo được nhưng
pip fail vì PEP 668). Trạng thái đã kiểm chứng hiện ngay trên trang Crew và được
lưu vào settings — scanner dùng đúng danh sách này để chặn import chưa cài.

Dù tầng nào, code cũng qua **AST scan trước** (`sandbox.scan_code`): chặn import
mạng (`socket/urllib/requests/http…`), sinh tiến trình (`subprocess/os.system`),
đường dẫn tuyệt đối hoặc `..`, `__import__`/`eval` động — và chặn cả **import
chưa cài trong sandbox** (vd `torch`, `gymnasium` chết `ModuleNotFoundError` vì
sandbox cắt mạng không pip được; đã cài: numpy/scipy/sklearn/pandas/matplotlib +
deps). Vi phạm là chặn, không chạy. Prompt coder và checklist của critic đều ràng
đúng allowlist này.

Đã kiểm chứng live trên máy dev (script vô hại, không phải code AI): UID 65534
(không root), mạng `BLOCKED`, hết giờ dừng đúng với exit 124, jail dọn sau chạy.
**Giới hạn đã biết và nói thẳng:** tầng WSL không chặn được việc *đọc* file host
có quyền world-readable (vd `/mnt/c/...`) — netns chỉ cắt mạng. AST scan chặn
đường tuyệt đối/`..` là lớp bù cho đúng lỗ này; với code thí nghiệm thông thường
(không cố tình phá) thì đủ, với mã độc thật thì không.

## Test hồi quy

```powershell
cd python-app
python tests/test_core.py
```

76 test chạy offscreen (stub toàn bộ mạng + storage, không đụng store.json thật).
Nhóm test: markdown (dấu thừa/escape/code), chặn khối (chia chunk từng ký tự vẫn
ra đúng bộ khối), chat (không hiện đoạn dở, dừng, lỗi, thử lại), lịch sử (tạo/đổi
tên/xuất/xóa/tìm/khôi phục/migrate), **hạn mức** (trần ngày, trần phút, dự phòng
chat, đối chiếu server, ghi store hỏng phải báo, giới hạn context/output theo
model), **crew** (chạy trọn 4 chặng, bóc JSON/code, chuẩn hoá JSON lệch kiểu,
chặn bịa số liệu + trích dẫn, dừng, hết quota, model lỗi thì chuyển), dữ liệu dị
biệt, SSE, cuộn luồng.
Bản có mạng thật: `RUN_LIVE=1 python tests/test_core.py` (Windows PowerShell: `$env:RUN_LIVE=1; python tests/test_core.py`).

## Cấu hình AI

Mục **Cài đặt** trên thanh bên trái → dán key từ https://openrouter.ai/keys → Lưu.
Model mặc định: `nex-agi/nex-n2.5-pro:free` (đổi nhanh bằng combo trên trang AI).

## Đóng gói .exe

```powershell
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --onefile --windowed --icon app.ico --add-data "core/theme.qss;core" --name NewsReports app.py
```

`--add-data` bắt buộc: không có nó, exe thiếu `theme.qss` → app mở lên màu trắng.

Dữ liệu lưu local tại `%LOCALAPPDATA%\NewsReports\store.json`.

**Lưu ý cache**: `store.json` dùng chung cho mọi bản NewsReports trên máy (các biến thể khác cũng ghi vào đây). Cache của bản này dùng tiền tố riêng (`news_`, `trend_v4_`, `papers_v2_`) và mọi giá trị đọc ra đều được ép kiểu an toàn — nhưng nếu bạn phát triển biến thể khác, hãy dùng tiền tố cache riêng để tránh xung đột schema.

**Lịch sử chat**: lưu trong `chats` của `store.json` — tối đa 60 cuộc trò chuyện ×
80 lượt, mỗi lượt cắt ở 120.000 ký tự (xem `MAX_CHATS` / `MAX_CHAT_MSGS` /
`MAX_MSG_CHARS` trong `core/storage.py`). Xóa file `store.json` là xóa sạch lịch
sử chat, cache và bookmark.
