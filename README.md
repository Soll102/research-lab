# AI Labs

AI Labs is a Windows desktop app for finding research papers, reviewing evidence, and drafting a report. In **Labs**, you can start with a question or work from results you already have. The app saves the sources, review decisions, and draft in a local workspace so you can return to them later.

![Labs setup in AI Labs: choose a research mode on the left and review progress on the right](docs/assets/labs-workspace.png)

*The Labs setup from the current development build. Older builds may show additional setup controls.*

## Run on Windows

Install Python 3.11 or later. From the repository root in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r python-app/requirements.txt
.\.venv\Scripts\python.exe python-app/app.py
```

For AI chat and Labs runs, add your OpenRouter API key in **Settings** or set `OPENROUTER_API_KEY` in `python-app/.env`. Use [`.env.example`](python-app/.env.example) as a template and keep the real file out of Git. The model list and quotas depend on OpenRouter.

## Start a Labs run

| Choose | Use it when |
| --- | --- |
| **Nghiên cứu đề tài** (Research a topic) | You have a question and need to find, compare, and cite sources. |
| **Viết từ kết quả** (Write from results) | You already have measurements, notes, or logs and want to turn them into a draft. Review those inputs in **Materials** before authorizing their use. |

1. Choose or create a workspace. Enter a focused question and attach material with **Chọn tệp** if needed. Open **Giới hạn** to adjust the defaults: 3,000 words and up to 80 model requests.
2. Start the run. Labs pauses for your review of the **direction → sources → method → draft**. If a review is left unanswered for 15 minutes, use **Runs → Resume** to return without restarting.
3. Read the draft in **Report**. Use **Artifacts** to check where claims came from and what the reviewer flagged.

Try this as a first question:

> Compare exact and approximate attention for long-context Transformers. For each method, note the datasets, hardware, and metrics used. Flag comparisons the published results don't support.

You can enter the question in Vietnamese; Labs drafts the article in English. The two default modes do not run new experiments. [Experimental execution](python-app/README.md) requires separate setup and permission.

## What stays in the workspace

- **Sources and evidence:** `01_papers.json`, `01i_citation_map.json`, and `evidence_ledger.json`.
- **Review decisions:** `human_decisions.json` and unresolved findings in `readiness.json`.
- **Draft and resume state:** `08_report.md` and `context/checkpoint.json`.

These files live in the workspace's `runs/<run-id>/` folder. Exports include Markdown, PDF, BibTeX, RIS, and LaTeX. A reviewed draft still needs your own check before publication. Text from attachments may be sent to the configured AI provider during a run.

Outside Labs, use **Papers** to browse papers, **News** and **Trending** to follow tech news and GitHub projects, **Saved** for bookmarks, and **AI** for separate chat conversations.

## Benchmarks and development

- [LabsPaperBench](python-app/benchmarks/labs/README.md): compare writing, discovery, and full-pipeline runs against a single-pass baseline. **Labs → Công cụ → Benchmark** opens the panel.
- [PaperWritingBench](python-app/benchmarks/paper_writing/README.md): writing evaluation with separate model and human review.
- [LabsResearchBench](python-app/benchmarks/research/README.md): research and material-handling checks.
- [Technical guide](python-app/README.md): architecture, workspaces, exports, and Windows packaging.

```powershell
# Validate local benchmark inputs without calling a model
.\.venv\Scripts\python.exe python-app/benchmarks/labs/benchmark.py validate

# Run offline regression tests
.\.venv\Scripts\python.exe -m pip install pytest pytest-subtests
.\.venv\Scripts\python.exe -m pytest python-app/tests -q
```

AI Labs uses Python and PySide6. The source entry point is `python-app/app.py`; research and desktop code live in `python-app/core/`.
