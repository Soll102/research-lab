# AI Labs — Research Radar

Desktop app built with PySide6: HackerNews / Dev.to news + GitHub trending (1:1 with github.com/trending) + OpenRouter AI chat + an automated research/paper pipeline ("Labs").

Code lives in `python-app/`. Detailed guide: [python-app/README.md](python-app/README.md).

> Renamed from *NewsReports* to *AI Labs* on 2026-10-17. Old data in
> `%LOCALAPPDATA%\NewsReports` is adopted automatically on first launch.

## Features (new design — Slate theme)

- **Left sidebar**: News / Trending / Papers / AI / Saved / Labs / Settings (replaces the old top tabs)
- **News**: cards with colored source badges (HN amber / Dev.to green), multi-select for AI processing, debounced search, bookmark with ☆
- **Real trending**: reads `github.com/trending` directly (Day / Week / Month + language filter), shows **"+N stars today/this week/this month"**; network errors fall back to the Search API; repo search box (Enter to search by keyword + language filter, ✕ to return to trending)
- **Research papers**: 4 free keyless sources — **arXiv** (newest), **HuggingFace Daily Papers** (hot today), **Semantic Scholar** & **OpenAlex** (most cited); search by topic + year range; open PDF straight from the card; select papers for AI summarization / idea generation
- **AI chat (multiple conversations)**: left column lists chats — create / rename / export .md / delete / search (diacritic-insensitive); answers appear **block by block, each block once** (no per-character typing) with a **Stop** button; markdown rendered by a custom parser so no stray characters leak; follow-up questions carry the full conversation context; model + length selectors on the page; multi-line input (Enter sends, Shift+Enter newline); "Selected" chips with inline ✕
- **Labs (crew engine)**: 4 task kinds — **Scientific Paper**, **Research**, **Literature Survey**, **Future Forecast**; 11-node DAG (Manager → Literature/Data/Experiment in parallel → Evidence → Verify → Synthesizer → Critic + Idea → Writer → Reviewer with ≤2 revise rounds); **Experiments checkbox** (off by default = literature-only paper, no sandbox needed; on = real sandboxed code execution); **3 budget modes** (Eco / Balanced / Premium); **Deep mode** (pool ~150 + triage); 8 paper sources with 2-round rerank; **Pause at gates** (approve/stop at literature, plan, quality); **QC & Polish** (deterministic scans + Crossref reference check + controlled polish); **BibTeX / RIS / LaTeX** export; in-app **3-tab output** (Progress / Report / Artifacts); PDF export; thinking display; anti-fabrication gates
- **Saved**: dedicated page collecting bookmarked news and papers
- **Custom radar icon** for the exe (Slate theme)

## Run

```powershell
cd python-app
python -m pip install -r requirements.txt
python app.py
```

## Build exe

```powershell
cd python-app
.\build_exe.ps1
```

Exe: `python-app/dist/AI Labs.exe`. Use the script rather than a raw
`pyinstaller` command — it bundles `core/theme.qss` (without it the app opens
white) and matplotlib (the token HUD chart is missing otherwise).
