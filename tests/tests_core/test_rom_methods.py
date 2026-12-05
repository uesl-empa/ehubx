"""Tests for the map-based ROM methods: STEM time slices, PyPSA-Eur segmentation,
MANGO typical days and Nexus-e day sampling"""

from datetime import datetime

import numpy as np
import pytest

from ehubx.core import exceptions, rom
from ehubx.core.common import TimeSeriesKind
from ehubx.core.rom import RomMethod, RomSettings
from ehubx.data.energy_system_data import EnergySystem

from tests.tests_core.test_rom import make_system, series_by_key, values

YEAR = 2023  # 1 January 2023 is a Sunday
HOURS = 8760


@pytest.fixture(name="year_system")
def fixture_year_system() -> EnergySystem:
    """Two stages, one full year, a different number of series per stage"""
    rng = np.random.default_rng(1)
    t = np.arange(HOURS)
    daily = 1 + np.sin((t % 24 - 6) / 24 * 2 * np.pi)
    season = 1 + 0.5 * np.cos(t / HOURS * 2 * np.pi)
    week = np.where((t // 24 + 6) % 7 >= 5, 0.7, 1.0)  # 2023-01-01 is a Sunday
    return make_system(
        demands={
            "S1": {
                "Elec": 100 * daily * week + rng.uniform(0, 10, HOURS),
                "Heat": 200 * season + rng.normal(0, 15, HOURS),
                "Flat": np.full(HOURS, 5.0),
            },
            "S2": {"Elec": 80 * daily * week * season + rng.uniform(0, 30, HOURS)},
        },
        prices={
            "S1": {"Elec": 50 + 20 * daily + rng.uniform(0, 5, HOURS)},
            "S2": {"Elec": 60 + 30 * daily + rng.uniform(0, 5, HOURS)},
        },
    )


SETTINGS = {
    "stem": RomSettings(RomMethod.TIMESLICES_STEM, calendar_year=YEAR),
    "seg": RomSettings(RomMethod.SEGMENTS_TSAM, num_ts_target=140),
    "mango": RomSettings(RomMethod.TYPICAL_DAYS_KMEDOIDS, num_typical_days=6),
    "nexus": RomSettings(RomMethod.SAMPLE_DAYS, sample_every_n_days=2),
}


def reduce(system: EnergySystem, key: str) -> EnergySystem:
    red = rom.rom(system, SETTINGS[key], write_rom=False)
    assert red is not None
    return red


def expanded(full: EnergySystem, red: EnergySystem, kind, s, ids) -> np.ndarray:
    """Reduced profile expanded back to the horizon via the time map"""
    series = series_by_key(red)[kind, s, ids]
    return np.array(
        [
            series.get_value(red.times.get_cluster_ts(s, t)).to_float()
            for t in full.times.ids_horizon_in_order
        ]
    )


@pytest.mark.parametrize("key", list(SETTINGS))
def test_weights_cover_the_horizon_and_stages_match(year_system, key):
    red = reduce(year_system, key)
    ids = red.times.ids_in_order
    for s in red.stages.ids:
        weights = [red.times.get_weight(s, t) for t in ids]
        assert sum(weights) == HOURS
        assert min(weights) >= 1
        # weight = number of horizon hours mapped to the time step
        counts = {t: 0 for t in ids}
        for t_full in year_system.times.ids_horizon_in_order:
            counts[red.times.get_cluster_ts(s, t_full)] += 1
        assert [counts[t] for t in ids] == weights


@pytest.mark.parametrize("key", list(SETTINGS))
def test_input_system_is_not_modified(year_system, key):
    before = {k: values(v, year_system.times.ids_horizon_in_order)
              for k, v in series_by_key(year_system).items()}
    reduce(year_system, key)
    for k, v in series_by_key(year_system).items():
        assert np.array_equal(values(v, year_system.times.ids_horizon_in_order),
                              before[k])


@pytest.mark.parametrize("key", ["stem", "seg"])
def test_mean_methods_keep_annual_sums(year_system, key):
    red = reduce(year_system, key)
    for (kind, s, ids), series in series_by_key(year_system).items():
        full = values(series, year_system.times.ids_horizon_in_order)
        exp = expanded(year_system, red, kind, s, ids)
        assert exp.sum() == pytest.approx(full.sum(), rel=1e-9)


def test_stem_has_288_slices_and_holidays_are_sundays(year_system):
    red = reduce(year_system, "stem")
    assert len(red.times.ids) == 288
    s = next(iter(red.stages.ids))
    hor = year_system.times.ids_horizon_in_order

    def slice_of(date: datetime, hour: int):
        day = (date - datetime(YEAR, 1, 1)).days
        return red.times.get_cluster_ts(s, hor[day * 24 + hour])

    # 1 Aug 2023 is a Tuesday (holiday), 6 Aug 2023 a Sunday, 2 Aug a Wednesday
    assert slice_of(datetime(YEAR, 8, 1), 12) == slice_of(datetime(YEAR, 8, 6), 12)
    assert slice_of(datetime(YEAR, 8, 2), 12) != slice_of(datetime(YEAR, 8, 6), 12)
    # Saturdays have their own slice; seasons differ
    assert slice_of(datetime(YEAR, 8, 5), 12) not in (
        slice_of(datetime(YEAR, 8, 2), 12), slice_of(datetime(YEAR, 8, 6), 12))
    assert slice_of(datetime(YEAR, 1, 4), 12) != slice_of(datetime(YEAR, 7, 5), 12)
    # Easter Monday 2023 = 10 April, a holiday
    assert slice_of(datetime(YEAR, 4, 10), 8) == slice_of(datetime(YEAR, 4, 16), 8)


def test_stem_needs_calendar_year(year_system):
    with pytest.raises(exceptions.EhubXException):
        rom.rom(year_system, RomSettings(RomMethod.TIMESLICES_STEM), write_rom=False)


def test_segments_are_contiguous_and_counted(year_system):
    red = reduce(year_system, "seg")
    assert len(red.times.ids) == 140
    for s in red.stages.ids:
        keys = [red.times.get_cluster_ts(s, t).key_as_int
                for t in year_system.times.ids_horizon_in_order]
        assert keys[0] == 1 and keys[-1] == 140
        assert all(b - a in (0, 1) for a, b in zip(keys, keys[1:]))


def test_typical_days_are_real_days_and_peaks_kept(year_system):
    red = reduce(year_system, "mango")
    num_steps = len(red.times.ids)
    assert num_steps % 24 == 0
    hor = year_system.times.ids_horizon_in_order
    peaks_max = 0
    for (kind, s, ids), series in series_by_key(year_system).items():
        full = values(series, hor)
        exp = expanded(year_system, red, kind, s, ids)
        # every day equals one real day of the same stage
        days_full = full.reshape(365, 24)
        for day in exp.reshape(365, 24):
            assert np.isclose(days_full, day).all(axis=1).any()
        if kind == TimeSeriesKind.DEMAND and full.max() > full.min():
            # the peak hour keeps its exact value
            assert exp[np.argmax(full)] == pytest.approx(full.max())
    for s in red.stages.ids:
        peaks = {int(np.argmax(values(v, hor))) // 24
                 for (k, ss, _), v in series_by_key(year_system).items()
                 if ss == s and k == TimeSeriesKind.DEMAND
                 and values(v, hor).max() > values(v, hor).min()}
        peaks_max = max(peaks_max, len(peaks))
    assert num_steps == (6 + peaks_max) * 24


def test_sample_days_copies_the_day_before(year_system):
    red = reduce(year_system, "nexus")
    assert len(red.times.ids) == 183 * 24
    hor = year_system.times.ids_horizon_in_order
    for (kind, s, ids), series in series_by_key(year_system).items():
        full = values(series, hor).reshape(365, 24)
        exp = expanded(year_system, red, kind, s, ids).reshape(365, 24)
        assert np.allclose(exp[0::2], full[0::2])
        assert np.allclose(exp[1::2], full[0:-1:2])


def test_time_map_is_written(year_system, tmp_path):
    red = rom.rom(year_system, SETTINGS["stem"], write_rom=True,
                  rom_dir_path=str(tmp_path))
    assert red is not None
    lines = (tmp_path / rom.FILENAME_TIMEMAP).read_text().splitlines()
    assert lines[0] == "stage_id,ts_full,ts_cluster"
    assert len(lines) == 1 + 2 * HOURS
