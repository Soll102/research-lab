# Reproduce run run-20261019-210936

Question: Attention Is All You Need: Can Small Models beats Modern LLMs like claude and gpt? how to make strong small agent that can work in a laptop with least error and understand user question, context and know what to do in every situations.

## Re-run the experiment

```powershell
cd work
python experiment.py
```

## Required environment

- Python 3 (WSL sandbox: dedicated user, no network, timeout 120s)
- Pip packages: numpy, scikit-learn, matplotlib, pandas (see the 'Prepare Sandbox' button on the Crew page)
- Seed: the code contract requires seeding every random function (`random.seed`/`np.random.seed`)
- Backend used: (not run)

## Metrics measured in this run

- (no metrics in this run — see 05_results.json for why)

## Trace (53 steps, see run.json for details)

- Models used: {'minimax/minimax-m3.1-flash:free': 26}
- Total requests: 26, tokens: 129393
- Peer review: Revise
- Artifact: 00_question.md, 01_papers.json, 04_experiment.py, 05_results.json, 08_report.md, run.json
