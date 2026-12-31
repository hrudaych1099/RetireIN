from datetime import date
from pathlib import Path

import numpy as np
import pytest

from retirein.engine.montecarlo import simulate
from retirein.engine.rules_loader import load_rules
from retirein.engine.scenarios import run_plan, scenario_plan
from retirein.engine.schemas import (
    Asset,
    Emergency,
    Expense,
    Insurance,
    Plan,
    Profile,
    SimulationSettings,
)
from retirein.engine.solvers import (
    earliest_retirement,
    runway,
    solve_sip,
    solve_spending,
    swr_grid,
)


def _plan() -> Plan:
    return Plan(
        start_date=date(2027, 1, 1),
        profile=Profile(current_age=60, retirement_age=60, planning_horizon_age=61),
        expenses=[Expense(amount_today=1_000)],
        assets=[Asset(id="fund", current_balance=100_000, asset_class="equity")],
    )


def test_scenario_shocks_and_required_corpus() -> None:
    # Catches: A sequence shock starts in the wrong month or scenario-specific inflation is omitted from corpus need.
    plan = _plan()
    rules = load_rules()
    base = run_plan(plan, rules)
    stagflation = run_plan(plan, rules, "stagflation")
    assert base.required_corpus > 0
    assert base.pretax_retirement is not None
    assert base.pretax_required_corpus <= base.required_corpus
    assert base.funded_ratio == pytest.approx(base.projected_corpus / base.required_corpus)
    assert stagflation.required_corpus > base.required_corpus
    extended = plan.model_copy(update={
        "profile": plan.profile.model_copy(update={"planning_horizon_age": 63}),
    })
    _, rates = scenario_plan(extended, rules, "sequence_risk")
    assert rates is not None
    assert rates[extended.retirement_month, 0] == -0.30
    assert rates[24, 0] == plan.macro.equity_return
    conservative = run_plan(plan, rules, "conservative")
    optimistic = run_plan(plan, rules, "optimistic")
    assert conservative.required_corpus > optimistic.required_corpus
    assert conservative.snapshot.scenario == "conservative"


def test_zero_volatility_matches_deterministic_success() -> None:
    plan = _plan()
    macro = plan.macro.model_copy(update={
        "volatilities": {key: 0.0 for key in plan.macro.volatilities},
        "inflation_volatility": 0.0,
    })
    plan = plan.model_copy(update={"macro": macro})
    rules = load_rules()
    result = simulate(plan, rules, SimulationSettings(paths=20), np.random.default_rng(42))
    deterministic = run_plan(plan, rules)
    assert result.success_probability == float(deterministic.retirement.success)
    np.testing.assert_array_equal(result.percentile_paths[50], deterministic.retirement.balances)


def test_seeded_paths_repeat() -> None:
    plan = _plan()
    rules = load_rules()
    settings = SimulationSettings(paths=20, seed=99)
    first = simulate(plan, rules, settings, np.random.default_rng(99))
    second = simulate(plan, rules, settings, np.random.default_rng(99))
    np.testing.assert_array_equal(first.final_balances, second.final_balances)
    assert "stochastic monthly returns before retirement" in " ".join(first.scope)


def test_historical_input_and_solver_unsolved() -> None:
    # Catches: Historical CSV fails to produce real paths, or a solver reports success for an infeasible target.
    plan = _plan()
    rules = load_rules()
    csv_text = (
        "equity,debt,gold,real_estate,cash,inflation\n" +
        "0.01,0.005,0,0,0.002,0.004\n" * 12
    )
    settings = SimulationSettings(paths=10, mode="historical", historical_csv=csv_text)
    result = simulate(plan, rules, settings, np.random.default_rng(3))
    assert result.paths == 10
    assert result.warnings
    assert result.real_percentile_paths is not None
    assert result.probability_needing_borrowing == 0
    assert solve_sip(plan, rules, target=1e9, bounds=(0, 1)).solved is False
    spending = solve_spending(plan, rules, bounds=(0, 2))
    assert spending.solved is True
    assert spending.monthly_spending == pytest.approx(spending.value * 1_000)
    assert runway(plan, rules).value == pytest.approx(1.0)
    assert earliest_retirement(plan, rules, bounds=(60, 60)).solved is True


def test_funding_solver_rejects_corpus_that_cannot_pay_on_time() -> None:
    # Catches: The funded ratio passes a plan that cannot pay monthly expenses from its locked account.
    plan = _plan()
    rules = load_rules()
    inaccessible = plan.assets[0].model_copy(update={"liquidity": "locked"})
    plan = plan.model_copy(update={"assets": [inaccessible]})
    outcome = run_plan(plan, rules)
    assert outcome.funded_ratio > 1
    assert not outcome.retirement.success
    assert not earliest_retirement(plan, rules, bounds=(60, 60)).solved


def test_historical_file_path_is_not_read(tmp_path: Path) -> None:
    # Catches: The historical-input parser treats submitted text as a local file path instead of CSV content.
    path = tmp_path / "returns.csv"
    path.write_text(
        "equity,debt,gold,real_estate,cash,inflation\n0.01,0,0,0,0,0\n" * 12,
        encoding="utf-8",
    )
    settings = SimulationSettings(paths=2, mode="historical", historical_csv=str(path))
    with pytest.raises(ValueError, match="monthly columns"):
        simulate(_plan(), load_rules(), settings, np.random.default_rng(1))


def test_swr_grid_has_expected_shape() -> None:
    # Catches: The SWR grid drops combinations when both horizon and allocation contain multiple options.
    result = swr_grid(
        _plan(), load_rules(), rates=(0.03, 0.08), retirement_ages=(60,),
        horizons=(1, 2), equity_shares=(0.3, 0.7),
    )
    assert result.success.shape == (1, 2, 2, 2)
    assert len(result.rows) == 8
    assert all(0 <= row["success"] <= 1 for row in result.rows)


def test_annual_step_age_hazard_insurance_and_conditional_shortfall() -> None:
    # Catches: Annual paths ignore age-specific event probabilities or charge the insured portion of a medical shock.
    plan = _plan().model_copy(update={
        "expenses": [],
        "insurance": Insurance(health_sum_insured=50_000),
        "emergencies": [Emergency(
            month=0, kind="medical", amount_basis="nominal", amount=200_000,
            probability=0, age_hazard={60: 0.5}, insurance_eligible=True,
        )],
    })
    settings = SimulationSettings(paths=200, seed=7, return_step="annual")
    result = simulate(plan, load_rules(), settings, np.random.default_rng(7))
    assert "Annual correlated lognormal" in result.scope[0]
    assert 0 < result.success_probability < 1
    assert result.probability_needing_borrowing == pytest.approx(1 - result.success_probability)
    assert result.expected_real_shortfall == pytest.approx(50_000)
