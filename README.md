# Research Lab

Research Lab is a Windows research workspace for finding papers and turning a question or existing results into a draft you can trace back to its evidence.

[Install](#install) · [First session](#first-session) · [Local data](#local-data) · [Build and test](#build-and-test)

**Supported:** Windows with Python 3.11 or later · **Status:** Development build · **Provider:** OpenRouter

![Research Lab setup showing the research and writing workflows](docs/assets/labs-workspace.png)

*Pick a workflow on the left, then follow its review checkpoints on the right.*

## Install

From the repository root in PowerShell:

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r python-app/requirements.txt
.\.venv\Scripts\python.exe python-app/app.py
~~~

The **Research Lab** window opens without a provider key. To use AI Chat or run Labs, add an OpenRouter key in **Settings**, or set `OPENROUTER_API_KEY` in `python-app/.env` using [the example configuration](python-app/.env.example). Keep the real key out of Git.

## First session

1. Open **Labs**, create or select a workspace, and choose **Research a topic**. For a draft based on measurements you already have, choose **Write from results** and explicitly approve which materials the app may use.
2. Enter a focused question, such as “Compare exact and approximate attention for long-context Transformers. For each approach, identify the data, hardware, and metrics behind the reported results.”
3. Select **Start research**. Review **Direction**, **Sources**, **Method**, and **Draft** when prompted. If an unanswered review pauses the run, resume it from **Runs**.
4. Open **Report** for the draft and **Artifacts** for the sources and evidence ledger. Export the draft as Markdown or PDF when ready.

You can enter questions in Vietnamese; Labs drafts the article in English. The default workflows do not run new experiments. A completed draft still needs independent review.

## Local data

| Data | Where to find it | What leaves the device |
| --- | --- | --- |
| App state and preferences | `%LOCALAPPDATA%/ResearchLab`; an existing populated `AILabs` or `NewsReports` folder is reused | Kept locally as app state. Text used in an AI request is sent to the configured provider. |
| Research outputs | Your selected workspace, under `runs/<run-id>/` | Search terms go to discovery services. Text from selected attachments may go to the model provider during a run. |
| Provider key | **Settings**, environment variable, or local `python-app/.env` | Used to authenticate API requests. Do not attach it to reports or issue logs. |

To restore a project elsewhere, back up the selected workspace, including its `runs` folder. Look for `08_report.md`, `evidence_ledger.json`, and `human_decisions.json` when reviewing a previous run.

## Build and test

The runtime install above uses `requirements.txt`. For the isolated Windows test
environment, install the hash-locked test dependencies and check them before
running the offline runner:

~~~powershell
# From the repository root; the virtual environment must already exist.
.\.venv\Scripts\python.exe -m pip install --disable-pip-version-check --require-hashes -r python-app/requirements-win-test.lock.txt
.\.venv\Scripts\python.exe -m pip check
~~~

`tests/run_offline.py` creates a disposable source/profile tree and has four
explicit modes. Run all four when checking a development change:

~~~powershell
.\.venv\Scripts\python.exe -I -B -X utf8 python-app/tests/run_offline.py collect
.\.venv\Scripts\python.exe -I -B -X utf8 python-app/tests/run_offline.py test
.\.venv\Scripts\python.exe -I -B -X utf8 python-app/tests/run_offline.py validate-labs
.\.venv\Scripts\python.exe -I -B -X utf8 python-app/tests/run_offline.py validate-research
~~~

These are offline development checks. They do not call a provider or certify a
package, CI run, or release.

For Windows packaging, see the [build guide](python-app/BUILD_WINDOWS.md) and [technical guide](python-app/README.md). For a startup issue, record the operating system, the app version or commit, and the exact error after redacting credentials and private data.

## More documentation

- [Technical guide](python-app/README.md): app architecture, research workspaces, experimental execution, and exports.
- [LabsPaperBench](python-app/benchmarks/labs/README.md): compare runs against a single-pass baseline.
- [PaperWritingBench](python-app/benchmarks/paper_writing/README.md): evaluate writing separately from model and human review.
- [LabsResearchBench](python-app/benchmarks/research/README.md): check research and material handling.
