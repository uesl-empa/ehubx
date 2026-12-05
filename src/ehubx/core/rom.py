"""Reduced-order modeling module"""

import copy
import csv
import os
from collections import Counter
from datetime import datetime, timedelta
from enum import Enum
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import tsam.timeseriesaggregation as tsam  # type: ignore

from ehubx.core import exceptions, logging
from ehubx.core.common import TimeSeriesKind
from ehubx.data.energy_system_data import EnergySystem
from ehubx.data.stage_data import StageId
from ehubx.data.time_data import TimeId
from ehubx.writer.common_writer import create_dir
from ehubx.writer.energy_system_writer import write_data_time_series


# ---------- #
# ROM method #
# ---------- #
class RomMethod(Enum):
    """Reduced-order modeling method"""

    NONE = "none"
    """Do not perform ROM"""

    CLUSTER_TSAM = "tsam clustering"
    """Clustering using the tsam package
    (https://tsam.readthedocs.io/en/latest/)"""

    CUT_TIME = "cut time"
    """Cut all time series after num_ts_target"""

    TIMESLICES_STEM = "stem time slices"
    """Fixed calendar time slices as in the Swiss TIMES Energy system Model
    (STEM): 4 seasons x 3 day types (working day, Saturday, Sunday) x 24 h =
    288 time steps. Public holidays count as Sundays. Each time step takes the
    mean of its hours. Needs RomSettings.calendar_year"""

    SEGMENTS_TSAM = "tsam segmentation"
    """Segmentation as in PyPSA-Eur: num_ts_target segments of neighbouring
    hours with similar values (tsam, one period of the full horizon, series
    normalised by their maximum). Each segment takes the mean of its hours"""

    TYPICAL_DAYS_KMEDOIDS = "k-medoids typical days"
    """Typical days as in MANGO: the peak day of every demand profile is kept
    as its own day, all other days are grouped with k-medoids into
    RomSettings.num_typical_days groups (plus extra groups in stages with
    fewer peak days, so that all stages have the same number of days). Each
    group takes the values of its medoid, i.e. of a real day"""

    SAMPLE_DAYS = "sample days"
    """Sampling as in Nexus-e (CentIv): every n-th day is simulated
    (RomSettings.sample_every_n_days, default 2) and the following n - 1 days
    are copies of it"""


# -------- #
# Literals #
# -------- #
LOG_MODULE_STR: str = "rom"
"""String identifying the ROM module for logging purposes"""

DIRNAME_PROFILES: str = "profiles"
"""Name for the profiles subdirectory in the ROM directory"""

FILENAME_TIMEMAP: str = "time_map.csv"
"""Name for the time map file in the ROM directory"""

FILENAME_DEMANDPROFILES: str = "demands.csv"
"""Name for reduced demand profiles in the ROM directory"""


# ------------ #
# ROM settings #
# ------------ #
class RomSettings:
    """Settings for Reduced-Order Modeling"""

    @property
    def num_ts_target(self) -> int:
        """Target number of reduced-order timesteps"""
        return self._num_ts_target

    @num_ts_target.setter
    def num_ts_target(self, num_ts_target: int) -> None:
        if num_ts_target <= 0:
            msg = f"Tried to set nonpositive value num_ts_target={num_ts_target}"
            raise exceptions.EhubXException(msg, module=LOG_MODULE_STR)
        self._num_ts_target = num_ts_target

    def __init__(
        self,
        method: RomMethod = RomMethod.CLUSTER_TSAM,
        num_ts_target: int = 10,
        calendar_year: Optional[int] = None,
        num_typical_days: int = 6,
        sample_every_n_days: int = 2,
    ) -> None:
        self.method = method
        self.num_ts_target = num_ts_target
        self.calendar_year = calendar_year
        """Year of the first horizon time step (TIMESLICES_STEM only). The
        horizon starts on 1 January of this year at 00:00"""
        self.num_typical_days = num_typical_days
        """Number of typical days without peak days (TYPICAL_DAYS_KMEDOIDS)"""
        self.sample_every_n_days = sample_every_n_days
        """Sampling interval in days (SAMPLE_DAYS)"""


def rom(
    energy_system: EnergySystem,
    rom_settings: RomSettings,
    write_rom: bool = True,
    rom_dir_path: Optional[str] = None,
    add_time_to_dir: bool = False,
) -> Optional[EnergySystem]:
    """
    Perform reduced-order modeling on the energy system data. A reduced-
    order model is calculated based on the provided settings. Specifically,
    the 'method' argument will determine what kind of ROM strategy will
    be employed.

    :param energy_system: Energy system to be reduced
    :type energy_system: EnergySystem
    :param rom_settings: Settings for reduced-order modeling
    :type rom_settings: RomSettings
    :param write_rom: Whether to write out the reduced-order energy-system
    :type write_rom: bool
    :param rom_dir_path: ROM directory
    :type rom_dir_path: str, optional
    :param add_time_to_dir: Whether a timestamp will be added to the
        ROM directory name, defaults to False
    :type add_time_to_dir: bool
    :return: Reduced-order energy system
    :rtype: Optional[EnergySystem]
    """

    # No ROM
    sys_rom: Optional[EnergySystem] = None
    if rom_settings.method == RomMethod.NONE:
        msg = (
            "Called reduced-order modeling with the method set to "
            "None in the ROM settings. Skipping ..."
        )
        logging.log_warning(msg, module=LOG_MODULE_STR)
        return sys_rom

    # Some modules are not compatible with rom at the moment:
    if len(energy_system.load_shifting.ids) > 0:
        raise exceptions.EhubXException(
            "Can currently not perform reduced-order modeling under presence "
            "of load shifting",
            module=LOG_MODULE_STR,
        )
    if len(energy_system.ates_techs.ids) > 0:
        raise exceptions.EhubXException(
            "Can currently not perform reduced-order modeling under presence "
            "of ATES technologies",
            module=LOG_MODULE_STR,
        )

    # Cut the time horizon after num_ts_target
    if rom_settings.method == RomMethod.CUT_TIME:
        sys_rom = _cut_time(
            energy_system,
            rom_settings.num_ts_target,
            write_rom,
            rom_dir_path,
            add_time_to_dir,
        )

    # Perform tsam clustering
    if rom_settings.method == RomMethod.CLUSTER_TSAM:
        sys_rom = _cluster_tsam(
            energy_system,
            rom_settings.num_ts_target,
            write_rom,
            rom_dir_path,
            add_time_to_dir,
        )

    # Methods that map every horizon hour to a time step
    if rom_settings.method in (
        RomMethod.TIMESLICES_STEM,
        RomMethod.SEGMENTS_TSAM,
        RomMethod.TYPICAL_DAYS_KMEDOIDS,
        RomMethod.SAMPLE_DAYS,
    ):
        sys_rom = _reduce_by_map(
            energy_system, rom_settings, write_rom, rom_dir_path, add_time_to_dir
        )

    # Return
    return sys_rom


# -------------------- #
# ROM method: Cut time #
# -------------------- #
def _cut_time(
    energy_system: EnergySystem,
    num_ts: int,
    write_rom: bool,
    rom_dir_path: Optional[str],
    add_time_to_dir: bool,
) -> EnergySystem:
    """
    Cut all time series in the full energy system

    :param energy_system: Energy system data object
    :type energy_system: EnergySystem
    :param num_ts: Number of time steps after which to cut
    :type num_ts: int
    :param write_rom: Whether to write ROM output
    :type rom_dir_path: bool
    :param rom_dir_path: Path of rom directory for writing outputs
    :type rom_dir_path: Optional[str]
    :param add_time_to_dir: Whether a timestamp should be added to the ROM
        directory path
    :type add_time_to_dir: bool
    :return: The reduced energy system.
    """

    # Make a carbon copy of the energy system data
    start_time = datetime.now()
    logging.log(
        "Starting reduced-order modeling (cut-time strategy) to "
        f"reduce the time horizon to the first {num_ts} time indices",
        module=LOG_MODULE_STR,
    )
    sys = copy.deepcopy(energy_system)

    # Build the time map
    time_map: List[Tuple[StageId, TimeId, Optional[TimeId]]] = []
    for s in energy_system.stages.ids:
        for t in range(1, num_ts + 1):
            time_map.append((s, TimeId(t), TimeId(t)))
        for t in range(num_ts + 1, sys.times.num_horizon_ts + 1):
            time_map.append((s, TimeId(t), None))

    # Cut profiles
    for _, _, _, series in sys.time_series:
        for t in range(num_ts + 1, sys.times.num_horizon_ts + 1):
            series.remove_value(TimeId(t))

    # Modify the time data.
    sys.times.clear_horizon_ids()
    for t in range(1, num_ts + 1):
        sys.times.add_id(TimeId(t))

    # Write ROM outputs
    if write_rom:
        if rom_dir_path is None:
            raise exceptions.EhubXException(
                "Failed to write ROM because rom_dir_path is unspecified",
                module=LOG_MODULE_STR,
            )
        __write_rom_time_map(time_map, rom_dir_path, add_time_to_dir)
        profile_dir_path = os.path.join(rom_dir_path, DIRNAME_PROFILES)
        write_data_time_series(sys, profile_dir_path)

    # Return the reduced energy system
    elapsed = datetime.now() - start_time
    logging.log(
        (
            f"Finished reduced-order modeling. Elapsed time: "
            f"{int(elapsed.total_seconds())}s"
        ),
        module=LOG_MODULE_STR,
    )
    return sys


# --------------------------- #
# ROM method: tsam clustering #
# --------------------------- #
def _cluster_tsam(
    energy_system: EnergySystem,
    num_ts: int,
    write_rom: bool,
    rom_dir_path: Optional[str],
    add_time_to_dir: bool,
) -> Optional[EnergySystem]:
    """
    Perform time clustering with the tsam package

    :param energy_system: Energy system data object
    :type energy_system: EnergySystem
    :param num_ts: Target number of cluster timesteps
    :type num_ts: int
    :param write_rom: Whether to write ROM output
    :type rom_dir_path: bool
    :param rom_dir_path: Path of rom directory for writing outputs
    :type rom_dir_path: Optional[str]
    :param add_time_to_dir: Whether a timestamp should be added to the ROM
        directory path
    :type add_time_to_dir: bool
    :return: The reduced energy system.
    """
    # Start
    start_time = datetime.now()
    logging.log(
        "Starting reduced-order modeling (clustering-tsam strategy) "
        f"to reduce the time horizon to a targeted {num_ts} time "
        "steps in the reduced system",
        module=LOG_MODULE_STR,
    )

    # Clustering only makes sense with fewer clustered ts than horizon ts
    if num_ts >= energy_system.times.num_horizon_ts:
        logging.log_warning(
            "Stopped clustering because target number of clustered "
            f"time steps ({num_ts}) is larger than number of horizon "
            f"time steps ({energy_system.times.num_horizon_ts}) "
            "in the model",
            module=LOG_MODULE_STR,
        )
        return None

    # Make a carbon copy of the energy system data object and extract its time
    # series, splitting them by stage
    sys = copy.deepcopy(energy_system)
    df = __series_to_df(energy_system)
    # Get data from each stage
    df_by_s: Dict[StageId, pd.DataFrame] = {}
    for s in energy_system.stages.ids:
        try:
            df_by_s[s] = df.xs(s.key, level=1, axis=1, drop_level=False)
        except KeyError as exc:
            raise exceptions.EhubXException(
                f"No time series data was detected for stage {s}. In order "
                "for tsam clustering to work, time series data must be "
                "present for every stage",
                module=LOG_MODULE_STR,
            ) from exc
        is_finite = np.isfinite(df_by_s[s].to_numpy()).all(axis=0)
        if not is_finite.all():
            cols = [str(c) for c in df_by_s[s].columns[~is_finite]]
            raise exceptions.EhubXException(
                f"Time series in stage {s} contain non-finite values and "
                f"cannot be clustered: {cols}",
                module=LOG_MODULE_STR,
            )
    # Determine maximal number of time series in each stage
    num_ser_by_s: Dict[StageId, int] = {
        s: len(df_by_s[s].columns) for s in energy_system.stages.ids
    }
    num_ser_max_s, _ = max(num_ser_by_s.items(), key=lambda item: item[1])
    num_ser_max = num_ser_by_s[num_ser_max_s]

    # Need at least twice as many cluster time steps as number of time series in each
    # stage
    if num_ts < 2 * num_ser_max:
        logging.log(
            f"Target number of clustered time steps ({num_ts}) is too small. Stage "
            f"{num_ser_max_s} has the most time series ({num_ser_max}), and therefore "
            f"we need at least twice as many clustered time steps. Changed target "
            f"number of clustered time steps to {2 * num_ser_max}",
            module=LOG_MODULE_STR,
        )
        num_ts = 2 * num_ser_max

    # Determine the extreme periods of each stage. All stages get the same
    # number of clustered time steps: the target number of regular clusters
    # plus the largest number of extreme periods among all stages. Stages with
    # fewer extreme periods get more regular clusters instead.
    ext_by_s: Dict[StageId, List[int]] = {
        s: __find_extreme_periods(df_s) for s, df_s in df_by_s.items()
    }
    num_ts_reg = num_ts
    num_ts = num_ts_reg + max(len(ext) for ext in ext_by_s.values())

    # The target may have been raised above, and extreme periods are added on
    # top. Clustering only makes sense if there are still fewer clustered time
    # steps than horizon time steps. (Cluster ids beyond the horizon would
    # also be added to the horizon ids by Times.add_id.)
    if num_ts >= energy_system.times.num_horizon_ts:
        logging.log_warning(
            "Stopped clustering because the number of clustered time steps "
            f"({num_ts_reg} regular + {num_ts - num_ts_reg} extreme = {num_ts}) "
            "would not be smaller than the number of horizon time steps "
            f"({energy_system.times.num_horizon_ts}) in the model",
            module=LOG_MODULE_STR,
        )
        return None

    # Perform clustering in each stage
    df_cl_per_stage: Dict[StageId, pd.DataFrame] = {}
    time_dict_per_stage: Dict[StageId, Dict[TimeId, TimeId]] = {}
    for s, df_s in df_by_s.items():
        logging.log_file(
            f"Started to calculate clustering for stage {s} "
            f"which has {len(df_s.columns)} time series ...",
            module=LOG_MODULE_STR,
        )
        order, df_cl_per_stage[s] = __cluster_stage(df_s, ext_by_s[s], num_ts)
        time_dict_per_stage[s] = {
            TimeId(t_full): TimeId(int(t_cl) + 1)
            for t_full, t_cl in enumerate(order, start=1)
        }
        logging.log(
            f"Finished clustering for stage {s} with {num_ts} clustered time "
            f"steps, {len(ext_by_s[s])} of which hold extreme values",
            module=LOG_MODULE_STR,
        )

    # Build the time map
    time_map: List[Tuple[StageId, TimeId, Optional[TimeId]]] = []
    time_map = [
        (s, t_full, time_dict_per_stage[s][t_full])
        for s in energy_system.stages.ids
        for t_full in energy_system.times.ids_horizon
    ]

    # Modify the time data. Every stage gets an explicit weight for every
    # clustered time step. A clustered time step without members in a stage
    # would fall back to the default weight 1 without representing any
    # horizon time step of that stage, so it is rejected.
    sys.times.clear_ids()
    for t_key in range(1, num_ts + 1):
        sys.times.add_id(TimeId(t_key))
    for s, time_dict in time_dict_per_stage.items():
        weights = Counter(time_dict.values())
        empty = [t.key_as_int for t in sys.times.ids_in_order if weights[t] == 0]
        if empty:
            raise exceptions.EhubXException(
                f"Clustered time steps {empty} of stage {s} do not represent any "
                "horizon time step",
                module=LOG_MODULE_STR,
            )
        for t_cl in sys.times.ids:
            sys.times.set_weight(s, t_cl, weights[t_cl])
        for t_full, t_cl in time_dict.items():
            sys.times.set_cluster_ts(s, t_cl, t_full)

    # Redistribute profiles
    for _, _, _, series in sys.time_series:
        series.clear()
    for _, _, _, series in sys.time_series:
        series.clear()
    df_cl = pd.concat(df_cl_per_stage.values(), axis=1).reset_index(drop=True)
    df_cl.index += 1
    __df_to_series(df_cl, sys)

    # Write ROM output
    if write_rom:
        if rom_dir_path is None:
            raise exceptions.EhubXException(
                "Failed to write ROM because rom_dir_path is unspecified",
                module=LOG_MODULE_STR,
            )
        __write_rom_time_map(time_map, rom_dir_path, add_time_to_dir)
        profile_dir_path = os.path.join(rom_dir_path, DIRNAME_PROFILES)
        write_data_time_series(sys, profile_dir_path)

    # Return the reduced energy system
    elapsed = datetime.now() - start_time
    logging.log(
        (
            f"Finished reduced-order modeling. Elapsed time: "
            f"{int(elapsed.total_seconds())}s"
        ),
        module=LOG_MODULE_STR,
    )
    return sys


def __find_extreme_periods(df_s: pd.DataFrame) -> List[int]:
    """
    Find the extreme periods of the time series of a stage, i.e. the horizon
    time steps at which a time series attains its maximum or its minimum.
    Constant time series do not have extreme periods.

    :param df_s: Time series of a stage, one column per series and one row
        per horizon time step
    :type df_s: pd.DataFrame
    :return: Positions (0-based rows of df_s) of the extreme periods, without
        duplicates
    :rtype: List[int]
    """
    values = df_s.to_numpy()
    ext: List[int] = []
    for col in values.T:
        if col.max() == col.min():
            continue
        for pos in (int(np.argmax(col)), int(np.argmin(col))):
            if pos not in ext:
                ext.append(pos)
    return ext


def __cluster_stage(
    df_s: pd.DataFrame, ext: List[int], num_ts_cl: int
) -> Tuple[np.ndarray, pd.DataFrame]:
    """
    Cluster the time series of a stage into exactly num_ts_cl clustered time
    steps. Every extreme period forms a cluster of its own, all other horizon
    time steps are clustered with tsam (hierarchical clustering). Each
    clustered time step takes the mean of its members as value. Clusters are
    numbered in order of their first appearance in the time horizon.

    :param df_s: Time series of a stage, one column per series and one row
        per horizon time step
    :type df_s: pd.DataFrame
    :param ext: Positions of the extreme periods (see __find_extreme_periods)
    :type ext: List[int]
    :param num_ts_cl: Number of clustered time steps. Must be larger than the
        number of extreme periods and smaller than the number of horizon time
        steps
    :type num_ts_cl: int
    :return: The cluster (0-based) of every horizon time step, and the
        clustered time series with rows indexed by clustered time step 1, 2, ...
    :rtype: Tuple[np.ndarray, pd.DataFrame]
    """
    num_ts_hor = len(df_s)
    num_ts_reg = num_ts_cl - len(ext)
    is_ext = np.zeros(num_ts_hor, dtype=bool)
    is_ext[ext] = True
    pos_reg = np.flatnonzero(~is_ext)

    # Cluster the regular time steps. Every tsam period is a single time step,
    # so the order of the time steps is irrelevant and they can be re-indexed
    # contiguously after removing the extreme periods. tsam's own handling of
    # extreme periods is not used, as it does not guarantee the number of
    # clusters
    df_reg = df_s.iloc[pos_reg].copy()
    df_reg.index = pd.to_datetime(np.arange(1, len(pos_reg) + 1), unit="h")
    agg = tsam.TimeSeriesAggregation(
        df_reg,
        noTypicalPeriods=num_ts_reg,
        hoursPerPeriod=1,
        clusterMethod="hierarchical",
        extremePeriodMethod="None",
        rescaleClusterPeriods=False,
        representationMethod="meanRepresentation",
    )
    agg.createTypicalPeriods()

    # Cluster of every horizon time step (extreme periods are appended after
    # the regular clusters), then renumber by first appearance
    order = np.empty(num_ts_hor, dtype=int)
    order[pos_reg] = np.asarray(agg.clusterOrder, dtype=int)
    order[ext] = num_ts_reg + np.arange(len(ext))
    labels, first_pos = np.unique(order, return_index=True)
    if len(labels) != num_ts_cl:
        raise exceptions.EhubXException(
            f"tsam clustering returned {len(labels) - len(ext)} instead of the "
            f"requested {num_ts_reg} regular clusters",
            module=LOG_MODULE_STR,
        )
    relabel = np.empty(num_ts_cl, dtype=int)
    relabel[labels[np.argsort(first_pos)]] = np.arange(num_ts_cl)
    order = relabel[order]

    # Clustered time series: mean over the members of each cluster, computed
    # from the original values (so weighted sums are preserved exactly and
    # extreme periods keep their exact values)
    df_cl = df_s.groupby(order).mean()
    df_cl.index = df_cl.index + 1
    return order, df_cl


# ------------------------------------------------------------------------ #
# ROM methods that map every horizon hour to a time step (STEM time slices, #
# PyPSA-Eur segmentation, MANGO typical days, Nexus-e day sampling)         #
# ------------------------------------------------------------------------ #
HOURS_PER_DAY: int = 24


def _reduce_by_map(
    energy_system: EnergySystem,
    rom_settings: RomSettings,
    write_rom: bool,
    rom_dir_path: Optional[str],
    add_time_to_dir: bool,
) -> Optional[EnergySystem]:
    """
    Reduce the time horizon with a method that assigns every horizon time step
    of a stage to one reduced time step. Each reduced time step gets the
    number of its horizon time steps as weight. All stages get the same
    number of reduced time steps.

    :param energy_system: Energy system data object
    :type energy_system: EnergySystem
    :param rom_settings: Settings for reduced-order modeling
    :type rom_settings: RomSettings
    :param write_rom: Whether to write ROM output
    :type write_rom: bool
    :param rom_dir_path: Path of rom directory for writing outputs
    :type rom_dir_path: Optional[str]
    :param add_time_to_dir: Whether a timestamp should be added to the ROM
        directory path
    :type add_time_to_dir: bool
    :return: The reduced energy system, or None if the method would not reduce
        the number of time steps
    """
    start_time = datetime.now()
    method = rom_settings.method
    logging.log(
        f"Starting reduced-order modeling ({method.value} strategy)",
        module=LOG_MODULE_STR,
    )
    num_ts_hor = energy_system.times.num_horizon_ts
    df_by_s = __stage_frames(energy_system)

    # Assignment (0-based reduced time step of every horizon time step) and
    # values (one row per reduced time step) for every stage
    assign_by_s: Dict[StageId, np.ndarray] = {}
    vals_by_s: Dict[StageId, pd.DataFrame] = {}
    if method == RomMethod.TIMESLICES_STEM:
        if rom_settings.calendar_year is None:
            raise exceptions.EhubXException(
                "STEM time slices need RomSettings.calendar_year (the year of "
                "the first horizon time step)",
                module=LOG_MODULE_STR,
            )
        assign = __stem_assignment(num_ts_hor, rom_settings.calendar_year)
        for s, df_s in df_by_s.items():
            assign_by_s[s], vals_by_s[s] = __member_means(df_s, assign)
    elif method == RomMethod.SEGMENTS_TSAM:
        for s, df_s in df_by_s.items():
            assign = __segment_assignment(df_s, rom_settings.num_ts_target)
            assign_by_s[s], vals_by_s[s] = __member_means(df_s, assign)
    elif method == RomMethod.TYPICAL_DAYS_KMEDOIDS:
        __check_full_days(num_ts_hor)
        peaks_by_s = {
            s: __demand_peak_days(df_s) for s, df_s in df_by_s.items()
        }
        num_peaks_max = max(len(p) for p in peaks_by_s.values())
        for s, df_s in df_by_s.items():
            k_s = rom_settings.num_typical_days + num_peaks_max - len(peaks_by_s[s])
            rep_day = __kmedoids_days(df_s, peaks_by_s[s], k_s)
            assign_by_s[s], vals_by_s[s] = __representative_days(df_s, rep_day)
    elif method == RomMethod.SAMPLE_DAYS:
        __check_full_days(num_ts_hor)
        n = rom_settings.sample_every_n_days
        if n < 1:
            raise exceptions.EhubXException(
                f"sample_every_n_days must be at least 1, got {n}",
                module=LOG_MODULE_STR,
            )
        days = np.arange(num_ts_hor // HOURS_PER_DAY)
        rep_day = days - days % n
        for s, df_s in df_by_s.items():
            assign_by_s[s], vals_by_s[s] = __representative_days(df_s, rep_day)
    else:
        raise exceptions.EhubXException(
            f"Method {method} cannot be used with _reduce_by_map",
            module=LOG_MODULE_STR,
        )

    # Every stage must have the same number of reduced time steps
    num_by_s = {s: len(v) for s, v in vals_by_s.items()}
    num_ts = max(num_by_s.values())
    if len(set(num_by_s.values())) != 1:
        raise exceptions.EhubXException(
            f"Stages got different numbers of reduced time steps: {num_by_s}",
            module=LOG_MODULE_STR,
        )
    if num_ts >= num_ts_hor:
        logging.log_warning(
            f"Stopped reduced-order modeling because the number of reduced time "
            f"steps ({num_ts}) would not be smaller than the number of horizon "
            f"time steps ({num_ts_hor})",
            module=LOG_MODULE_STR,
        )
        return None

    sys = __apply_assignment(energy_system, assign_by_s, vals_by_s, num_ts)
    for s in df_by_s:
        logging.log(
            f"Finished {method.value} for stage {s} with {num_ts} time steps",
            module=LOG_MODULE_STR,
        )

    # Write ROM output
    if write_rom:
        if rom_dir_path is None:
            raise exceptions.EhubXException(
                "Failed to write ROM because rom_dir_path is unspecified",
                module=LOG_MODULE_STR,
            )
        time_map: List[Tuple[StageId, TimeId, Optional[TimeId]]] = [
            (s, t_full, sys.times.get_cluster_ts(s, t_full))
            for s in energy_system.stages.ids
            for t_full in energy_system.times.ids_horizon
        ]
        __write_rom_time_map(time_map, rom_dir_path, add_time_to_dir)
        write_data_time_series(sys, os.path.join(rom_dir_path, DIRNAME_PROFILES))

    elapsed = datetime.now() - start_time
    logging.log(
        f"Finished reduced-order modeling. Elapsed time: "
        f"{int(elapsed.total_seconds())}s",
        module=LOG_MODULE_STR,
    )
    return sys


def __stage_frames(energy_system: EnergySystem) -> Dict[StageId, pd.DataFrame]:
    """
    Time series of every stage, one column per series and one row per horizon
    time step (rows in horizon order)
    """
    df = __series_to_df(energy_system)
    df_by_s: Dict[StageId, pd.DataFrame] = {}
    for s in energy_system.stages.ids:
        try:
            df_by_s[s] = df.xs(s.key, level=1, axis=1, drop_level=False)
        except KeyError as exc:
            raise exceptions.EhubXException(
                f"No time series data was detected for stage {s}. Reduced-order "
                "modeling needs time series data in every stage",
                module=LOG_MODULE_STR,
            ) from exc
        if not np.isfinite(df_by_s[s].to_numpy()).all():
            raise exceptions.EhubXException(
                f"Time series in stage {s} contain non-finite values",
                module=LOG_MODULE_STR,
            )
    return df_by_s


def __check_full_days(num_ts_hor: int) -> None:
    if num_ts_hor % HOURS_PER_DAY != 0:
        raise exceptions.EhubXException(
            f"Day-based reduction needs a horizon of full days, but the horizon "
            f"has {num_ts_hor} time steps",
            module=LOG_MODULE_STR,
        )


def __member_means(
    df_s: pd.DataFrame, assign: np.ndarray
) -> Tuple[np.ndarray, pd.DataFrame]:
    """
    Renumber the reduced time steps by first appearance and give each the mean
    of its horizon time steps (weighted sums are preserved exactly)
    """
    labels, first_pos = np.unique(assign, return_index=True)
    relabel = {lab: k for k, lab in enumerate(labels[np.argsort(first_pos)])}
    order = np.array([relabel[a] for a in assign])
    vals = df_s.reset_index(drop=True).groupby(order).mean()
    return order, vals


def __representative_days(
    df_s: pd.DataFrame, rep_day: np.ndarray
) -> Tuple[np.ndarray, pd.DataFrame]:
    """
    Every day d takes the values of day rep_day[d] (a real day). The reduced
    time steps are (representative day, hour), numbered by first appearance
    """
    days_used = list(dict.fromkeys(int(r) for r in rep_day))
    pos = {d: k for k, d in enumerate(days_used)}
    order = np.array(
        [pos[int(rep_day[d])] * HOURS_PER_DAY + h for d in range(len(rep_day))
         for h in range(HOURS_PER_DAY)]
    )
    arr = df_s.to_numpy()
    rows = [
        arr[d * HOURS_PER_DAY + h] for d in days_used for h in range(HOURS_PER_DAY)
    ]
    vals = pd.DataFrame(rows, columns=df_s.columns)
    return order, vals


def __easter(year: int) -> datetime:
    """Easter Sunday (Gregorian calendar, anonymous algorithm)"""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month = (h + l_ - 7 * m + 114) // 31
    day = (h + l_ - 7 * m + 114) % 31 + 1
    return datetime(year, month, day)


def swiss_holidays(year: int) -> List[datetime]:
    """
    Public holidays that count as Sundays in the STEM time slices: New Year,
    Berchtoldstag, Good Friday, Easter Monday, Ascension, Whit Monday, Swiss
    National Day, Christmas and St Stephen's Day
    """
    easter = __easter(year)
    return [
        datetime(year, 1, 1),
        datetime(year, 1, 2),
        easter - timedelta(days=2),
        easter + timedelta(days=1),
        easter + timedelta(days=39),
        easter + timedelta(days=50),
        datetime(year, 8, 1),
        datetime(year, 12, 25),
        datetime(year, 12, 26),
    ]


def __stem_assignment(num_ts_hor: int, year: int) -> np.ndarray:
    """
    Time slice (0-based) of every horizon hour: (season, day type, hour) with
    seasons winter (Dec-Feb), spring (Mar-May), summer (Jun-Aug), autumn
    (Sep-Nov) and day types working day, Saturday, Sunday or holiday
    """
    __check_full_days(num_ts_hor)
    holidays = {d.date() for d in swiss_holidays(year)}
    start = datetime(year, 1, 1)
    assign = np.empty(num_ts_hor, dtype=int)
    for day in range(num_ts_hor // HOURS_PER_DAY):
        date = start + timedelta(days=day)
        season = (date.month % 12) // 3  # 0 winter, 1 spring, 2 summer, 3 autumn
        if date.weekday() == 6 or date.date() in holidays:
            day_type = 2
        elif date.weekday() == 5:
            day_type = 1
        else:
            day_type = 0
        base = (season * 3 + day_type) * HOURS_PER_DAY
        assign[day * HOURS_PER_DAY : (day + 1) * HOURS_PER_DAY] = base + np.arange(
            HOURS_PER_DAY
        )
    return assign


def __segment_assignment(df_s: pd.DataFrame, num_seg: int) -> np.ndarray:
    """
    Segment (0-based) of every horizon time step, with tsam as in PyPSA-Eur:
    one period over the full horizon, series divided by their largest
    absolute value
    """
    num_ts_hor = len(df_s)
    if num_seg >= num_ts_hor:
        return np.arange(num_ts_hor)
    scale = df_s.abs().max().replace(0, 1)
    df_n = df_s.div(scale)
    df_n.columns = [str(i) for i in range(len(df_n.columns))]
    df_n.index = pd.date_range("2001-01-01", periods=num_ts_hor, freq="h")
    agg = tsam.TimeSeriesAggregation(
        df_n,
        hoursPerPeriod=num_ts_hor,
        noTypicalPeriods=1,
        noSegments=num_seg,
        segmentation=True,
    )
    typ = agg.createTypicalPeriods()
    durations = np.asarray(typ.index.get_level_values("Segment Duration"), dtype=int)
    if durations.sum() != num_ts_hor or len(durations) != num_seg:
        raise exceptions.EhubXException(
            f"tsam segmentation returned {len(durations)} segments covering "
            f"{durations.sum()} time steps instead of {num_seg} segments covering "
            f"{num_ts_hor}",
            module=LOG_MODULE_STR,
        )
    return np.repeat(np.arange(num_seg), durations)


def __demand_peak_days(df_s: pd.DataFrame) -> List[int]:
    """Day (0-based) of the maximum of every non-constant demand profile"""
    peaks: List[int] = []
    for col in df_s.columns:
        if col[0] != TimeSeriesKind.DEMAND.value:
            continue
        v = df_s[col].to_numpy()
        if v.max() == v.min():
            continue
        day = int(np.argmax(v)) // HOURS_PER_DAY
        if day not in peaks:
            peaks.append(day)
    return peaks


def __kmedoids_days(df_s: pd.DataFrame, peaks: List[int], k: int) -> np.ndarray:
    """
    Representative day of every day: peak days represent themselves, all
    other days are grouped into k groups with k-medoids (alternating method,
    deterministic start) on the min-max normalised daily profiles of all
    series. Returns rep_day with rep_day[d] = medoid day of day d
    """
    arr = df_s.to_numpy(dtype=float)
    span = arr.max(axis=0) - arr.min(axis=0)
    span[span == 0] = 1
    norm = (arr - arr.min(axis=0)) / span
    num_days = len(arr) // HOURS_PER_DAY
    feat = norm.reshape(num_days, HOURS_PER_DAY * arr.shape[1])
    pool = np.array([d for d in range(num_days) if d not in peaks])
    if k >= len(pool):
        rep = np.arange(num_days)
        return rep
    x = feat[pool]
    sq = (x * x).sum(axis=1)
    dist = np.maximum(sq[:, None] + sq[None, :] - 2 * x @ x.T, 0)

    # Deterministic start: the most central day, then repeatedly the day
    # farthest from the chosen ones
    med = [int(np.argmin(dist.sum(axis=1)))]
    while len(med) < k:
        med.append(int(np.argmax(dist[:, med].min(axis=1))))
    for _ in range(100):
        lab = np.argmin(dist[:, med], axis=1)
        new = []
        for j in range(k):
            mem = np.flatnonzero(lab == j)
            if len(mem) == 0:
                new.append(med[j])
                continue
            new.append(int(mem[np.argmin(dist[np.ix_(mem, mem)].sum(axis=1))]))
        if new == med:
            break
        med = new
    lab = np.argmin(dist[:, med], axis=1)
    rep = np.arange(num_days)
    rep[pool] = pool[np.asarray(med)[lab]]
    return rep


def __apply_assignment(
    energy_system: EnergySystem,
    assign_by_s: Dict[StageId, np.ndarray],
    vals_by_s: Dict[StageId, pd.DataFrame],
    num_ts: int,
) -> EnergySystem:
    """
    Build the reduced energy system: time steps 1..num_ts, weights = number of
    horizon time steps per reduced time step (per stage), cluster map and
    reduced profiles
    """
    sys = copy.deepcopy(energy_system)
    ids_hor = energy_system.times.ids_horizon_in_order
    sys.times.clear_ids()
    for t_key in range(1, num_ts + 1):
        sys.times.add_id(TimeId(t_key))
    for s, assign in assign_by_s.items():
        weights = Counter(int(a) for a in assign)
        empty = [k + 1 for k in range(num_ts) if weights[k] == 0]
        if empty:
            raise exceptions.EhubXException(
                f"Reduced time steps {empty} of stage {s} do not represent any "
                "horizon time step",
                module=LOG_MODULE_STR,
            )
        for k in range(num_ts):
            sys.times.set_weight(s, TimeId(k + 1), weights[k])
        for t_full, a in zip(ids_hor, assign):
            sys.times.set_cluster_ts(s, TimeId(int(a) + 1), t_full)
    for _, _, _, series in sys.time_series:
        series.clear()
    df_red = pd.concat(
        [v.reset_index(drop=True) for v in vals_by_s.values()], axis=1
    )
    df_red.index += 1
    __df_to_series(df_red, sys)
    return sys


# --------- #
# Write ROM #
# --------- #
def __write_rom_time_map(
    time_map: List[Tuple[StageId, TimeId, Optional[TimeId]]],
    rom_dir_path: str,
    add_time_to_dir: bool,
) -> None:
    # Directories and files
    rom_dir_path_new = create_dir(
        rom_dir_path, add_time_to_dir=add_time_to_dir, dir_desc="ROM"
    )
    if rom_dir_path_new is None:
        raise exceptions.EhubXException(
            "Could not write ROM data because the directory could not be created",
            module=LOG_MODULE_STR,
        )
    rom_dir_path = rom_dir_path_new
    time_map_path = os.path.join(rom_dir_path, FILENAME_TIMEMAP)

    # Write time map
    if time_map:
        with open(time_map_path, "w", newline="", encoding="utf8") as file:
            csv_writer = csv.writer(file)
            csv_writer.writerow(["stage_id", "ts_full", "ts_cluster"])
            for s, t_full, t_cluster in time_map:
                t_cluster_key: Optional[int] = None
                if t_cluster:
                    t_cluster_key = t_cluster.key_as_int
                csv_writer.writerow([s.key, t_full.key_as_int, t_cluster_key])

    # Log
    logging.log(f"Written ROM time data to {rom_dir_path}", module=LOG_MODULE_STR)


def __series_to_df(sys: EnergySystem) -> pd.DataFrame:
    """
    Creates a pandas dataframe from all time series in the energy system.
    Each time series takes a column in the dataframe, so there are a number of
    rows equal to the number of horizon time ids. Each column is indexed by a
    multiindex whose first component is the string of the corresponding kind of
    time series. The second index is the stage of the series. Then come all
    other string identifiers which belong to this time series (as returned from
    energy_system.time_series). Finally, the last non-used components of the
    multtindex are filled up with empty strings.

    :param sys: Energy system data object
    :type sys: EnergySystem
    :return: The retuned dataframe, formated as explained above
    :rtype: pd.DataFrame
    """
    # Get the time series and horizon ids
    all_series = sys.time_series
    horizon_ids = sys.times.ids_horizon_in_order

    # Obtain the number of components in the column multiindex
    dim_col_id = max(len(ids) for _, _, ids, _ in all_series) + 2

    # Format the index for each series and obtain the time series as a list
    # Do this for every stage
    df_data: Dict[Tuple[str, ...], List[float]] = {}
    for kind, stage_id, ids, series in all_series:
        col_id = (kind.value, stage_id.key) + ids + ("",) * (dim_col_id - len(ids) - 2)
        df_data[col_id] = [series.get_value(t).to_float() for t in horizon_ids]

    # Build the dataframe and make the index start at 1 instead of 0
    df = pd.DataFrame(df_data)
    df.index += 1
    df.index = pd.to_datetime(df.index, unit="h")
    df = df.sort_index()

    # Return
    return df


def __df_to_series(df: pd.DataFrame, sys: EnergySystem) -> None:
    for col in df.columns:
        kind = TimeSeriesKind(col[0])
        s = StageId(col[1])
        ids = tuple(col[2:])
        for t in sys.times.ids:
            sys.set_time_series_val(kind, s, ids, t, df[col][t.key_as_int])
