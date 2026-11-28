# ROM clustering investigation: findings so far

Plan and method definitions (M0–M4): `PLAN.md`. Details, plots and code per
experiment: `notebooks/`. Test models: `models/README.md`. Follow-up on
typical days: `TYPICAL_DAYS_ANALYSIS.md`.

K is the clustered-step target; *ROM cost error* is the ROM objective vs. the
full-horizon (M0) objective; *design regret* is the cost of operating the ROM
design over the full year (capacities fixed) vs. M0.

## Main findings

1. **Correctness (E0, E1).** M2 (#57) gives exact weighted totals and keeps
   peaks in every stage, and it no longer crashes on multi-stage models. M1
   (main) biases totals and can lose extremes in multi-stage models.
2. **ROM cost error is dominated by storage, not by profile error (E1, E7).**
   With typical hours, all hours of a cluster share one storage dispatch. On
   `pv_bat`, M2 overestimates cost by +9.5 % at K=192 and +3.5 % at K=1460.
   Without storage (`*_nostor` models), the error is below 1 %.
3. **Design regret is much smaller than the ROM cost error (E1b).** For K ≥ 96
   the M2 regret on `pv_bat` is 0.15–1.25 %. M1 is *not* worse: at K=96–384 its
   regret is lower (0.07–0.35 %). M2 is better only at K=48 and K ≥ 768.
4. **That M1/M2 regret gap is mostly an artefact of the 5 CHF/kWh backup heat
   price (E1c).** M2 keeps only the single peak hour, so it sizes heating
   3–6 kW too small. With backup heat at 1.0 CHF/kWh (same M0 optimum), M2
   regret drops to 0.11–0.22 % at K=96–384, close to M1 (0.03–0.12 %).
5. **Typical days (M3, no extreme days) fix the storage error but miss the
   cold snap (E4).** The ROM cost error is +0.96 % at K=192, but the regret is
   +8.1 % at K=192 and +70–227 % at K ≤ 96 (no boiler). The cost error does not
   converge (+1.3–1.6 % at K=384–1460), and the regret plateaus at about 1.2 %.
6. **Downsampling (M4) works only with short blocks (E4).** Blocks of about
   11 h or longer (K ≤ 768) remove storage from the design (regret +21–46 %).
   With 6 h blocks (K=1460) the regret is 0.78 %, and with 3 h blocks (K=2920)
   +0.98 % cost error and 0.16 % regret.

### Design regret on `pv_bat` (backup heat 5.0 vs. 1.0 CHF/kWh)

| K | M1, 5.0 | M2, 5.0 | M1, 1.0 | M2, 1.0 |
|---|---|---|---|---|
| 48 | 12.05 % | 6.34 % | 12.05 % | 5.23 % |
| 96 | 0.07 % | 0.79 % | 0.07 % | 0.11 % |
| 192 | 0.07 % | 1.25 % | 0.03 % | 0.22 % |
| 384 | 0.35 % | 0.69 % | 0.12 % | 0.17 % |
| 768 | 0.31 % | 0.26 % | 0.15 % | 0.12 % |
| 1460 | 0.21 % | 0.15 % | 0.06 % | 0.07 % |

7. **The M1/M2 picture holds on other data (E8).** On two other noise seeds
   (`pv_bat_s1`, `pv_bat_s2`) and a sharp 1-day cold snap (`pv_bat_sharp`), all
   regrets at K=96–768 are ≤ 1.02 %. M1 is better at K=96–192 in every case
   (by 0.1–0.6 percentage points); from K=384 the two are within 0.15 points.
   M2 under-sizes heating by 1–6 kW in every case.
8. **A simple near-peak cluster does not fix M2 reliably (E2p).** Variant M2p*n*
   adds one cluster per series holding its *n* highest hours below the peak
   (within the top 20 % of its range). On `pv_bat`, M2p24 cuts the regret at
   K=192 from 1.25 % to 0.27 %, but it is worse than M2 at K ≥ 768
   (0.67–0.98 % vs. 0.15–0.26 %) and at K=48. M2p8 helps on the two other
   seeds at K=96–192, but is worse than M2 on the sharp cold snap
   (0.41–0.52 % vs. 0.12–0.41 %). Averaging many hours into one cluster is
   coarser than what the regular clusters give at larger K.

### Design regret on the other data (E8) and with near-peak clusters (E2p)

Regret (heating capacity HP + Boiler in kW). M0 heating: `pv_bat` 113.5,
`pv_bat_s1` 113.0, `pv_bat_s2` 109.8, `pv_bat_sharp` 126.4.

| Model | K | M1 | M2 | M2p8 | M2p24 |
|---|---|---|---|---|---|
| `pv_bat` | 96 | 0.07 % (116.2) | 0.79 % (109.2) | 0.62 % (110.7) | 0.62 % (114.3) |
| | 192 | 0.07 % (113.6) | 1.25 % (107.8) | 0.67 % (109.8) | 0.27 % (112.5) |
| | 384 | 0.35 % (112.7) | 0.69 % (110.5) | 0.69 % (110.2) | 0.72 % (109.8) |
| | 768 | 0.31 % (112.5) | 0.26 % (112.8) | 0.50 % (111.5) | 0.98 % (108.7) |
| | 1460 | 0.21 % (112.5) | 0.15 % (113.2) | 0.25 % (112.6) | 0.67 % (110.0) |
| `pv_bat_s1` | 96 | 0.39 % (113.2) | 0.81 % (108.4) | 0.60 % (108.6) | |
| | 192 | 0.46 % (110.8) | 1.02 % (107.6) | 0.67 % (109.2) | |
| | 384 | 0.78 % (109.5) | 0.64 % (109.0) | 0.54 % (111.0) | |
| | 768 | 0.32 % (112.0) | 0.36 % (111.5) | 0.49 % (111.3) | |
| `pv_bat_s2` | 96 | 0.11 % (110.3) | 0.89 % (108.2) | 0.07 % (111.1) | |
| | 192 | 0.26 % (109.2) | 0.95 % (106.3) | 0.34 % (108.5) | |
| | 384 | 0.29 % (108.5) | 0.33 % (107.6) | 0.30 % (107.9) | |
| | 768 | 0.29 % (108.6) | 0.32 % (107.9) | 0.28 % (108.3) | |
| `pv_bat_sharp` | 96 | 0.26 % (131.1) | 0.41 % (125.2) | 0.41 % (123.7) | |
| | 192 | 0.11 % (128.7) | 0.18 % (125.2) | 0.52 % (122.3) | |
| | 384 | 0.10 % (128.1) | 0.23 % (125.5) | 0.47 % (123.0) | |
| | 768 | 0.16 % (127.4) | 0.12 % (126.9) | 0.50 % (123.0) | |

With backup heat at 1.0 CHF/kWh (`pv_bat_bak1`), M2p8 regret is 0.10–0.23 %
for K ≥ 96, the same as M2 (0.07–0.22 %).

## Recommendations

- Merge #57 (M2) for correctness, not for better sizing.
- Do not add the simple near-peak cluster: it helps at some K and hurts at
  others. M2's heating shortfall is small (regret ≤ 1.3 % for K ≥ 96 on all
  test data). Users who size peak capacity with a ROM should use K ≥ 384 or
  add a safety margin; this could go into the user guide.
- For storage-heavy models where operating cost matters, typical days with
  extreme-day protection (see `TYPICAL_DAYS_ANALYSIS.md`), or downsampling to
  about 3 h blocks if ~3,000 steps are affordable.

## Limitations

- All sizing and regret results come from one synthetic single-stage model
  family (`pv_bat` and its variants). No real model has been solved yet.
- Regret mode fixes technology capacities only (not networks).
- Solve times are indicative: up to 6 runs shared the machine.
- The near-peak variant (M2p) is implemented in `scripts/run_case.py`, not in
  ehubX, and only one simple rule was tested.
- SwissX is used for clustering only (no solves).
