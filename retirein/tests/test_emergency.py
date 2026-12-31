"""Liquidity gates and auditable withdrawals."""

from datetime import date

import numpy as np

from retirein.engine.emergency import (
    AccountState,
    BorrowingFacility,
    WithdrawalContext,
    emergency_amount,
    event_months,
    insurance_offset,
    withdraw,
)
from retirein.engine.rules_loader import load_rules
from retirein.engine.schemas import (
    NPS,
    PPF,
    Asset,
    Emergency,
    Insurance,
    Maturity,
    Plan,
    Profile,
    Property,
)


def _plan() -> Plan:
    return Plan(start_date=date(2026, 4, 1), profile=Profile(current_age=60, retirement_age=60, planning_horizon_age=70))


def test_nps_partial_purpose_limit_and_frequency() -> None:
    # Catches: Repeat Tier I withdrawals reuse already-withdrawn allowance or are capped at four after retirement.
    plan = _plan()
    rules = load_rules()
    account = AccountState(
        Asset(id="nps", kind="nps", nps=NPS(opening_date=date(2020, 1, 1))),
        100_000, 60_000, own_contributions=80_000,
    )
    permitted = Emergency(month=0, amount=30_000, permitted_purpose="medical", allowed_sources=["nps"])
    first = withdraw([account], 30_000, WithdrawalContext(plan, rules, 0, event=permitted))
    assert np.isclose(first.net, 20_000)
    assert first.shortfall == 10_000
    second = withdraw([account], 1000, WithdrawalContext(plan, rules, 1, event=permitted))
    assert second.net == 0
    assert account.prior_withdrawals == 1
    wrong = Emergency(month=0, amount=1000, permitted_purpose="holiday", allowed_sources=["nps"])
    assert withdraw([account], 1000, WithdrawalContext(plan, rules, 60, event=wrong)).net == 0
    account.prior_withdrawals = 4
    account.own_contributions += 12_000
    repeat = withdraw([account], 30_000, WithdrawalContext(plan, rules, 36, event=permitted))
    assert repeat.net == 3_000
    # Catches: Tier II routing bypasses the account's explicit maturity restriction.
    locked = AccountState(Asset(id="nps", kind="nps", nps=NPS(tier=2), maturity=Maturity(age=62)),
                          20_000, 20_000)
    assert withdraw([locked], 2_000, WithdrawalContext(plan, rules, 0, event=permitted)).net == 0
    assert withdraw([locked], 2_000, WithdrawalContext(plan, rules, 24, event=permitted)).net == 2_000


def test_ppf_historical_cap_and_one_withdrawal_per_year() -> None:
    plan = _plan()
    rules = load_rules()
    account = AccountState(Asset(id="ppf", kind="ppf", ppf=PPF(opening_year=2019)), 100_000, 100_000)
    event = Emergency(month=0, amount=40_000, allowed_sources=["ppf"])
    missing = withdraw([account], 1000, WithdrawalContext(plan, rules, 0, event=event))
    assert missing.net == 0
    assert any("historical PPF" in warning for warning in missing.warnings)
    account.ppf_balance_history = {2025: 80_000, 2022: 60_000}
    result = withdraw([account], 40_000, WithdrawalContext(plan, rules, 0, event=event))
    assert np.isclose(result.net, 30_000)
    assert withdraw([account], 1000, WithdrawalContext(plan, rules, 1, event=event)).net == 0


def test_fd_maturity_and_premature_penalty() -> None:
    plan = _plan()
    rules = load_rules()
    asset = Asset(id="fd", kind="fd", maturity=Maturity(age=62, premature_withdrawal_allowed=True, premature_penalty_rate=0.02))
    account = AccountState(asset, 100_000, 100_000)
    early = withdraw([account], 9800, WithdrawalContext(plan, rules, 0))
    assert np.isclose(early.audit[0].gross, 10_000)
    assert np.isclose(early.audit[0].penalty, 200)
    assert np.isclose(account.balance, 90_000)
    mature = withdraw([account], 1000, WithdrawalContext(plan, rules, 24))
    assert mature.audit[0].penalty == 0


def test_borrowing_auto_order_and_property_gate() -> None:
    plan = _plan()
    rules = load_rules()
    event = Emergency(month=0, amount=2000, allowed_sources=["cash", "loan"])
    cash = AccountState(Asset(id="cash", kind="cash"), 500, 500)
    facility = BorrowingFacility("credit", 5000, 0.12, 12, 0.01)
    result = withdraw([cash], 2000, WithdrawalContext(plan, rules, 0, event=event, borrowing_facilities=[facility]))
    assert np.isclose(result.net, 2000)
    assert len(result.borrowing) == 1
    assert np.isclose(result.borrowing[0].outstanding, 1500 / 0.99)
    property_account = AccountState(Asset(id="home", kind="real_estate", property=Property(emergency_sale_allowed=False)), 100_000, 100_000)
    assert withdraw([property_account], 1000, WithdrawalContext(plan, rules, 0, event=event)).net == 0
    property_account.asset = property_account.asset.model_copy(update={"property": Property(emergency_sale_allowed=True, sale_cost_rate=0.05)})
    property_event = Emergency(month=0, amount=1000, allowed_sources=["real_estate"])
    # Catches: A property can be partially liquidated to fit an emergency target.
    sale = withdraw([property_account], 950, WithdrawalContext(plan, rules, 0, event=property_event))
    assert sale.shortfall == 950
    assert property_account.balance == 100_000
    assert any("whole-property sale" in message for message in sale.warnings)
    auto = withdraw([AccountState(Asset(id="a", kind="cash", exit_load_rate=0.1), 1000, 1000), AccountState(Asset(id="b", kind="cash"), 1000, 1000)], 500, WithdrawalContext(plan, rules, 0, ordered_sources="auto"))
    assert auto.audit[0].source == "b"


def test_event_recurrence_inflation_and_insurance() -> None:
    plan = _plan()
    event = Emergency(month=1, amount=1000, recurring=True, frequency_months=12, kind="medical", insurance_eligible=True)
    assert list(event_months(plan, event))[:3] == [1, 13, 25]
    assert emergency_amount(plan, event, 12) > event.amount
    insurance = Insurance(health_sum_insured=5000, health_deductible=100, health_copay=0.1, health_sub_limit=3000)
    assert np.isclose(insurance_offset(insurance, event, 1000), 810)
