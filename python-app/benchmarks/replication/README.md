# QA-01: MT-Bench and retry contracts

Run from the root of a clean copy with a disposable profile, no `.env` or
`experiments/`, and the app's test dependencies installed:

```powershell
python -I -B -X utf8 -m pytest -p no:cacheprovider -q python-app/tests/test_mt_bench_pipeline.py python-app/tests/test_retry_from.py
```

`mt_fixture.jsonl` contains three original, synthetic two-turn examples written
for these tests and released under **CC0-1.0**. No FastChat text is included.
Each row carries the source ID `qa01-mt-synthetic-v1` and usage rights. The
fixture is UTF-8 without BOM, with LF including the last newline. Its separate
SHA-256 pin covers the exact bytes, without line-ending normalization.

## Explicit integration check (not part of pytest)

Supply an authorized local copy of FastChat's original `question.jsonl`:

```powershell
python -I -B -X utf8 python-app/benchmarks/replication/mt_bench.py --canonical "C:\path\to\question.jsonl"
```

Revision `587d5cfa1609a43d192cedb8441cac3c17db105d`, SHA-256
`119565adbab82227089cefdb44c8d7e2cf04dc0a0ec233634c82e7d4e2a944f7`.
Exit 0 requires the pinned bytes, exactly 80 IDs (81 through 160) and both
nonempty turns per ID. Missing/unreadable input reports `blocked` and exits 2;
omitting the argument or providing invalid data also exits 2. No download,
path discovery, fixture fallback, model scoring or experiment execution.

## Case mapping

| Previously depended on | Offline coverage in the two test files |
| --- | --- |
| `run_mt_bench.load_questions` | Bound fixture and follow-ups; independent structural checks on synthetic 81..160 IDs; real identity stays in the explicit command. |
| Changed question with unchanged IDs | Edit either fixture turn and reject by digest; reject a structurally valid synthetic 80-row file under the real pin. |
| `review_mt_bench.validate_review` | Reject fabricated quotes, boolean, nonfinite and out-of-range scores; accept a matched quote. |
| `recover_ref_reviews.recover` | Preserve individual adverse findings through malformed or truncated JSON. |
| `run_lab.report_only_resume` | Check completed predecessors, graph identity, workflow, receipt state and output digests in synthetic checkpoints. |
| Retry CLI and request allowance | Require `--resume-run` for `--retry-from`; enforce 20..100 requests, or 1..100 only for verified report resumes. |

`retry_contract.py` is a read-only CLI preflight, not a runner. It takes a
simulated credential-presence flag in Python (default false), never a key,
and never probes a backend. Even explicit writer/reviewer selection cannot
bypass predecessor verification for the lower allowance. The retry tests
still exercise `core.crew_state.retry_from` for actual archive, invalidation,
receipt rejection and preservation checks, using temporary runs only.
