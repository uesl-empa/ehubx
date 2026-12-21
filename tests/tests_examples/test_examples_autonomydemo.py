import os

import pytest
import yaml
from pyomo.core import value

from ehubx import EcId, EhubX, HubId, StageId
from ehubx.model import autonomy_model

from ..util import DIRNAME_EXAMPLES, DIRNAME_TMPTESTMODEL, init_tmp_model


def _build_autonomy_demo(allow_unmet_demand):
    """Build the autonomy demo model with the flag set on all stages (None = key absent)."""
    init_tmp_model(os.path.join(DIRNAME_EXAMPLES, "autonomy_demo"))

    stages_file = os.path.join(DIRNAME_TMPTESTMODEL, "inputs", "basic", "stages.yaml")
    with open(stages_file, encoding="utf-8") as f:
        content = yaml.safe_load(f)
    for stage in content["stages"]:
        if allow_unmet_demand is None:
            stage.pop("autonomy_allow_unmet_demand", None)
        else:
            stage["autonomy_allow_unmet_demand"] = allow_unmet_demand
    with open(stages_file, "w", encoding="utf-8") as f:
        yaml.safe_dump(content, f, sort_keys=False)

    ehubx = EhubX()
    ehubx.model_dir_path = DIRNAME_TMPTESTMODEL
    ehubx.parse()
    ehubx.build()
    return ehubx._model


def _unmet_allowed_values(model, enabled):
    autonomy_model.configure_autonomy(model, enabled=enabled)
    par = getattr(model, autonomy_model.PAR_DEMANDUNMETALLOWED)
    return {value(par[s]) for s in getattr(model, autonomy_model.SET_STAGE)}


@pytest.mark.parametrize(
    "flag, expected_if_enabled",
    [
        (True, 1),   # This catches the problem observed in #17 regression:
                     # demand_model.build() stopped storing the per-stage
                     # flags, so this silently became 0
        (False, 0),
        (None, 0),   # key absent
    ],
)
def test_autonomy_allow_unmet_demand_reaches_model(flag, expected_if_enabled):
    model = _build_autonomy_demo(flag)
    assert model.find_component(autonomy_model.PAR_DEMANDUNMETALLOWED) is not None

    # Autonomy enabled: the stage flag decides
    assert _unmet_allowed_values(model, enabled=True) == {expected_if_enabled}
    # Autonomy disabled: unmet demand is never allowed, whatever the flag
    assert _unmet_allowed_values(model, enabled=False) == {0}


# --------------------------------------------------------------------- #
# Big-M of the autonomy cross-import/export gating (#63)                 #
# --------------------------------------------------------------------- #
IDX_ELEC = ("S1", "H1", "Elec", 1)
"""(stage, hub, ec, timestep) of the demo's only CROSS carrier"""


def _build_demo_with(imp_elec=None, exp_elec=None):
    """Build the autonomy demo, replacing the bounds of the Elec import by the
    keys in imp_elec and/or writing an exports.yaml holding a single Elec
    export with the keys in exp_elec (both e.g. {"max": "20 kW"}).

    Returns the Pyomo model and the parsed energy system."""
    init_tmp_model(os.path.join(DIRNAME_EXAMPLES, "autonomy_demo"))
    basic_dir = os.path.join(DIRNAME_TMPTESTMODEL, "inputs", "basic")

    if imp_elec is not None:
        imports_file = os.path.join(basic_dir, "imports.yaml")
        with open(imports_file, encoding="utf-8") as f:
            entries = yaml.safe_load(f)
        for entry in entries:
            if entry["ec"] == "Elec":
                # Drop whatever the demo ships, then apply the test's bounds
                entry.pop("max", None)
                entry.pop("sum_max", None)
                entry.update(imp_elec)
        with open(imports_file, "w", encoding="utf-8") as f:
            yaml.safe_dump(entries, f, sort_keys=False)

    if exp_elec is not None:
        entry = {"stages": "S1", "hubs": "H1", "ec": "Elec", "price": "-0.05 CHF/kWh"}
        entry.update(exp_elec)
        with open(os.path.join(basic_dir, "exports.yaml"), "w", encoding="utf-8") as f:
            yaml.safe_dump([entry], f, sort_keys=False)

    ehubx = EhubX()
    ehubx.model_dir_path = DIRNAME_TMPTESTMODEL
    ehubx.parse()
    ehubx.build()
    return ehubx._model, ehubx.energy_system


def _gating_bigm(model, con_name):
    """Recover the Big-M of a gating row. Its body is
    V_Flow[...] - M * (1 - V_AutAlive[...]), so with every flow and alive
    variable at zero the body evaluates to -M."""
    for var_name in (autonomy_model.VAR_IMP, autonomy_model.VAR_EXP):
        var = model.find_component(var_name)
        if var is not None:
            for var_data in var.values():
                var_data.value = 0
    for var_data in getattr(model, autonomy_model.VAR_AUTALIVE).values():
        var_data.value = 0

    con_set = getattr(model, autonomy_model.CON_AUTENABLEDSET)
    return -value(getattr(con_set, con_name)[IDX_ELEC].body)


def test_autonomy_bigm_uses_scalar_import_max():
    """A scalar 'max' in imports.yaml must bound the gating row. It used to be
    ignored, because the guard tested TimeSeries.has_values, which is true only
    for per-timestep profiles, so M fell back to the 1e6 constant (#63)"""
    model, _ = _build_demo_with(imp_elec={"max": "20 kW"})

    bigm = _gating_bigm(model, autonomy_model.CON_AUTNOCROSSIMPORTWHENALIVE)
    assert bigm == pytest.approx(20.0)
    # Equivalently: never looser than the bound V_Imp already carries
    assert bigm == pytest.approx(getattr(model, autonomy_model.VAR_IMP)[IDX_ELEC].ub)


def test_autonomy_bigm_uses_scalar_export_max():
    """Same for a scalar 'max' in exports.yaml"""
    model, _ = _build_demo_with(exp_elec={"max": "5 kW"})

    bigm = _gating_bigm(model, autonomy_model.CON_AUTNOCROSSEXPORTWHENALIVE)
    assert bigm == pytest.approx(5.0)


def test_autonomy_bigm_keeps_working_sum_max():
    """A finite sum_max still gives the per-timestep bound it implies, i.e. the
    fix to the 'max' branch did not disturb the sum_max branch"""
    model, _ = _build_demo_with(imp_elec={"sum_max": "10000 kWh"})

    bigm = _gating_bigm(model, autonomy_model.CON_AUTNOCROSSIMPORTWHENALIVE)
    assert bigm == pytest.approx(10000.0)


def test_autonomy_bigm_falls_back_to_heuristic_for_imports():
    """With neither max nor sum_max there is nothing to read from the input
    files, but V_Imp is still bounded by the heuristic inflow limit, so the
    Big-M must use that rather than the 1e6 constant (#63)"""
    model, _ = _build_demo_with(imp_elec={})

    bigm = _gating_bigm(model, autonomy_model.CON_AUTNOCROSSIMPORTWHENALIVE)
    assert bigm != pytest.approx(autonomy_model.DEF_AUT_BIGM_FALLBACK)
    assert bigm == pytest.approx(getattr(model, autonomy_model.VAR_IMP)[IDX_ELEC].ub)


def test_autonomy_bigm_keeps_constant_fallback_for_exports():
    """Exports deliberately keep the constant fallback: V_Exp carries no upper
    bound of its own, and the heuristic limit is derived from demand, so using
    it would be a new restriction rather than a tighter form of an existing
    one (#63)"""
    model, system = _build_demo_with(exp_elec={})

    bigm = _gating_bigm(model, autonomy_model.CON_AUTNOCROSSEXPORTWHENALIVE)
    assert bigm == pytest.approx(autonomy_model.DEF_AUT_BIGM_FALLBACK)
    # The point of the assertion above: the Big-M must NOT be the heuristic
    # outflow limit. That one is derived from demand, while nothing caps
    # V_Exp, so using it would forbid exports the model currently allows.
    heur_out = system.get_heur_limit_max_out(
        StageId("S1"), HubId("H1"), EcId("Elec")
    ).to_float()
    assert bigm != pytest.approx(heur_out)


@pytest.mark.parametrize(
    "exp_elec, expect_warning",
    [
        ({}, True),  # neither max nor sum_max: unbounded from above
        ({"min": "1 kW"}, True),  # a min bounds nothing from above
        ({"max": "5 kW"}, False),
        ({"max": "0 kW"}, False),
        ({"sum_max": "500 kWh"}, False),
    ],
)
def test_unbounded_export_is_reported(exp_elec, expect_warning):
    """An export with no upper bound at all must be reported once, since
    nothing else in the model limits V_Exp (#63)"""
    _build_demo_with(exp_elec=exp_elec)

    log_file = os.path.join(DIRNAME_TMPTESTMODEL, "ehubX.log")
    with open(log_file, encoding="utf-8") as f:
        log = f.read()
    hits = log.count("Neither max nor sum_max is set for export")

    assert hits == (1 if expect_warning else 0)
