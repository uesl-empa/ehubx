# SwissX full solves with eight time-reduction runs (M0 to M6)

![Five methods to reduce the time steps](time_reduction.gif)

The code change adds four time-reduction methods to ehubX. The methods are the same as in four other
energy system models: STEM, PyPSA-Eur, MANGO and Nexus-e.
With these methods, you can compare the ehubX clustering with other methods on the same model.

The animation shows each method in a simple form. It shows the principle, not the exact algorithm.
The data in the animation is synthetic.

This folder is part of the ROM clustering investigation in `docs/dev/rom_clustering_investigation/`.
That investigation uses SwissX for clustering only. This folder adds full solves of SwissX,
with the full year (8,760 hours) as reference.

**Run names:** this folder uses the run names M0 to M6 in the table "Results with SwissX".
M0, M1 and M2 have the same meaning as in `../PLAN.md`.
M3 to M6 in this folder are different methods from M3 and M4 in `../PLAN.md`.

## New methods

The code change adds four values to `RomMethod` in `src/ehubx/core/rom.py`:

| `RomMethod` | Model | What the method does | Time steps per stage |
|---|---|---|---|
| `TIMESLICES_STEM` | STEM (PSI) | 4 seasons × 3 day types × 24 hours. A public holiday is a Sunday. Each time slice gets the mean of its hours. | 288 |
| `SEGMENTS_TSAM` | PyPSA-Eur | tsam divides the full horizon into segments of neighbouring hours with similar values. Each segment gets the mean of its hours. | `num_ts_target` |
| `TYPICAL_DAYS_KMEDOIDS` | MANGO (Empa) | The peak day of each demand profile stays as a separate day. k-medoids puts all other days into groups. Each group gets the values of a real day. | (`num_typical_days` + peak days) × 24 |
| `SAMPLE_DAYS` | Nexus-e (CentIv) | The model uses every n-th day. The next n − 1 days are copies of it. | (365 / n, rounded up) × 24 |

For all four methods:
- Each horizon hour goes to one reduced time step. The weight of a step is the number of its hours.
- All stages get the same number of time steps.
- Storage levels stay on the full horizon (through the time map), as with `CLUSTER_TSAM`.
- `TIMESLICES_STEM`, `TYPICAL_DAYS_KMEDOIDS` and `SAMPLE_DAYS` need a horizon of full days (a multiple of 24).

## Settings

`RomSettings` has three new arguments:

| Argument | Default | Used by | Meaning |
|---|---|---|---|
| `calendar_year` | `None` | `TIMESLICES_STEM` | Year of the first horizon hour (1 January, 00:00). Necessary for this method. |
| `num_typical_days` | `6` | `TYPICAL_DAYS_KMEDOIDS` | Number of typical days, without the peak days. |
| `sample_every_n_days` | `2` | `SAMPLE_DAYS` | Interval in days. |

`SEGMENTS_TSAM` uses `num_ts_target` as the number of segments.

## Examples

```python
from ehubx import RomMethod, RomSettings

# STEM time slices (profiles of the year 2025)
ehubx.rom(rom_settings=RomSettings(method=RomMethod.TIMESLICES_STEM, calendar_year=2025))

# PyPSA-Eur segmentation with 140 segments
ehubx.rom(rom_settings=RomSettings(method=RomMethod.SEGMENTS_TSAM, num_ts_target=140))

# MANGO: 6 typical days plus peak days
ehubx.rom(rom_settings=RomSettings(method=RomMethod.TYPICAL_DAYS_KMEDOIDS, num_typical_days=6))

# Nexus-e: every second day
ehubx.rom(rom_settings=RomSettings(method=RomMethod.SAMPLE_DAYS, sample_every_n_days=2))
```

After `rom()`, use `ehubx.build()` as usual.

## Details

**`TIMESLICES_STEM`**
- Seasons: winter (Dec–Feb), spring (Mar–May), summer (Jun–Aug), autumn (Sep–Nov).
- Day types: working day, Saturday, Sunday.
- Public holidays (Switzerland): 1 and 2 January, Good Friday, Easter Monday, Ascension, Whit Monday,
  1 August, 25 and 26 December. The function `swiss_holidays(year)` gives these dates.
- The annual sums do not change.

**`SEGMENTS_TSAM`**
- The settings are the same as in PyPSA-Eur (`scripts/time_aggregation.py`): one period over the full horizon,
  `segmentation=True`. Before the segmentation, each series is divided by its largest absolute value.
- The time order does not change. The annual sums do not change.

**`TYPICAL_DAYS_KMEDOIDS`**
- Peak days: the day with the maximum of each demand profile (`TimeSeriesKind.DEMAND`) that is not constant.
  A day that is the peak day of more than one profile counts one time.
- k-medoids uses the daily profiles of all series, scaled from 0 to 1 (min-max). The start is deterministic.
- A stage with fewer peak days gets more typical days. Thus all stages get the same number of days.
- **No scaling:** each group gets the values of a real day. Thus the annual sums of the profiles can change.
  This is closest to MANGO.

**`SAMPLE_DAYS`**
- Day 2 is a copy of day 1, day 4 is a copy of day 3, and so on (for `sample_every_n_days=2`).
- Nexus-e uses a factor of 2 for hydro storage. ehubX does not need this factor, because the storage levels
  stay on the full horizon.

## Tests

The file `tests/tests_core/test_rom_methods.py` contains 16 tests. The tests use two stages with one full year
of synthetic data. They examine these items:
- The weights of each stage add up to the number of horizon hours.
- All stages have the same number of time steps.
- The methods do not change the input data.
- STEM and segmentation keep the annual sums.
- STEM: 288 time slices. Holidays go to the Sunday time slices. STEM needs `calendar_year`.
- Segmentation: the segments are continuous and their number is correct.
- MANGO: each day is a real day. Each peak hour keeps its value. The number of days is correct.
- Nexus-e: each second day is a copy of the day before.
- The time map file is correct.

Run the tests:

```bash
python -m pytest tests/tests_core/test_rom.py tests/tests_core/test_rom_methods.py -q
```

## Results with SwissX

The methods were used on SwissX (`CH_REF_2030_2040_2050_Base_Nov26`, 4 stages: S1 2025, S2 2030, S3 2040,
S4 2050). Solver: Gurobi 12.0.1, barrier method, no crossover, `BarConvTol 1e-5`. Computer: ETH Euler cluster.
M0 is the full year without time reduction.

| Run | Method | Time steps per stage | Total cost (MCHF) | Difference to M0 | Solver time | Total run time | Peak memory |
|---|---|---|---|---|---|---|---|
| M0 | Full year (no reduction) | 8,760 | 126,313.9 | – | 3 h 57 min (16 threads) | 9 h 45 min | 54 GB |
| M1 | `CLUSTER_TSAM`, `main` (old method) | 140 | 117,676.3 | −6.8 % | 39 min | 1 h 15 min | 9.7 GB |
| M1b | `CLUSTER_TSAM`, `main` + one-line fix | 140 | 126,889.3 | +0.5 % | 41 min | 1 h 22 min | 9.2 GB |
| M2 | `CLUSTER_TSAM`, reworked clustering (#57) | 140 | 126,490.3 | +0.1 % | 46 min | 1 h 20 min | 9.8 GB |
| M3 | STEM: `TIMESLICES_STEM` | 288 | 106,860.6 | −15.4 % | 1 h 32 min | 2 h 10 min | 14.7 GB |
| M4 | PyPSA-Eur: `SEGMENTS_TSAM` | 140 | 115,434.6 | −8.6 % | 28 min | 1 h 01 min | 9.6 GB |
| M5 | MANGO: `TYPICAL_DAYS_KMEDOIDS` | 288 | 129,199.0 | +2.3 % | 2 h 00 min | 2 h 38 min | 15.1 GB |
| M6 | Nexus-e: `SAMPLE_DAYS` | 4,392 | 125,892.2 | −0.3 % | 1 h 44 min | 4 h 31 min | 35.9 GB |

- Solver time: Gurobi barrier method only. M1 to M6 use 8 threads.
- Total run time: all steps of the job. The steps are: read the model, reduce the time steps, build the model,
  solve the model and write the results. The last step takes a large part of the time (M0: 40 min).
- The number of threads changes the speed. It does not change the result.

### Main changes compared with M0

Cost for each part, for all stages together:

| Cost part | M0 (MCHF) | M1 | M1b | M2 | M3 | M4 | M5 | M6 |
|---|---|---|---|---|---|---|---|---|
| Investment (CAPEX) | 75,677 | −10.1 % | −1.0 % | −1.5 % | −20.5 % | −11.7 % | −0.9 % | −0.1 % |
| Fixed operation and maintenance | 34,384 | −10.6 % | −2.1 % | −2.8 % | −20.0 % | −12.3 % | −0.8 % | −0.1 % |
| Variable operation and maintenance | 6,559 | +2.4 % | +1.3 % | +0.6 % | −0.5 % | −2.4 % | +9.4 % | −0.2 % |
| Imports | 28,312 | +10.7 % | +8.6 % | +10.1 % | +10.7 % | +8.6 % | +8.7 % | 0.0 % |
| Export revenue | 18,618 | +3.0 % | +2.5 % | +3.6 % | +0.4 % | +0.4 % | −4.3 % | +1.3 % |
| Total | 126,314 | −6.8 % | +0.5 % | +0.1 % | −15.4 % | −8.6 % | +2.3 % | −0.3 % |

Installed capacity in 2050 (S4):

| Technology | Unit | M0 | M1 | M1b | M2 | M3 | M4 | M5 | M6 |
|---|---|---|---|---|---|---|---|---|---|
| Heat pumps, buildings | GW | 28.3 | −53 % | 0 % | 0 % | −68 % | −37 % | 0 % | 0 % |
| Batteries | GWh | 19.1 | −51 % | −47 % | −50 % | −52 % | −51 % | −26 % | −16 % |
| Underground gas storage | GWh | 2,043.5 | −90 % | −5 % | −3 % | −21 % | −44 % | −45 % | 0 % |
| Thermal storage, district heat | GWh | 4.3 | +2026 % | +35 % | +36 % | +707 % | −18 % | −18 % | +18 % |
| Gas turbines and CHP | GW | 1.6 | +64 % | +11 % | +11 % | +91 % | +52 % | +11 % | +2 % |
| Fuel cells | GW | 1.7 | −48 % | −19 % | −21 % | −100 % | −54 % | +20 % | −2 % |
| Electrolysers | GW | 2.3 | −20 % | −27 % | −27 % | −58 % | −48 % | −5 % | +22 % |
| Hydrogen tanks | GWh | 13.6 | −8 % | −7 % | −16 % | −80 % | −100 % | −9 % | +20 % |
| Gasifiers (wood, MSW) | GW | 2.6 | −41 % | −5 % | −13 % | −38 % | −19 % | −23 % | +4 % |
| Methanol tanks (e-methanol) | GWh | 1,050.2 | −17 % | −16 % | −14 % | −88 % | +36 % | −15 % | +23 % |
| PV on roofs | km² | 186.3 | −2 % | +5 % | +2 % | −7 % | −2 % | −4 % | 0 % |
| Direct air capture | kt/h | 0.5 | +37 % | +15 % | +6 % | +39 % | +26 % | −17 % | +4 % |

Main points:

1. **The peak hour sets the size of the heat pumps in buildings.** M1b, M2 and M5 keep the extreme hours,
   and M6 keeps half of all days. Thus they get the same heat pump capacity as M0. M1, M3 and M4 do not keep the peak hour.
   Thus they install much fewer heat pumps. This is the main cause of their lower investment cost.
2. **M1 to M4 have approximately half of the battery capacity of M0.** M5 has −26 %, M6 has −16 %.
   The model sees fewer different days. Thus it moves less energy within a day.
3. **M1b, M2 and M6 keep the seasonal storage** (underground gas storage −5 %, −3 % and 0 %).
   M1 has −90 %. M4 and M5 have approximately −45 %.
4. **M1 to M5 import 9 to 11 % more energy cost than M0. M6 imports the same as M0 (0.0 %).**
   M6 keeps one real day of each two days. Thus the cause of the additional imports is the loss of the
   variation between days, not the time reduction itself. In M2, a lower investment cost almost compensates
   for the higher import cost. Thus two errors cancel in the small total error of M2 (+0.1 %).
5. **M1 and M3 install too much thermal storage for district heat** (+2,026 % and +707 %).
6. **STEM (M3) installs no fuel cells and much less hydrogen and e-methanol equipment.**
   Average days remove the variation that this equipment uses.
7. **MANGO (M5) has the highest cost.** MANGO uses real days and does not scale them.
   Thus the annual sums of the profiles change. For example, the CO₂ emissions in S1 are 36.0 Mt, not 34.0 Mt.
8. **Nexus-e (M6) is closest to M0 for most values** (total cost −0.3 %). But it has 31 times more time steps
   than M2 and a 3.4 times longer run time (4 h 31 min). M2 gets a similar total error in 1 h 20 min.

Limits of this comparison:
- The comparison includes costs and capacities. It does not include annual energy flows.
- The results are for one model (SwissX) and one set of input data.

## Files in this folder

| File | Content |
|---|---|
| `README.md` | This document |
| `time_reduction.gif` | Animation of the five methods |
| `make_animation.py` | Script that makes the animation (`python make_animation.py`) |
