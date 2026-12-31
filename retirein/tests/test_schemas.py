"""Input contracts, calendar grid and reproducibility checks."""

from datetime import date

import pytest
from pydantic import ValidationError

from retirein.engine.schemas import (
    NPS,
    PPF,
    Annuity,
    Asset,
    Emergency,
    Expense,
    Goal,
    Macro,
    Maturity,
    Plan,
    Profile,
    SimulationSettings,
    Spouse,
    identity_correlation,
    month_date,
)


def test_import_normalizes_calendar_and_household_ownership() -> None:
    # Catches: An imported plan shifts a February birthday or misassigns the spouse's assets.
    plan = Plan(
        start_date=date(2026, 12, 31),
        profile=Profile(
            date_of_birth=date(1988, 2, 29),
            retirement_age=50,
            spouse=Spouse(age=36, retirement_age=57, assets=[Asset(id="spouse")]),
        ),
        assets=[Asset(id="primary", kind="ppf", ppf=PPF(opening_year=2010))],
        expenses=[Expense(category="healthcare", amount_today=5_000)],
        goals=[Goal(name="Education", amount_today=100_000, target_age=42)],
        emergencies=[Emergency(age=55, name="Repair", amount=1_000)],
    )
    restored = Plan.model_validate_json(plan.model_dump_json())
    assert restored.start_date == date(2026, 12, 1)
    assert restored.retirement_month == 134
    assert restored.date_at_month(restored.retirement_month) == date(2038, 2, 1)
    assert [asset.owner for asset in restored.household_assets] == ["primary", "spouse"]


def test_immediate_retirement_and_calendar_disambiguation() -> None:
    # Catches: A leap-day start misplaces the first retirement month or shifts day-preserving date arithmetic.
    plan = Plan(
        start_date=date(2028, 2, 29),
        profile=Profile(current_age=58, retirement_age=58, planning_horizon_age=58),
    )
    assert plan.retirement_month == plan.horizon_month == 0
    assert plan.month_at_date(date(2028, 4, 30)) == 2
    assert plan.date_at_month(-1) == date(2028, 1, 1)
    assert month_date(date(2028, 2, 29), 12, keep_day=True) == date(2029, 2, 28)


@pytest.mark.parametrize(
    ("model", "data", "message"),
    [
        (Profile, {"current_age": 62}, "Retirement age"),
        (Profile, {"planning_horizon_age": 59}, "Planning horizon"),
        (Profile, {"current_age": 50, "date_of_birth": "1976-01-01"}, "current age"),
        (Expense, {"start_age": 55, "end_age": 54}, "Expense end age"),
        (Goal, {"name": "Trip", "amount_today": 10}, "either a goal year"),
        (Emergency, {"month": 1, "recurring": True}, "frequency"),
        (Emergency, {"month": 1, "kind": "job_loss"}, "duration"),
        (Emergency, {"month": 1, "age": 40}, "either an emergency month"),
        (NPS, {"equity_share": 0.5}, "all three NPS shares"),
        (
            NPS,
            {"equity_share": 0.6, "corporate_bond_share": 0.3, "government_bond_share": 0.2},
            "100%",
        ),
        (Maturity, {"date": "2030-01-01", "age": 65}, "a maturity date or"),
        (PPF, {"opening_date": "2030-01-01", "opening_year": 2029}, "must agree"),
        (Asset, {"kind": "cash", "annuity": Annuity()}, "incompatible"),
        (SimulationSettings, {"mode": "historical"}, "CSV"),
        (SimulationSettings, {"longevity_mode": "mortality_table"}, "mortality table"),
    ],
)
def test_reject_invalid_inputs(
    model: type, data: dict[str, object], message: str,
) -> None:
    # Catches: An imported plan accepts inconsistent cross-field inputs that would make the projection ambiguous.
    with pytest.raises(ValidationError, match=message):
        model.model_validate(data)


def test_duplicate_assets_and_future_birth_rejected() -> None:
    # Catches: Duplicate account IDs overwrite ledger entries or a birth date after plan start yields a negative age.
    with pytest.raises(ValidationError, match="unique across the household"):
        Plan(assets=[Asset(), Asset()])
    with pytest.raises(ValidationError, match="Date of birth"):
        Plan(
            start_date=date(2028, 3, 1), profile=Profile(date_of_birth=date(2028, 4, 1)),
        )


def test_correlation_geometry() -> None:
    # Catches: The model accepts a nonsymmetric or indefinite matrix, or rejects valid perfect correlation.
    with pytest.raises(ValidationError, match="5×5 or 6×6"):
        Macro(correlation=[[1.0]])
    asymmetric = identity_correlation()
    asymmetric[0][1] = 0.1
    with pytest.raises(ValidationError, match="symmetric"):
        Macro(correlation=asymmetric)
    indefinite = identity_correlation()
    for i, j, value in ((0, 1, 0.9), (0, 2, 0.9), (1, 2, -0.9)):
        indefinite[i][j] = indefinite[j][i] = value
    with pytest.raises(ValidationError, match="positive semidefinite"):
        Macro(correlation=indefinite)
    singular = identity_correlation(6)
    singular[0][5] = singular[5][0] = 1.0
    assert Macro(correlation=singular).correlation == singular
