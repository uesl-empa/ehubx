"""End-to-end tests that the self-sufficiency model carries the time step
weights.

The fixture model_self_sufficiency has three time steps with a constant
electricity demand, supplied either by a cross-border import or by a
conversion tech turning an internal, non-energy carrier (solar) into
electricity. The tech has no 'out_sum_max', so the linearized method has to
fall back to a demand-derived bound for the domain it triangulates.

The setup is weight-invariant on purpose: giving every time step the weight w
means every step stands for w hours, so demand, imports and conversion output
are all multiplied by w. Self-sufficiency is a ratio of two such sums, so it
must not depend on w. Setting the weights by hand is equivalent to what time
series aggregation produces, and avoids depending on tsam in a test.
"""

import os

import pytest
from pyomo.core import value
from pyomo.repn import generate_standard_repn

from ehubx import EhubX, Glpk, ObjectiveType
from ehubx.core.common import MULT_HEUR_SUM_LIMIT_FROM_DEMAND
from ehubx.data.stage_data import StageId
from ehubx.data.time_data import TimeId
from ehubx.model import conv_tech_model, self_sufficiency_model

from ..util import DIRNAME_TMPTESTMODEL, init_tmp_model


DIRNAME_SELFSUFFICIENCYMODEL: str = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "model_self_sufficiency")
)

NUM_TS: int = 3
"""Number of time steps in the fixture"""

DEMAND_PER_TS: float = 10
"""Electricity demand of the fixture in every time step [kW]"""

DEMAND_SUM_UNWEIGHTED: float = NUM_TS * DEMAND_PER_TS
"""Demand summed over the time steps without weights [kWh]"""

LEGACY_FALLBACK_BOUND: float = MULT_HEUR_SUM_LIMIT_FROM_DEMAND * DEMAND_SUM_UNWEIGHTED
"""The fallback domain bound the linearization used before the weights were
taken into account. It does not depend on the time step weights, which is
exactly the defect"""

S1 = StageId("S1")


def _build(weight: float) -> EhubX:
    """Parse the fixture, give every time step the same weight and build"""
    init_tmp_model(DIRNAME_SELFSUFFICIENCYMODEL)
    ehubx = EhubX()
    ehubx.model_dir_path = DIRNAME_TMPTESTMODEL
    ehubx.parse()
    times = ehubx.energy_system.times
    for t in times.ids:
        times.set_weight(S1, TimeId(t.key_as_int), weight)
    ehubx.build()
    return ehubx


def _solve(weight: float) -> EhubX:
    """Build the fixture at the given weight and maximize self-sufficiency"""
    ehubx = _build(weight)
    ehubx.set_solver(Glpk())
    ehubx.solve_single_obj(obj_type=ObjectiveType.SELFSUFFICIENCY, write_model=False)
    return ehubx


def _var(ehubx: EhubX, name: str):
    return getattr(ehubx._model, name)


def _conv_out_sum(ehubx: EhubX) -> float:
    """Conversion tech output summed over the time steps, without weights"""
    var_out = _var(ehubx, conv_tech_model.VAR_CONVTECHOUT)
    return sum(
        value(var_out["S1", "H1", "XConv", "El", t]) for t in range(1, NUM_TS + 1)
    )


def _imp_internal_coefficients(ehubx: EhubX) -> dict:
    """Coefficient of every variable in the internal imports constraint"""
    constraint = _var(ehubx, self_sufficiency_model.CON_SELFSUFFIMPINTERNAL)
    repn = generate_standard_repn(constraint.body)
    return dict(zip((var.name for var in repn.linear_vars), repn.linear_coefs))


@pytest.mark.parametrize("weight", [1.0, 7.0, 500.0])
def test_internal_imports_carry_the_time_step_weights(weight):
    # Build only: the conversion tech term of V_SelfSufficiencyImpInternal has
    # to appear with the weight as its coefficient. It used to appear with a
    # coefficient of 1, because the stage index arrived from the Pyomo set as
    # a plain str and the weight lookup silently fell back to its default
    coefficients = _imp_internal_coefficients(_build(weight))

    for t in range(1, NUM_TS + 1):
        # The body reads V_SelfSufficiencyImpInternal - sum(...), so the
        # conversion tech terms carry a negative sign
        name = f"V_ConvTechOut[S1,H1,XConv,El,{t}]"
        assert coefficients[name] == pytest.approx(-weight)


def test_self_sufficiency_does_not_depend_on_the_time_step_weights():
    # Solar covers the whole demand at every weight, so the maximum is 1
    for weight in (1.0, 100.0, 500.0, 5000.0):
        ehubx = _solve(weight)
        self_sufficiency = value(
            _var(ehubx, self_sufficiency_model.VAR_SELFSUFFICIENCY)
        )
        assert self_sufficiency == pytest.approx(1.0, abs=1e-6)


def test_internal_imports_equal_the_weighted_conversion_output():
    weight = 500.0
    ehubx = _solve(weight)
    imp_internal = value(_var(ehubx, self_sufficiency_model.VAR_SELFSUFFIMPINTERNAL))

    assert imp_internal == pytest.approx(weight * _conv_out_sum(ehubx))
    assert imp_internal == pytest.approx(weight * DEMAND_SUM_UNWEIGHTED)


def test_fallback_domain_bound_follows_the_weights():
    # With the unweighted fallback bound the internal imports were capped at
    # 100 times the unweighted demand sum, which a weighted model exceeds
    weight = 500.0
    ehubx = _solve(weight)
    imp_internal = value(_var(ehubx, self_sufficiency_model.VAR_SELFSUFFIMPINTERNAL))

    assert imp_internal > LEGACY_FALLBACK_BOUND


def test_unweighted_model_is_unchanged():
    # Guard for the claim that models without clustering and without
    # annualization are unaffected: weight 1 keeps the legacy numbers
    ehubx = _solve(1.0)

    assert value(_var(ehubx, self_sufficiency_model.VAR_SELFSUFFICIENCY)) == (
        pytest.approx(1.0, abs=1e-6)
    )
    assert value(
        _var(ehubx, self_sufficiency_model.VAR_SELFSUFFIMPINTERNAL)
    ) == pytest.approx(DEMAND_SUM_UNWEIGHTED)
    assert value(
        _var(ehubx, self_sufficiency_model.VAR_SELFSUFFIMPCROSS)
    ) == pytest.approx(0.0, abs=1e-6)
