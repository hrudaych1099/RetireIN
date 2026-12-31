"""Manual Tax Year 2026–27 examples with official policy references.

Budget memo (old slabs, surcharge and cess): https://www.indiabudget.gov.in/doc/memo.pdf
Budget FAQ (new slabs): https://www.incometaxindia.gov.in/documents/20117/15766092/FAQs-Budget-2026.pdf#page=64
Income-tax Act (rebates, NPS, rent and gratuity): https://www.incometaxindia.gov.in/documents/d/guest/income_tax_act_2025_as_amended_by_fa_act_2026-pdf
Salary deduction: https://www.incometaxindia.gov.in/en/income-from-salary
Capital gains: https://wmstatic-prd.incometaxindia.gov.in/documents/20117/42998/Capital-Gain_2026-03-19_04-23-21_6cf0a8_en.pdf/e618991c-ac51-4d19-fbbc-bb18013f948d#page=21
"""

from datetime import date
from pathlib import Path

import pytest

from retirein.engine.rules_loader import UNVERIFIED, load_rules
from retirein.engine.schemas import CapitalLoss, TaxInputs
from retirein.engine.tax import (
    TaxIncome,
    compute_tax,
    with_capital_loss_history,
    withdrawal_tax,
)


@pytest.mark.parametrize(
    ("income", "age", "resident", "expected"),
    [
        pytest.param(500_000, 45, True, 0, id="resident-rebate"),  # Income-tax Act
        pytest.param(600_000, 45, True, 33_800, id="adult"),  # Budget memo
        pytest.param(600_000, 60, True, 31_200, id="senior"),  # Budget memo
        pytest.param(600_000, 80, True, 20_800, id="super-senior"),  # Budget memo
        pytest.param(500_000, 85, False, 13_000, id="nonresident"),  # Budget memo and Income-tax Act
        pytest.param(1_400_000, 45, True, 241_800, id="highest-slab"),  # Budget memo
        # Catches: Old regime uses the new cap or employee-pension deduction for a family pension.
        pytest.param(TaxIncome(slab_income=510_000, family_pension=60_000), 45, True, 24_440,
                     id="family-pension"),  # Income-tax Act, 2025, s. 93(1)(d)(ii)
    ],
)
def test_old_regime(income: float | TaxIncome, age: float, resident: bool, expected: float) -> None:
    result = compute_tax(income if isinstance(income, TaxIncome) else TaxIncome(slab_income=income),
                         TaxInputs(regime="old"),
                         load_rules(), 2026, age, resident=resident)
    assert result.total == expected
    assert sum(result.breakdown.values()) == pytest.approx(result.total)


@pytest.mark.parametrize(
    ("income", "expected"),
    [
        (TaxIncome(salary=1_275_000), 0),  # Salary deduction and Income-tax Act
        (TaxIncome(slab_income=1_210_000), 10_400),  # Income-tax Act and Budget memo
        (TaxIncome(slab_income=1_400_000), 93_600),  # Budget FAQ and Budget memo
        (TaxIncome(slab_income=2_400_000), 312_000),  # Budget FAQ and Budget memo
        (TaxIncome(slab_income=3_000_000), 499_200),  # Budget FAQ and Budget memo
        (TaxIncome(slab_income=1_400_000, equity_short_gains=50_000), 104_000),  # Capital gains
        (TaxIncome(slab_income=1_400_000, equity_long_gains=225_000), 106_600),  # Capital gains
        (TaxIncome(slab_income=1_400_000, equity_long_gains=125_000), 93_600),  # Capital gains
        (TaxIncome(slab_income=1_400_000, nps_lump_sum=800_000, nps_corpus=1_000_000), 124_800),  # Income-tax Act
        (TaxIncome(slab_income=1_400_000, rent=100_000), 104_520),  # Income-tax Act
        # Catches: §202 house-property loss restriction allows a loss against ordinary income.
        (TaxIncome(slab_income=1_400_000, rent=100_000, rental_loan_interest=120_000), 93_600),  # §202
        # Catches: Capital loss is clipped or a long-term loss shelters short-term gains.
        (TaxIncome(slab_income=1_400_000, other_short_gains=-100_000,
                   equity_short_gains=150_000, other_long_gains=-75_000), 104_000),  # §§108 and 109
        (TaxIncome(slab_income=1_400_000, gratuity=100_000, gratuity_exempt=100_000), 93_600),  # Income-tax Act
        # Catches: New regime omits the capped deduction for a qualifying family pension.
        (TaxIncome(slab_income=1_400_000, family_pension=100_000), 105_300),  # Income-tax Act, 2025, s. 93(1)(d)(i)
        (TaxIncome(slab_income=5_001_000), 1_124_240),  # Budget memo
    ],
)
def test_new_regime(income: TaxIncome, expected: float) -> None:
    result = compute_tax(income, TaxInputs(regime="new"), load_rules(), 2026, 59)
    assert result.total == expected
    assert sum(result.breakdown.values()) == pytest.approx(result.total)


def test_compare_future_policy_and_withdrawal_effective_rate():
    # Catches: Compare mode chooses the wrong regime or charges the full liability to the withdrawal.
    result = withdrawal_tax(
        TaxIncome(slab_income=1_400_000),
        TaxIncome(slab_income=1_400_000, equity_short_gains=50_000),
        100_000, TaxInputs(regime="compare"), load_rules(), 2035, 63,
    )
    assert result.new_total == result.total == 104_000
    assert result.old_total > result.new_total
    assert result.on_withdrawals == 10_400
    assert result.effective_withdrawal_rate == 0.104
    assert result.effective_fiscal_year == 2026
    assert result.warnings[0].startswith(UNVERIFIED)


def test_capital_losses_keep_owner_term_expiry_and_usage():
    # Catches: §§108 and 111 permit a loss to offset the wrong owner, term, year, or multiple years.
    inputs = TaxInputs(forecast_timely_loss_returns=True, opening_capital_losses=[
        CapitalLoss(tax_year=2017, short_term=90_000),
        CapitalLoss(tax_year=2018, short_term=30_000),
        CapitalLoss(tax_year=2025, owner="spouse", short_term=99_000),
    ])
    history = {
        ("primary", 2026): TaxIncome(equity_short_gains=40_000, other_long_gains=-50_000),
        ("primary", 2027): TaxIncome(other_long_gains=10_000),
    }
    income = TaxIncome(equity_short_gains=70_000, other_long_gains=50_000)
    adjusted = with_capital_loss_history(income, history, "primary", 2028, inputs, load_rules())
    assert adjusted.equity_short_gains == 70_000
    assert adjusted.other_long_gains == 10_000


def test_rules_have_provenance_and_dont_return_unverified_values(tmp_path: Path) -> None:
    # Catches: A dated but unverified rule is treated as effective, including in a legacy rule file.
    rules = load_rules()
    on = date(2026, 12, 31)
    unverified_date = date(2025, 12, 31)
    entry = rules.resolve("epf.interest_rate", unverified_date)
    assert entry is not None and entry.status == UNVERIFIED
    assert rules.get("epf.interest_rate", unverified_date) is None
    assert rules.get("tax.new.rebate_cap", on) == 60_000
    assert rules.get("tax.new.rebate_cap", date(2035, 12, 1)) is None
    for entry in rules.entries:
        if entry.status == "VERIFIED":
            assert entry.source_url.startswith("https://")
            assert entry.last_verified is not None

    (tmp_path / "legacy.yaml").write_text(
        'version: legacy\nrules:\n'
        '  example.unverified:\n'
        '    value: 0.05\n'
        '    effective_from: "2025-04-01"\n'
        '    source_url: null\n'
        '    last_verified: null\n'
        '    status: "NEEDS VERIFICATION"\n',
        encoding="utf-8",
    )
    legacy = load_rules(tmp_path)
    assert legacy.get("example.unverified", on) is None
    assert legacy.warnings[0].startswith(UNVERIFIED)
