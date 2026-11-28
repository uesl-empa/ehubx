# ROM time clustering investigation

ehubX can solve a model on a reduced set of time steps instead of all 8760
hours (reduced-order model, ROM, via `tsam`). This folder investigates how much
that time clustering changes the results (cost, sizing, storage operation), and
compares the existing method with a fix (#57) and with alternatives. It
started from bugs in multi-stage clustering (lost peaks, biased totals) found
in #57.

## Key takeaways

- **#57 fixes correctness**: exact annual totals, peaks kept in every stage,
  no crashes. It does not size better than the current method; the two are
  close (design regret ≤ ~1 % for K ≥ 96 clustered steps on all test data).
- **The ROM cost error comes mainly from storage, not from the profiles.**
  With typical hours, all hours of a cluster share one storage dispatch, so
  the ROM overestimates cost (on a storage-heavy test model: +9.5 % at
  K = 192, still +3.5 % at K = 1460). The
  designs it picks are still close to optimal.
- **Typical days** preserve storage cycling but need extreme-day protection;
  **downsampling** works only with short blocks (≤ 6 h).
- Practical advice: for peak-capacity sizing use K ≥ 384, or check the ROM
  design against a full-year run.

Details and numbers: [REPORT.md](REPORT.md).

## What is where

| Path | Content |
|---|---|
| [REPORT.md](REPORT.md) | Findings, tables, recommendations, limitations: **start here** |
| [PLAN.md](PLAN.md) | Questions, methods compared (M0–M4), metrics, experiment list and status |
| [TYPICAL_DAYS_ANALYSIS.md](TYPICAL_DAYS_ANALYSIS.md) | Proposal for typical-day clustering in ehubX |
| [notebooks/](notebooks/) | One notebook per experiment, with saved outputs (viewable without running) |
| [models/](models/) | Test models; see [models/README.md](models/README.md) |
| [scripts/](scripts/) | Code to run the cases, cache results and build the notebooks |

## Methods compared

| | Method |
|---|---|
| M0 | Full horizon (8760 h), the reference |
| M1 | Current ehubX typical hours (`main`) |
| M2 | Typical hours with the #57 fix (hand-picked extreme hours, exact means) |
| M3 | Typical days (24 h periods) |
| M4 | Downsampling to K contiguous blocks |

## Reproducing

Requires the `ehubx` conda environment and Gurobi (licence allows 3
parallel solves). Results are cached in `results/` (git-ignored).

```
cd scripts
python run_batch.py E1b        # pre-compute the runs of an experiment
python build_notebooks.py      # rebuild and execute all notebooks from the cache
```

Each method is run from its pinned ehubX commit (extracted automatically with
`git archive`). The SwissX profiles are internal and not in this repository;
see [models/swissx/README.md](models/swissx/README.md).
