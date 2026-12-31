from datetime import date

import pytest

from retirein.engine.rules_loader import load_rules
from retirein.engine.scenarios import run_plan
from retirein.engine.schemas import (
    EPF,
    NPS,
    Annuity,
    Asset,
    CapitalGains,
    Emergency,
    Expense,
    Gratuity,
    LeaveEncashment,
    Loan,
    Macro,
    Maturity,
    Plan,
    Profile,
    Property,
    Strategy,
    TaxInputs,
)


def test_nps_uses_full_exit_wealth_for_exemption_and_bridges_deferred_annuity():
    # Catches: NPS applies the exemption to the payout instead of full exit wealth or pays annuity income before its start.
    plan = Plan(
        start_date=date(2026, 12, 1),
        profile=Profile(current_age=60, retirement_age=60, planning_horizon_age=61),
        assets=[Asset(id="nps", kind="nps", current_balance=2_000_000,
                      nps=NPS(opening_date=date(2008, 1, 1)))],
        strategy=Strategy(annuitization_pct=0.2, annuity_rate=0.06, annuity_start_age=60.5),
        macro=Macro(cash_return=0),
        tax=TaxInputs(other_income=1_400_000),
    )
    result = run_plan(plan, load_rules())
    audit = result.retirement.audit
    assert next(item for item in audit if item.kind == "nps_annuity_purchase").gross == 400_000
    assert next(item for item in audit if item.kind == "nps_exit").net == 1_600_000
    assert result.retirement.income[0] == pytest.approx(1_400_000 / 12)
    assert result.retirement.income[6] == pytest.approx(1_400_000 / 12 + 2000)
    assert result.retirement.taxes[0] == pytest.approx(93_600 / 12 + 72_800)
    assert result.pretax_retirement.taxes[0] == 0


def test_nps_normal_exit_by_subscription_and_early_exit_before_60():
    # Catches: The subscription-period rule falsely releases employment-linked accounts or a generic maturity bypasses NPS exit.
    plan = Plan(
        start_date=date(2026, 12, 1),
        profile=Profile(current_age=55, retirement_age=55.25, planning_horizon_age=56),
        assets=[
            Asset(id="long-nps", kind="nps", current_balance=2_500_000,
                  expected_return=0, nps=NPS(opening_date=date(2010, 1, 1), all_citizen=True)),
            Asset(id="young-nps", kind="nps", current_balance=2_500_000,
                  expected_return=0, nps=NPS(opening_date=date(2020, 1, 1), all_citizen=True)),
            Asset(id="employment-linked", kind="nps", current_balance=2_500_000,
                  nps=NPS(opening_date=date(2010, 1, 1), all_citizen=False),
                  maturity=Maturity(age=55.1)),
        ],
    )
    result = run_plan(plan, load_rules())
    outcome = result.retirement
    purchases = {item.name: item.gross for item in outcome.audit if item.kind == "nps_annuity_purchase"}
    assert purchases == {"long-nps": 500_000, "young-nps": 2_000_000}
    assert outcome.account_balances["employment-linked"][-1] > 0
    assert any("generic maturity is ignored" in warning for warning in result.warnings)


@pytest.mark.parametrize(("route", "annuity"), [(None, None), ("normal", 800_000),
                                                ("premature", 1_600_000), ("defer", None)])
def test_government_nps_exit_requires_confirmed_route(route, annuity):
    # Catches: Schedule I Table 1 government exit is assumed from age alone or uses the wrong annuity minimum.
    plan = Plan(
        start_date=date(2026, 12, 1),
        profile=Profile(current_age=60, retirement_age=60, planning_horizon_age=60),
        assets=[Asset(id="government", kind="nps", current_balance=2_000_000,
                      nps=NPS(government=True, exit_route=route))],
    )
    outcome = run_plan(plan, load_rules()).retirement
    assert [line.gross for line in outcome.audit if line.kind == "nps_annuity_purchase"] == (
        [] if annuity is None else [annuity]
    )
    assert bool([line for line in outcome.audit if line.kind == "nps_exit"]) == (annuity is not None)


def test_nps_tax_exemption_is_capped_per_exit():
    # Catches: Unused exemption on one Schedule II NPS exit shelters the taxable excess of another.
    plan = Plan(
        start_date=date(2026, 6, 1),
        profile=Profile(current_age=60, retirement_age=60, planning_horizon_age=60),
        assets=[
            Asset(id="government", kind="nps", current_balance=2_000_000,
                  nps=NPS(government=True, exit_route="normal")),
            Asset(id="private", kind="nps", current_balance=2_000_000, nps=NPS()),
        ],
        tax=TaxInputs(other_income=1_400_000), macro=Macro(cash_return=0), strategy=Strategy(annuity_rate=0),
    )
    result = run_plan(plan, load_rules()).retirement
    assert result.tax_by_fy["primary", 2026].taxable_income == 1_800_000


def test_explicit_lump_sums_and_existing_annuity():
    # Catches: Scheme and insurance proceeds settle in the wrong month or an existing deferred annuity begins early.
    plan = Plan(
        start_date=date(2026, 12, 1),
        profile=Profile(current_age=60, retirement_age=60, planning_horizon_age=61),
        macro=Macro(cash_return=0),
        assets=[
            Asset(id="gratuity", kind="gratuity", gratuity=Gratuity(
                expected_amount=300_000, tax_exempt_amount=300_000,
            )),
            Asset(id="insurance", kind="insurance", maturity=Maturity(age=60.5, proceeds=200_000)),
            Asset(id="annuity", kind="annuity", annuity=Annuity(monthly_amount=1000, start_age=60.5)),
            Asset(id="epf", kind="epf", current_balance=150_000, epf=EPF(service_years=15)),
        ],
    )
    outcome = run_plan(plan, load_rules()).retirement
    assert outcome.balances[1] == 450_000
    assert outcome.income[:6].sum() == 0
    assert outcome.income[6] == 1000
    assert outcome.balances[7] == 651_000


def test_portfolio_annuity_respects_access_and_loads():
    # Catches: An immediate annuity uses future-available assets or commits sale proceeds needed for load and gains tax.
    plan = Plan(
        start_date=date(2026, 12, 1),
        profile=Profile(current_age=60, retirement_age=60, planning_horizon_age=60),
        assets=[
            Asset(id="age-gated", current_balance=100_000, available_age=61),
            Asset(id="date-gated", current_balance=100_000, maturity=Maturity(age=61)),
            Asset(id="sale", current_balance=100_000, cost_basis=80_000, exit_load_rate=0.02,
                  acquisition_date=date(2026, 6, 1), capital_gains=CapitalGains(treatment="equity_stt")),
        ],
        strategy=Strategy(annuitization_pct=1, annuity_rate=0.06),
        tax=TaxInputs(other_income=1_400_000),
    )
    outcome = run_plan(plan, load_rules()).retirement
    purchase = next(item for item in outcome.audit if item.kind == "annuity_purchase")
    assert purchase.gross == 100_000
    assert purchase.net == pytest.approx(94_256)  # Income-tax Act, 2025, §196: 18,000 × 20% plus cess.
    assert outcome.income[0] == pytest.approx(1_400_000 / 12 + 471.28)
    assert outcome.success


@pytest.mark.parametrize("before_retirement", [True, False])
@pytest.mark.parametrize(("acquired", "treatment", "tax_due"), [
    (date(2025, 6, 1), "equity_stt", 9_750),    # Income-tax Act, 2025, §§2(101), 198
    (date(2025, 6, 2), "equity_stt", 41_600),   # Income-tax Act, 2025, §§2(101), 196
    (date(2023, 3, 31), "specified_fund", 26_000),  # §§76, 197
    (date(2023, 4, 1), "specified_fund", 31_200),    # §76
    (date(2017, 5, 1), "equity_stt", 3_250),    # §§90(7), 198
    (date(2018, 6, 2), "sovereign_gold_bond", 0),   # §70(1)(x), Finance Act 2026 §43
])
def test_dated_investment_settlement_matches_across_phases(before_retirement, acquired, treatment, tax_due):
    # Catches: Inconsistent or undated holding periods, specified-fund cutoff, grandfathering or SGB maturity exemption.
    plan = Plan(
        start_date=date(2026, 6, 1), profile=Profile(current_age=60,
            retirement_age=61 if before_retirement else 60, planning_horizon_age=61),
        assets=[Asset(id="investment", current_balance=400_000, cost_basis=200_000,
                      acquisition_date=acquired, expected_return=0,
                      capital_gains=CapitalGains(treatment=treatment, grandfathering_fair_value=250_000,
                                                 sgb_held_from_original_issue=True),
                      maturity=Maturity(date=date(2026, 6, 2)))],
        macro=Macro(cash_return=0), tax=TaxInputs(other_income=1_400_000),
    )
    result = run_plan(plan, load_rules())
    actual = (result.accumulation.tax_paid_by_fy.get(("primary", 2026), 0) if before_retirement
              else result.retirement.taxes[0] - 93_600 / 12)
    assert actual == pytest.approx(tax_due)


def test_property_sale_uses_stamp_value_and_comparable_indexed_tax():
    # Catches: Stamp value becomes cash, or the tax cap compares gain amounts instead of tax under §197(3).
    plan = Plan(
        start_date=date(2026, 6, 1),
        profile=Profile(current_age=60, retirement_age=60, planning_horizon_age=60),
        assets=[Asset(id="house", kind="real_estate", current_balance=1_900_000, cost_basis=1_200_000,
                      acquisition_date=date(2010, 1, 1), property=Property(
                          sale_age=60, stamp_duty_value_at_sale=2_100_000, indexed_cost_at_sale=1_950_000,
                      ))],
        tax=TaxInputs(other_income=1_400_000), macro=Macro(cash_return=0),
    )
    result = run_plan(plan, load_rules()).retirement
    assert result.tax_by_fy["primary", 2026].breakdown["other_long"] == pytest.approx(30_000)
    assert next(event for event in result.audit if event.name == "house").gross == 1_900_000


def test_rental_cash_and_tax_use_different_bases():
    # Catches: §§21–22 are applied to rent after maintenance, or qualifying loan interest reduces cash twice.
    plan = Plan(
        start_date=date(2026, 6, 1),
        profile=Profile(current_age=60, retirement_age=60, planning_horizon_age=60),
        assets=[Asset(id="house", kind="real_estate", current_balance=2_000_000,
                      property=Property(monthly_rent=10_000, monthly_maintenance=2_000,
                                        annual_property_tax=12_000, annual_deductible_loan_interest=12_000))],
        tax=TaxInputs(other_income=1_400_000), macro=Macro(cash_return=0),
    )
    result = run_plan(plan, load_rules()).retirement
    assert result.tax_by_fy["primary", 2026].taxable_income == 1_405_300
    assert result.income_components["rent"][0] == pytest.approx(7_000 - 5_300 * 0.156)


def test_retirement_redemptions_commit_loss_and_deduct_exit_load():
    # Catches: A redemption discards a signed loss or includes an exit load in taxable sale proceeds.
    plan = Plan(
        start_date=date(2026, 6, 1),
        profile=Profile(current_age=60, retirement_age=60, planning_horizon_age=61),
        assets=[
            Asset(id="loss", tax_category="equity", acquisition_date=date(2026, 4, 1),
                  current_balance=40_000, cost_basis=100_000, expected_return=0),
            Asset(id="gain", tax_category="equity", acquisition_date=date(2026, 4, 1),
                  current_balance=200_000, cost_basis=100_000, expected_return=0, exit_load_rate=0.05),
        ],
        emergencies=[
            Emergency(month=0, amount=40_000, amount_basis="nominal", allowed_sources=["loss"]),
            Emergency(month=1, amount=190_000, amount_basis="nominal", allowed_sources=["gain"]),
        ],
        tax=TaxInputs(other_income=1_400_000), macro=Macro(cash_return=0),
    )
    result = run_plan(plan, load_rules()).retirement
    assert result.tax_by_fy["primary", 2026].breakdown["equity_short"] == 6_000
    assert result.tax_by_fy["primary", 2026].on_withdrawals == pytest.approx(6_240)


@pytest.mark.parametrize(("government", "tax_due"), [(True, 0), (False, 36_400)])
def test_leave_encashment_and_verified_epf_cash(government, tax_due):
    # Catches: §19(1) public and private leave exemptions are treated as generic maturity, or EPF gross becomes available as cash.
    plan = Plan(
        start_date=date(2026, 6, 1),
        profile=Profile(current_age=60, retirement_age=60, planning_horizon_age=60),
        assets=[
            Asset(id="leave", kind="leave_encashment",
                  maturity=Maturity(age=60, proceeds=400_000),
                  leave_encashment=LeaveEncashment(government_employee=government,
                      eligible_leave_salary=120_000, average_monthly_salary=20_000, prior_exempt_amount=2_400_000)),
            Asset(id="epf", kind="epf", current_balance=150_000,
                  maturity=Maturity(age=60, proceeds=150_000), epf=EPF(confirmed_net_settlement=140_000)),
        ],
        tax=TaxInputs(other_income=1_400_000), macro=Macro(cash_return=0),
    )
    result = run_plan(plan, load_rules()).retirement
    # ₹300k taxable salary less ₹75k standard deduction. ₹200k at 15%, ₹25k at 20%, plus cess.
    assert result.tax_by_fy["primary", 2026].total == pytest.approx(93_600 + tax_due)
    assert next(event for event in result.audit if event.name == "epf").gross == 140_000
    assert result.taxes[0] == pytest.approx(93_600 / 12 + tax_due + 10_000)


def test_home_loan_paid_before_retirement_is_not_reintroduced():
    # Catches: A loan fully repaid during accumulation reappears as a retirement expense.
    plan = Plan(
        profile=Profile(current_age=59, retirement_age=60, planning_horizon_age=61),
        loans=[Loan(outstanding=100_000, rate=0, emi=10_000, remaining_tenure=10)],
        assets=[Asset(current_balance=1_000_000, expected_return=0)],
        expenses=[Expense(amount_today=1000, inflation_rate=0)],
    )
    result = run_plan(plan, load_rules())
    assert result.accumulation.loans == ()
    assert result.retirement.loan_balances.sum() == 0
    assert result.retirement.expenses[0] == 1000
