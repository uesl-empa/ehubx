"""Demand submodel"""

from datetime import datetime
from typing import Dict, Tuple

from pyomo.core import Binary, Constraint, Model, NonNegativeReals, Param, Set, Var

from ehubx.core import logging
from ehubx.data.demand_data import Demands
from ehubx.data.ec_data import EcId, Ecs
from ehubx.data.energy_system_data import EnergySystem
from ehubx.data.hub_data import HubId
from ehubx.data.stage_data import StageId
from ehubx.data.time_data import TimeId, Times
from ehubx.data.unit import (
    FreightUnit,
    LengthUnit,
    MassUnit,
    PassengerUnit,
    PowerUnit,
    TimeUnit,
)
from ehubx.model.ec_model import SET_EC, get_ec_model_unit
from ehubx.model.hub_model import SET_HUB
from ehubx.model.stage_model import SET_STAGE
from ehubx.model.times_model import SET_TIME


# -------- #
# Literals #
# -------- #
LOG_MODULE_STR: str = "mod/demand"
"""String identifying the demand model for logging purposes"""

SET_DEMANDTUPLE: str = "S_DemandTuple"
"""Name of set for demand tuples"""

SET_DEMANDPROFILETUPLE: str = "S_DemandProfileTuple"
"""Name of set for demand-profile tuples"""

SET_DEMANDSUMTUPLE: str = "S_DemandSumTuple"
"""Name of set for demand-sum tuples"""

VAR_DEMANDSUPPLY: str = "V_DemandSupply"
"""Name of variable for demand supply"""

VAR_DEMANDUNMET: str = "V_DemandUnmet"
"""Name of variable for unmet demand"""

VAR_DEMANDUNMETCOST: str = "V_DemandUnmetCost"
"""Name of variable for the unmet demand cost"""

VAR_DEMANDUNMETCOSTPERSTAGE: str = "V_DemandUnmetCostPerStage"
"""Name of variable for the unmet demand penalty cost in one stage s, i.e.;
V_DemandUnmetCost summed over all hubs h and ecs e of the stage. Building block
of V_DemandUnmetCostTotal"""

VAR_DEMANDUNMETCOSTTOTAL: str = "V_DemandUnmetCostTotal"
"""Name of variable for the total unmet demand penalty cost, i.e.;
V_DemandUnmetCostPerStage summed over all stages s (unweighted)"""

PAR_DEMANDUNMETALLOWED = "P_DemandUnmetAllowed"
"""Name of parameter for allowed unmet demand"""

PAR_DEMANDSUMBIGM = "P_DemandSumBigM"
"""Name of parameter for Big-M demand sum"""

PAR_DEMANDUNMETPENALTY: str = "P_DemandUnmetPenalty"
"""Name of parameter for the unmet demand penalty"""

CON_DEMANDUNMETCOST: str = "C_DemandUnmetCost"
"""Name of constraint defining the unmet demand cost"""

CON_DEMANDUNMETCOSTPERSTAGE: str = "C_DemandUnmetCostPerStage"
"""Name of constraint defining the unmet demand cost per stage"""

CON_DEMANDUNMETCOSTTOTAL: str = "C_DemandUnmetCostTotal"
"""Name of constraint defining the total unmet demand cost"""

CON_DEMANDUNMETGATED = "C_DemandUnmetGated"
"""Gate unmet demand for all demand tuples (profiles use demand(t), sums use Big-M)."""

CON_DEMANDSUPPLYSUM: str = "C_DemandSupplySum"
"""Name of constraint fixing the demand supply for demand-sums"""


def build(model: Model, system: EnergySystem) -> None:
    """
    Builds the demand submodel. For a mathematical description in thorough detail,
    please refer to the section 'Demand Model' in the documentation.
    :param model: Pyomo model
    :type model: Model
    :param system: Energy system data
    :type system: EnergySystem
    """
    # Extract data from modules
    ecs = system.ecs
    demands = system.demands
    times = system.times
    mass_unit = system.mass_unit
    power_unit = system.power_unit
    length_unit = system.length_unit
    passenger_unit = system.passenger_unit
    freight_unit = system.freight_unit
    # Start measuring build time
    start = datetime.now()
    # [SET] Tuples (s, h, e) with demand values
    setattr(
        model,
        SET_DEMANDTUPLE,
        Set(
            within=(
                getattr(model, SET_STAGE)
                * getattr(model, SET_HUB)
                * getattr(model, SET_EC)
            ),
            initialize=[(s.key, h.key, e.key) for (s, h, e) in demands.tuples],
        ),
    )
    # [SET] Tuples (s, h, e) with demand-profile values
    setattr(
        model,
        SET_DEMANDPROFILETUPLE,
        Set(
            within=getattr(model, SET_DEMANDTUPLE),
            initialize=[(s.key, h.key, e.key) for (s, h, e) in demands.profile_tuples],
        ),
    )
    # [SET] Tuples (s, h, e) with demand-sum values
    setattr(
        model,
        SET_DEMANDSUMTUPLE,
        Set(
            within=getattr(model, SET_DEMANDTUPLE),
            initialize=[(s.key, h.key, e.key) for (s, h, e) in demands.sum_tuples],
        ),
    )

    # [VAR] Supply to demand-side
    setattr(
        model,
        VAR_DEMANDSUPPLY,
        Var(
            getattr(model, SET_DEMANDTUPLE),
            getattr(model, SET_TIME),
            within=NonNegativeReals,
        ),
    )

    # [VAR] Balance the unmet demand
    setattr(
        model,
        VAR_DEMANDUNMET,
        Var(
            getattr(model, SET_DEMANDTUPLE),
            getattr(model, SET_TIME),
            within=NonNegativeReals,
        ),
    )

    #  [PAR] Flag: 0 = unmet demand forbidden, 1 = allowed
    setattr(
        model,
        PAR_DEMANDUNMETALLOWED,
        Param(
            getattr(model, SET_STAGE),
            within=Binary,
            initialize=0,
            mutable=True,
        ),
    )

    # [CON] Constraint demand supply for tuples with demand-sum
    _con_demand_supply_sum(
        model,
        ecs,
        demands,
        times,
        mass_unit,
        power_unit,
        length_unit,
        passenger_unit,
        freight_unit,
    )

    # [PAR] Generic value for bigM based on demand data
    demand_sum_per_tuple: Dict[Tuple[StageId, HubId, EcId], float] = {}
    for s, h, e in demands.profile_tuples:
        unit = (
            get_ec_model_unit(
                ecs.get_unit(e),
                mass_unit,
                power_unit,
                length_unit,
                passenger_unit,
                freight_unit,
            )
            / TimeUnit.H
        )
        demand_profile = demands.get_demand_profile(s, h, e)
        demand_sum_per_tuple[s, h, e] = sum(
            times.get_weight(s, t) * demand_profile.get_value(t).to_float(unit=unit)
            for t in times.ids
        )
    for s, h, e in demands.sum_tuples:
        unit = get_ec_model_unit(
            ecs.get_unit(e),
            mass_unit,
            power_unit,
            length_unit,
            passenger_unit,
            freight_unit,
        )
        demand_sum = demands.get_demand_sum(s, h, e)
        demand_sum_per_tuple[(s, h, e)] = demand_sum.to_float(unit=unit)

    setattr(
        model,
        PAR_DEMANDSUMBIGM,
        Param(
            getattr(model, SET_DEMANDTUPLE),
            within=NonNegativeReals,
            initialize=lambda m, s, h, e: demand_sum_per_tuple.get(
                (StageId(s), HubId(h), EcId(e)), 0.0
            ),
            mutable=False,
        ),
    )

    # [PAR] Unmet demand penalty
    demand_unmet_penalty_per_tuple: Dict[Tuple[StageId, HubId, EcId], float] = {}
    for s, h, e in demands.tuples:
        penalty_val = demands.get_demand_unmet_penalty(s, h, e)
        if penalty_val is None:
            demand_unmet_penalty_per_tuple[(s, h, e)] = 0.0
        else:
            unit = get_ec_model_unit(
                ecs.get_unit(e),
                mass_unit,
                power_unit,
                length_unit,
                passenger_unit,
                freight_unit,
            )
            penalty_unit = system.currency_unit / unit
            demand_unmet_penalty_per_tuple[(s, h, e)] = penalty_val.to_float(
                unit=penalty_unit
            )
    setattr(
        model,
        PAR_DEMANDUNMETPENALTY,
        Param(
            getattr(model, SET_DEMANDTUPLE),
            within=NonNegativeReals,
            initialize=lambda m, s, h, e: demand_unmet_penalty_per_tuple.get(
                (StageId(s), HubId(h), EcId(e)), 0.0
            ),
            mutable=False,
        ),
    )
    # [VAR] Per-tuple unmet-demand cost
    setattr(
        model,
        VAR_DEMANDUNMETCOST,
        Var(getattr(model, SET_DEMANDTUPLE), within=NonNegativeReals),
    )
    # [VAR] Unmet demand cost per stage
    setattr(
        model,
        VAR_DEMANDUNMETCOSTPERSTAGE,
        Var(getattr(model, SET_STAGE), within=NonNegativeReals),
    )
    # [VAR] Total unmet demand cost
    setattr(
        model,
        VAR_DEMANDUNMETCOSTTOTAL,
        Var(within=NonNegativeReals),
    )
    # [CON] Unmet demand cost
    _con_demand_unmet_cost(model, times)

    # [CON] Unmet demand cost per stage
    _con_demand_unmet_cost_per_stage(model)

    # [CON] Unmet demand total cost
    _con_demand_unmet_cost_total(model)

    # [CON] gate unmet demand for all demand tuples (profile + sum)
    _con_unmet_demand_gate_all(
        model,
        ecs,
        demands,
        times,
        mass_unit,
        power_unit,
        length_unit,
        passenger_unit,
        freight_unit,
    )

    # Store the user-defined per-stage setting for unmet demand status (flag)
    model.autonomy_allow_unmet_demand_user = {
        s.key: system.stages.get_allow_unmet_demand(s) for s in system.stages.ids
    }

    # Logging
    elapsed = datetime.now() - start
    logging.log_file(
        f"Built demand module. Elapsed time: {int(elapsed.total_seconds())}s",
        module=LOG_MODULE_STR,
    )


def _con_demand_supply_sum(
    model: Model,
    ecs: Ecs,
    demands: Demands,
    times: Times,
    mass_unit: MassUnit,
    power_unit: PowerUnit,
    length_unit: LengthUnit,
    passenger_unit: PassengerUnit,
    freight_unit: FreightUnit,
) -> None:
    S_Time = getattr(model, SET_TIME)

    def __rule_demand_supply_sum(m, s, h, e):
        # Get demand sum
        demand_sum = demands.get_demand_sum(
            StageId(s),
            HubId(h),
            EcId(e),
        )

        # Get model unit for the energy carrier
        unit = get_ec_model_unit(
            ecs.get_unit(EcId(e)),
            mass_unit,
            power_unit,
            length_unit,
            passenger_unit,
            freight_unit,
        )

        # Calculate total served demand plus unmet demand
        total_served_plus_unmet = sum(
            times.get_weight(StageId(s), TimeId(t_elem))
            * (
                getattr(m, VAR_DEMANDSUPPLY)[s, h, e, t_elem]
                + getattr(m, VAR_DEMANDUNMET)[s, h, e, t_elem]
            )
            for t_elem in S_Time
        )

        # Served demand plus unmet demand must equal total demand
        return total_served_plus_unmet == demand_sum.to_float(unit=unit)

    setattr(
        model,
        CON_DEMANDSUPPLYSUM,
        Constraint(
            getattr(model, SET_DEMANDSUMTUPLE),
            rule=__rule_demand_supply_sum,
        ),
    )


def _con_unmet_demand_gate_all(
    model: Model,
    ecs: Ecs,
    demands: Demands,
    times: Times,
    mass_unit: MassUnit,
    power_unit: PowerUnit,
    length_unit: LengthUnit,
    passenger_unit: PassengerUnit,
    freight_unit: FreightUnit,
) -> None:
    """
    Unified unmet-demand gating for *all* demand tuples:

      V_AutUnmetDemand[s,h,e,t] <= M(s,h,e,t) * P_DemandUnmetAllowed

    where M(s,h,e,t) is:
      - for demand-profile tuples: the actual demand at (s,h,e,t) in model units
      - for demand-sum tuples: DemandSumBigM[s,h,e] / weight(s,t) in model units
      - otherwise: 0 (no unmet allowed / irrelevant tuple)
    """
    S_Time = getattr(model, SET_TIME)
    S_DemandTuple = getattr(model, SET_DEMANDTUPLE)
    S_Profile = getattr(model, SET_DEMANDPROFILETUPLE)
    S_Sum = getattr(model, SET_DEMANDSUMTUPLE)

    profile_set = set(S_Profile.data())
    sum_set = set(S_Sum.data())

    def rule(m, s, h, e, t_elem):
        # If unmet is globally disabled, this forces unmet = 0 no matter what.
        flag = getattr(m, PAR_DEMANDUNMETALLOWED)[s]

        # Case A: profile tuple -> bound by actual per-timestep demand
        if (s, h, e) in profile_set:
            t_id = TimeId(t_elem)
            unit = (
                get_ec_model_unit(
                    ecs.get_unit(EcId(e)),
                    mass_unit,
                    power_unit,
                    length_unit,
                    passenger_unit,
                    freight_unit,
                )
                / TimeUnit.H
            )

            dv = demands.get_demand_profile(StageId(s), HubId(h), EcId(e)).get_value(
                t_id
            )
            demand = 0.0 if dv is None else dv.to_float(unit=unit)
            M = demand

        # Case B: sum tuple -> bound by per-timestep Big-M
        elif (s, h, e) in sum_set:
            M_sum = getattr(m, PAR_DEMANDSUMBIGM)[s, h, e]
            w_t = times.get_weight(StageId(s), TimeId(t_elem))
            if w_t <= 0:
                return Constraint.Skip
            M = M_sum / w_t

        # Case C: other tuples -> no unmet supposed to exist
        else:
            M = 0.0

        return getattr(m, VAR_DEMANDUNMET)[s, h, e, t_elem] <= M * flag

    setattr(model, CON_DEMANDUNMETGATED, Constraint(S_DemandTuple, S_Time, rule=rule))


def _con_demand_unmet_cost(model: Model, times: Times) -> None:
    S_Time = getattr(model, SET_TIME)

    def __rule_demand_unmet_cost(m, s, h, e):
        return getattr(m, VAR_DEMANDUNMETCOST)[s, h, e] == sum(
            times.get_weight(StageId(s), TimeId(t_elem))
            * getattr(m, PAR_DEMANDUNMETPENALTY)[s, h, e]
            * getattr(m, VAR_DEMANDUNMET)[s, h, e, t_elem]
            for t_elem in S_Time
        )

    setattr(
        model,
        CON_DEMANDUNMETCOST,
        Constraint(getattr(model, SET_DEMANDTUPLE), rule=__rule_demand_unmet_cost),
    )


def _con_demand_unmet_cost_per_stage(model: Model) -> None:
    S_DemandTuple = getattr(model, SET_DEMANDTUPLE)

    def __rule_demand_unmet_cost_per_stage(m, s):
        return getattr(m, VAR_DEMANDUNMETCOSTPERSTAGE)[s] == sum(
            getattr(m, VAR_DEMANDUNMETCOST)[s_, h, e]
            for (s_, h, e) in S_DemandTuple
            if s_ == s
        )

    setattr(
        model,
        CON_DEMANDUNMETCOSTPERSTAGE,
        Constraint(getattr(model, SET_STAGE), rule=__rule_demand_unmet_cost_per_stage),
    )


def _con_demand_unmet_cost_total(model: Model) -> None:
    def __rule_demand_unmet_cost_total(m):
        return getattr(m, VAR_DEMANDUNMETCOSTTOTAL) == sum(
            getattr(m, VAR_DEMANDUNMETCOSTPERSTAGE)[s] for s in getattr(m, SET_STAGE)
        )

    setattr(
        model,
        CON_DEMANDUNMETCOSTTOTAL,
        Constraint(rule=__rule_demand_unmet_cost_total),
    )
