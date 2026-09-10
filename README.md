# zybooks-agent

Extra-credit / semester project: an automation agent that detects, extracts,
and solves interactive ZyBooks-style activities inside an **instructor-approved
demo sandbox chapter** — not a real graded course — and logs every attempt for
a Data Science analysis of where automation succeeds, fails, and where ML is
actually load-bearing.

## Scope guard (read this first)

The sandbox chapter lives on the same platform/account as real coursework.
`config.py` requires `ALLOWED_CHAPTER_CODES` to be set, and `interact.py`
checks every write action against it. **Nothing in this codebase touches a
chapter outside that list.** If you widen scope, widen it deliberately in
`.env`, not by patching around the check.

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
cp .env.example .env   # fill in ZYBOOKS_EMAIL/PASSWORD, ALLOWED_CHAPTER_CODES, DEEPSEEK_API_KEY
```

## Before running anything live

Every selector in `detector.py`, `extractor.py`, `interact.py`, and
`evaluator.py` is a placeholder. Open the sandbox chapter in a real browser,
inspect the actual DOM (devtools, Elements tab — not the network tab), and
replace them. Nothing here will work against the live page until that pass
is done.

## Pipeline

```
detector.py -> extractor.py -> classifier.py -> solver/* -> interact.py -> evaluator.py -> logger.py
```

Run one activity end-to-end:

```bash
python -m zybooks_agent.run_session --chapter 7.3 --url "<sandbox chapter URL>"
```

## Data Science component

`logger.py` writes every attempt to SQLite (`logs/attempts.db`) using the
Field schema from the assignment. `classifier.py` trains the ML-vs-no-ML
classifier against a hand-labeled CSV, validated with k-fold cross-
validation — no live session required for that half.
See `notebooks/02_data_science_analysis.ipynb` for the writeup: which
activity types are easiest, which produce the most errors, confidence vs.
correctness, time cost, retry rate, and the major failure modes.
