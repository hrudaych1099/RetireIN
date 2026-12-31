"""Individual financial-year tax and incremental withdrawal tax estimates."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from .rules_loader import FINANCIAL_YEAR_START_MONTH, VERIFIED, RuleBook
from .schemas import Asset, Owner, TaxInputs, month_date

ZERO = Decimal(0)
ONE = Decimal(1)
TaxRegime = Literal["old", "new"]
Slabs = tuple[tuple[Decimal | None, Decimal], ...]


@dataclass(frozen=True)
class TaxIncome:
    """Aggregate income streams for one individual and one Indian financial year."""

    salary: float = 0.0
    slab_income: float = 0.0
    equity_short_gains: float = 0.0
    equity_long_gains: float = 0.0
    rent: float = 0.0
    nps_lump_sum: float = 0.0
    nps_corpus: float = 0.0
    gratuity: float = 0.0
    gratuity_exempt: float | None = None
    other_long_gains: float = 0.0
    epf_taxable_interest: float = 0.0
    exempt_income: float = 0.0
    pension: float = 0.0
    annuity: float = 0.0
    debt_fund_gains: float = 0.0
    interest: float = 0.0
    other_short_gains: float = 0.0
    dividend_income: float = 0.0
    family_pension: float = 0.0
    rental_loan_interest: float = 0.0
    private_gratuity_exempt: float = 0.0
    leave_encashment_exempt: float = 0.0
    unsettled_tax_credit: float = 0.0
    property_comparison_sales: int = 0
    property_comparable_gain: float = 0.0
    property_indexed_gain: float = 0.0
    nps_exempt_for_receipts: float | None = None


@dataclass(frozen=True)
class TaxResult:
    total: float
    breakdown: dict[str, float]
    warnings: tuple[str, ...]
    regime: TaxRegime
    effective_rate: float
    on_withdrawals: float = 0.0
    old_total: float | None = None
    new_total: float | None = None
    fiscal_year: int = 0
    effective_fiscal_year: int = 0
    taxable_income: float = 0.0
    effective_withdrawal_rate: float = 0.0


@dataclass(frozen=True)
class _BaseIncome:
    ordinary: Decimal
    dividends: Decimal
    short: Decimal
    listed_long: Decimal
    other_long: Decimal

    @property
    def total(self) -> Decimal:
        return self.ordinary + self.dividends + self.short + self.listed_long + self.other_long


@dataclass(frozen=True)
class _Policy:
    slabs: Slabs
    short_rate: Decimal
    listed_long_rate: Decimal
    listed_long_exempt: Decimal
    other_long_rate: Decimal
    rebate_cap: Decimal
    rebate_threshold: Decimal
    rebate_relief: bool
    surcharge: tuple[tuple[Decimal, Decimal], ...]
    gain_surcharge_cap: Decimal
    cess: Decimal
    round_to: Decimal


def _money(value: float | str | Decimal) -> Decimal:
    number = Decimal(str(value))
    if not number.is_finite():
        raise ValueError("Tax amounts must be finite.")
    return number


def _rounded(amount: Decimal, multiple: Decimal) -> Decimal:
    return (amount / multiple).quantize(ONE, rounding=ROUND_HALF_UP) * multiple


def _slab_tax(amount: Decimal, slabs: Slabs) -> Decimal:
    previous = ZERO
    total = ZERO
    for upper, rate in slabs:
        end = amount if upper is None else min(amount, upper)
        total += (end - previous) * rate
        if end == amount:
            return total
        previous = end
    return total


def _tax_components(
    income: _BaseIncome, policy: _Policy, resident: bool,
) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal]:
    ordinary_total = income.ordinary + income.dividends
    ordinary_tax = _slab_tax(income.ordinary, policy.slabs)
    dividend_tax = _slab_tax(ordinary_total, policy.slabs) - ordinary_tax
    threshold = policy.slabs[0][0]
    allowance = max(ZERO, threshold - ordinary_total) if resident and threshold is not None else ZERO
    short = max(ZERO, income.short - allowance)
    allowance = max(ZERO, allowance - income.short)
    taxable_listed_long = max(ZERO, income.listed_long - policy.listed_long_exempt)
    listed_long = max(ZERO, taxable_listed_long - allowance)
    allowance = max(ZERO, allowance - taxable_listed_long)
    other_long = max(ZERO, income.other_long - allowance)
    return (ordinary_tax, dividend_tax, short * policy.short_rate,
            listed_long * policy.listed_long_rate, other_long * policy.other_long_rate)


def _reduce_income(income: _BaseIncome, difference: Decimal) -> _BaseIncome:
    amounts = [income.ordinary, income.dividends, income.short, income.other_long, income.listed_long]
    for i, amount in enumerate(amounts):
        cut = min(amount, difference)
        amounts[i] -= cut
        difference -= cut
    ordinary, dividends, short, other_long, listed_long = amounts
    return _BaseIncome(ordinary, dividends, short, listed_long, other_long)


def _policy_date(rules: RuleBook, fy: int) -> tuple[date, tuple[str, ...]]:
    dates = sorted(
        entry.effective_from for entry in rules.entries
        if entry.key == "tax.fiscal_year" and entry.status == VERIFIED
    )
    if not dates:
        raise ValueError("No verified tax fiscal year is available.")
    on = date(fy, FINANCIAL_YEAR_START_MONTH, 1)
    if on in dates:
        return on, ()
    nearest = max((day for day in dates if day <= on), default=dates[0])
    message = (
        f"NEEDS VERIFICATION: FY {fy}-{fy + 1} tax is modelled using "
        f"FY {nearest.year}-{nearest.year + 1} rules."
    )
    return nearest, (message,)


def _value(rules: RuleBook, key: str, on: date) -> Any:
    value = rules.get(key, on)
    if value is None:
        raise ValueError(f"Missing verified tax policy input: {key} on {on}")
    return value


def _d(rules: RuleBook, key: str, on: date) -> Decimal:
    return _money(_value(rules, key, on))


def credits_taxable_interest(asset: Asset) -> bool:
    return asset.capital_gains is None and (
        asset.kind in {"fd", "rd", "scss", "nsc"}
        or asset.tax_category in {"interest", "epf_interest"}
    ) and asset.kind not in {"epf", "ppf"}


def post_incremental_tax(income: TaxIncome, previous: TaxIncome, delta: float) -> tuple[TaxIncome, float]:
    """Retain an overpayment within the FY without treating it as liquid refund cash."""
    net_due = delta - previous.unsettled_tax_credit
    return replace(income, unsettled_tax_credit=max(0.0, -net_due)), max(0.0, net_due)


def nps_exit_receipt(income: TaxIncome, lump: float, wealth: float, fy: int, rules: RuleBook) -> TaxIncome:
    policy, _ = _policy_date(rules, fy)
    rate = float(_value(rules, "tax.nps_lump_exempt", policy))
    exempt = min(lump, wealth * rate)
    return replace(income, nps_lump_sum=income.nps_lump_sum + lump, nps_corpus=income.nps_corpus + wealth,
                   nps_exempt_for_receipts=(income.nps_exempt_for_receipts or 0.0) + exempt)


def sale_tax_item(
    asset: Asset, gain: float, gross: float, when: date, rules: RuleBook, warnings: set[str],
    *, lot_fraction: float = 1.0, scheduled_maturity: bool = False,
) -> tuple[str, float]:
    """Classify the same dated disposal in accumulation and retirement."""
    if asset.kind == "ppf":
        return "exempt_income", gross
    if credits_taxable_interest(asset):
        return "interest", max(0.0, gain)
    details = asset.capital_gains
    category = asset.tax_category
    if details is None and category not in {"equity", "debt", "other_gains"} and asset.kind != "real_estate":
        if category in {"interest", "epf_interest", "slab", "other", "salary", "pension", "annuity"}:
            return "slab_income", max(0.0, gain)
        return "exempt_income", gross

    policy, notices = _policy_date(rules, when.year - int(when.month < FINANCIAL_YEAR_START_MONTH))
    warnings.update(notices)
    acquired = asset.acquisition_date
    treatment = "other" if asset.kind == "real_estate" else details.treatment if details is not None else (
        "equity_stt" if category == "equity" else "specified_fund" if category == "debt" else "other"
    )
    if acquired is None:
        warnings.add(f"NEEDS VERIFICATION: {asset.id} acquisition date missing. Disposal is estimated as short term.")
    if details is None and treatment == "specified_fund":
        warnings.add(f"NEEDS VERIFICATION: {asset.id} debt classification assumes a specified mutual fund. Confirm its tax treatment.")
    cutoff = date.fromisoformat(_value(rules, "tax.debt_mf_new_rules_from", policy)) if treatment == "specified_fund" else None
    if cutoff is not None and (acquired is None or acquired >= cutoff):
        return "debt_fund_gains", gain
    if treatment == "market_linked_debenture" or (
        treatment == "unlisted_bond"
        and when >= date.fromisoformat(_value(rules, "tax.unlisted_bond_transfer_from", policy))
    ):
        return "other_short_gains", gain
    if treatment == "sovereign_gold_bond" and scheduled_maturity and acquired is not None:
        if details is not None and details.sgb_held_from_original_issue and rules.get(
            "tax.sgb_original_issue_maturity_exempt", policy,
        ):
            return "exempt_income", gross
        warnings.add(f"{asset.id}: SGB original-issue holding has not been established for this redemption.")

    equity = treatment == "equity_stt"
    listed = treatment == "listed_other" or (details is not None and details.listed_fund_units)
    holding_key = "tax.equity_ltcg_months" if equity else (
        "tax.listed_other_ltcg_months" if listed else "tax.unlisted_ltcg_months"
    )
    holding = int(_value(rules, holding_key, policy))
    long_term = acquired is not None and when > month_date(acquired, holding, keep_day=True)
    if equity and acquired is not None and long_term:
        grandfathered = date.fromisoformat(_value(rules, "tax.equity_grandfathered_acquisition_before", policy))
        if acquired < grandfathered:
            if details is None or details.grandfathering_fair_value is None or asset.cost_basis is None:
                warnings.add(f"NEEDS VERIFICATION: {asset.id} needs original cost and eligible January 2018 value.")
            else:
                original_cost = asset.cost_basis * lot_fraction
                reference_value = details.grandfathering_fair_value * lot_fraction
                gain -= max(0.0, min(reference_value, gross) - original_cost)
    if equity:
        return ("equity_long_gains" if long_term else "equity_short_gains"), gain
    return ("other_long_gains" if long_term else "other_short_gains"), gain


def property_sale(
    income: TaxIncome, asset: Asset, gross: float, net: float, basis: float, when: date,
    rules: RuleBook, warnings: set[str], *, resident: bool,
) -> TaxIncome:
    policy, notices = _policy_date(rules, when.year - int(when.month < FINANCIAL_YEAR_START_MONTH))
    warnings.update(notices)
    details = asset.property
    stamp = details.stamp_duty_value_at_sale if details is not None else None
    if stamp is None:
        warnings.add(f"NEEDS VERIFICATION: {asset.id} stamp duty value missing. Uses actual consideration for tax.")
    deemed = gross
    if stamp is not None and _money(stamp) > _money(gross) * _d(rules, "tax.property_stamp_consideration_multiplier", policy):
        deemed = stamp
    gain = net - basis + (deemed - gross)
    field, gain = sale_tax_item(asset, gain, deemed, when, rules, warnings)
    updated = replace(income, **{field: getattr(income, field) + gain})
    cutoff = date.fromisoformat(_value(rules, "tax.property_indexed_acquisition_before", policy))
    if resident and field == "other_long_gains" and asset.acquisition_date is not None and asset.acquisition_date < cutoff:
        if details is None or details.indexed_cost_at_sale is None or asset.cost_basis is None:
            warnings.add(f"NEEDS VERIFICATION: {asset.id} needs indexed and original cost for the resident property tax cap.")
        else:
            updated = replace(
                updated,
                property_comparison_sales=income.property_comparison_sales + 1,
                property_comparable_gain=income.property_comparable_gain + gain,
                property_indexed_gain=income.property_indexed_gain + net + (deemed - gross) - details.indexed_cost_at_sale,
            )
    return updated


def retirement_receipt(
    income: TaxIncome, asset: Asset, gross: float, when: date, rules: RuleBook,
    warnings: set[str], *, earlier_private_gratuity: float = 0.0, earlier_leave_exemption: float = 0.0,
) -> TaxIncome:
    if gross <= 0:
        return income
    if asset.kind == "gratuity":
        details = asset.gratuity
        if details is not None and details.government_service_exempt:
            return replace(income, gratuity=income.gratuity + gross,
                           gratuity_exempt=(income.gratuity_exempt or 0.0) + gross)
        cap = rules.get("gratuity.exemption_cap", when)
        if details is None or details.tax_exempt_amount is None or cap is None:
            warnings.add(f"NEEDS VERIFICATION: {asset.id} eligible gratuity exemption. Tax modeled on gross.")
            exempt = 0.0
        else:
            remaining = max(0.0, float(cap) - details.prior_exempt_gratuity - earlier_private_gratuity)
            exempt = min(gross, details.tax_exempt_amount, remaining)
        return replace(income, gratuity=income.gratuity + gross,
                       gratuity_exempt=(income.gratuity_exempt or 0.0) + exempt,
                       private_gratuity_exempt=income.private_gratuity_exempt + exempt)

    leave = asset.leave_encashment
    exempt = 0.0
    private_exempt = 0.0
    if leave is None:
        warnings.add(f"NEEDS VERIFICATION: {asset.id} leave encashment tax facts missing. Tax modeled on gross.")
    elif leave.retirement and leave.government_employee:
        exempt = gross
    elif leave.retirement:
        if leave.eligible_leave_salary is None or leave.average_monthly_salary is None:
            warnings.add(f"NEEDS VERIFICATION: {asset.id} needs qualifying leave salary and ten-month average. Tax modeled on gross.")
        else:
            policy, notices = _policy_date(rules, when.year - int(when.month < FINANCIAL_YEAR_START_MONTH))
            warnings.update(notices)
            cap = float(_value(rules, "tax.leave_encashment_cap", policy))
            months = float(_value(rules, "tax.leave_encashment_salary_months", policy))
            remaining = max(0.0, cap - leave.prior_exempt_amount - earlier_leave_exemption)
            private_exempt = min(gross, remaining, leave.eligible_leave_salary, leave.average_monthly_salary * months)
            exempt = private_exempt
    return replace(income, salary=income.salary + gross - exempt, exempt_income=income.exempt_income + exempt,
                   leave_encashment_exempt=income.leave_encashment_exempt + private_exempt)


def _load_policy(
    regime: TaxRegime, inputs: TaxInputs, rules: RuleBook, on: date,
    age: float, resident: bool,
) -> _Policy:
    slab_key = "tax.new.slabs"
    if regime == "old":
        band = "adult"
        if resident:
            if age >= float(_value(rules, "tax.super_senior_age", on)):
                band = "super_senior"
            elif age >= float(_value(rules, "tax.senior_age", on)):
                band = "senior"
            band = {
                "under_60": "adult", "60_to_79": "senior", "80_plus": "super_senior",
            }.get(inputs.age_category or "", band)
        slab_key = f"tax.old.slabs.{band}"
    slabs: Slabs = tuple(
        (None if upper is None else _money(upper), _money(rate))
        for upper, rate in _value(rules, slab_key, on)
    )
    return _Policy(
        slabs=slabs,
        short_rate=_d(rules, "tax.equity_stcg_rate", on),
        listed_long_rate=_d(rules, "tax.equity_ltcg_rate", on),
        listed_long_exempt=_d(rules, "tax.equity_ltcg_exemption", on),
        other_long_rate=_d(rules, "tax.other_ltcg_rate", on),
        rebate_cap=_d(rules, f"tax.{regime}.rebate_cap", on),
        rebate_threshold=_d(rules, f"tax.{regime}.rebate_threshold", on),
        rebate_relief=bool(_value(rules, f"tax.{regime}.rebate_marginal_relief", on)),
        surcharge=tuple(
            (_money(threshold), _money(rate))
            for threshold, rate in _value(rules, f"tax.{regime}.surcharge", on)
        ),
        gain_surcharge_cap=_d(rules, "tax.special_gain_surcharge_cap", on),
        cess=_d(rules, "tax.cess", on),
        round_to=_d(rules, "tax.round_to", on),
    )


def _offset(gains: list[Decimal], indices: tuple[int, ...], loss: Decimal) -> Decimal:
    for index in indices:
        used = min(gains[index], loss)
        gains[index] -= used
        loss -= used
    return loss


def _current_gains(income: TaxIncome) -> tuple[list[Decimal], Decimal, Decimal]:
    amounts = [
        _money(income.equity_short_gains),
        _money(income.other_short_gains) + _money(income.debt_fund_gains),
        _money(income.other_long_gains),
        _money(income.equity_long_gains),
    ]
    gains = [max(ZERO, amount) for amount in amounts]
    short_loss = sum((max(ZERO, -amount) for amount in amounts[:2]), ZERO)
    long_loss = sum((max(ZERO, -amount) for amount in amounts[2:]), ZERO)
    long_unused = _offset(gains, (2, 3), long_loss)
    short_unused = _offset(gains, (0, 1, 2, 3), short_loss)
    return gains, short_unused, long_unused


def with_capital_loss_history(
    income: TaxIncome, history: Mapping[tuple[Owner, int], TaxIncome], owner: Owner,
    fy: int, inputs: TaxInputs, rules: RuleBook,
) -> TaxIncome:
    opening = [loss for loss in inputs.opening_capital_losses if loss.owner == owner and loss.tax_year < fy]
    if not (opening or inputs.forecast_timely_loss_returns):
        return income
    current, _, _ = _current_gains(income)
    if not any(current):
        return income
    policy, _ = _policy_date(rules, fy)
    years = int(_value(rules, "tax.capital_loss_carry_forward_years", policy))
    prior_years = {
        year: prior for (taxpayer, year), prior in history.items() if taxpayer == owner and year < fy
    }
    pool = sorted((loss.tax_year, _money(loss.short_term), _money(loss.long_term)) for loss in opening)
    gains = current
    for year, item in sorted({**prior_years, fy: income}.items()):
        gains, short_unused, long_unused = _current_gains(item)
        # Use restricted old losses before losses that can shelter either term.
        eligible = [(origin, short, long) for origin, short, long in pool if 0 < year - origin <= years]
        remaining_long = [_offset(gains, (2, 3), long) for _, _, long in eligible]
        pool = [
            (origin, _offset(gains, (0, 1, 2, 3), short), long)
            for (origin, short, _), long in zip(eligible, remaining_long, strict=True)
        ] + [record for record in pool if record[0] >= year]
        if inputs.forecast_timely_loss_returns and (short_unused or long_unused):
            pool.append((year, short_unused, long_unused))
        pool.sort()
    return replace(income, equity_short_gains=float(gains[0]), other_short_gains=float(gains[1]),
                   debt_fund_gains=0.0, other_long_gains=float(gains[2]), equity_long_gains=float(gains[3]))


def _income_components(
    income: TaxIncome, inputs: TaxInputs, rules: RuleBook, on: date, regime: TaxRegime,
) -> tuple[_BaseIncome, tuple[str, ...]]:
    warnings = []
    salaried = max(ZERO, _money(income.salary) + _money(income.pension))
    standard = min(salaried, _d(rules, f"tax.{regime}.standard_deduction", on))
    ordinary = salaried - standard
    ordinary += sum(
        (_money(value) for value in (
            income.slab_income, inputs.other_income, income.epf_taxable_interest,
            income.annuity, income.interest,
        )),
        ZERO,
    )
    rental_net = _money(income.rent) * (ONE - _d(rules, "tax.rent_deduction", on)) - _money(income.rental_loan_interest)
    ordinary += max(ZERO, rental_net)
    if income.family_pension > 0:
        family_pension = _money(income.family_pension)
        deduction = min(
            family_pension / _d(rules, "tax.family_pension_deduction_divisor", on),
            _d(rules, f"tax.{regime}.family_pension_deduction_cap", on),
        )
        ordinary += family_pension - deduction
    nps_lump = _money(income.nps_lump_sum)
    if nps_lump > ZERO:
        nps_corpus = _money(income.nps_corpus)
        if nps_corpus <= ZERO:
            warnings.append(
                "NEEDS VERIFICATION: NPS exit wealth missing. The exit receipt is the model's "
                "base for the tax exemption; enter the full exit wealth."
            )
            nps_corpus = nps_lump
        nps_exempt = (_money(income.nps_exempt_for_receipts) if income.nps_exempt_for_receipts is not None
                      else _d(rules, "tax.nps_lump_exempt", on) * nps_corpus)
        ordinary += max(ZERO, nps_lump - nps_exempt)
    gratuity = _money(income.gratuity)
    if gratuity > ZERO:
        if income.gratuity_exempt is None:
            warnings.append(
                "NEEDS VERIFICATION: qualifying gratuity exemption missing. The model "
                "treats the receipt as fully taxable until an eligible exemption is entered."
            )
        ordinary += max(ZERO, gratuity - _money(income.gratuity_exempt or 0))
    short, other_short, other_long, listed_long = _current_gains(income)[0]
    taxable = _BaseIncome(
        ordinary + other_short, max(ZERO, _money(income.dividend_income)),
        short, listed_long, other_long,
    )
    if rental_net < ZERO:
        if regime == "old":
            loss = min(-rental_net, _d(rules, "tax.old.house_property_cross_head_loss_cap", on), taxable.total)
            taxable = _reduce_income(taxable, loss)
        warnings.append("NEEDS VERIFICATION: House-property loss carry-forward is excluded from this estimate.")
    if regime == "old":
        taxable = replace(taxable, ordinary=max(ZERO, taxable.ordinary - _money(inputs.deductions)))
    return taxable, tuple(warnings)


def _surcharge(
    income: _BaseIncome, policy: _Policy, resident: bool, ordinary: Decimal, capped: Decimal,
) -> tuple[Decimal, Decimal]:
    active = [(limit, rate) for limit, rate in policy.surcharge if income.total > limit]
    if not active:
        return ZERO, ZERO
    limit, rate = active[-1]
    nominal = ordinary * rate + capped * min(rate, policy.gain_surcharge_cap)
    previous_rate = active[-2][1] if len(active) > 1 else ZERO
    cutoff = _reduce_income(income, income.total - limit)
    cutoff_slab, *cutoff_capped_taxes = _tax_components(cutoff, policy, resident)
    cutoff_capped = sum(cutoff_capped_taxes, ZERO)
    cutoff_tax = (
        cutoff_slab * (ONE + previous_rate)
        + cutoff_capped * (ONE + min(previous_rate, policy.gain_surcharge_cap))
    )
    relief = max(ZERO, ordinary + capped + nominal - (cutoff_tax + income.total - limit))
    return nominal, min(nominal, relief)


def _compute_regime(
    income: TaxIncome, inputs: TaxInputs, rules: RuleBook, fy: int, on: date,
    age: float, resident: bool, regime: TaxRegime, round_tax: bool,
    base_warnings: tuple[str, ...],
) -> TaxResult:
    policy = _load_policy(regime, inputs, rules, on, age, resident)
    taxable, warnings = _income_components(income, inputs, rules, on, regime)
    if round_tax:
        delta = _rounded(taxable.total, policy.round_to) - taxable.total
        taxable = (
            replace(taxable, ordinary=taxable.ordinary + delta)
            if delta >= ZERO else _reduce_income(taxable, -delta)
        )
    slab, dividends, short, listed_long, other_long = _tax_components(taxable, policy, resident)
    if income.property_comparison_sales and resident:
        property_gain = _money(income.property_comparable_gain)
        if (income.property_comparison_sales == 1 and taxable.other_long == property_gain
                and taxable.short == ZERO and taxable.listed_long == ZERO
                and taxable.total <= policy.surcharge[0][0]):
            unused_allowance = max(ZERO, property_gain - other_long / policy.other_long_rate)
            old_gain = max(ZERO, _money(income.property_indexed_gain) - unused_allowance)
            other_long = min(other_long, old_gain * _d(rules, "tax.property_indexed_comparison_rate", on))
        else:
            warnings += ("NEEDS VERIFICATION: indexed property comparison needs review with mixed gains, losses or surcharge.",)
    tax = slab + dividends + short + listed_long + other_long
    rebate = ZERO
    if resident:
        eligible = slab + dividends if regime == "new" else tax - listed_long
        if taxable.total <= policy.rebate_threshold:
            rebate = min(policy.rebate_cap, eligible)
        elif policy.rebate_relief:
            rebate = min(eligible, max(ZERO, tax - (taxable.total - policy.rebate_threshold)))
    surcharge, surcharge_relief = _surcharge(
        taxable, policy, resident, slab, dividends + short + listed_long + other_long,
    )
    before_cess = tax - rebate + surcharge - surcharge_relief
    cess = before_cess * policy.cess
    total = before_cess + cess
    rounded = _rounded(total, policy.round_to) if round_tax else total
    breakdown = {
        "slab": float(slab), "dividends": float(dividends), "equity_short": float(short),
        "equity_long": float(listed_long), "other_long": float(other_long),
        "rebate": -float(rebate), "surcharge": float(surcharge),
        "surcharge_marginal_relief": -float(surcharge_relief), "cess": float(cess),
        "rounding": float(rounded - total),
    }
    return TaxResult(
        total=float(rounded), breakdown=breakdown, warnings=base_warnings + warnings,
        regime=regime, effective_rate=float(rounded / taxable.total) if taxable.total else 0.0,
        fiscal_year=fy, effective_fiscal_year=on.year, taxable_income=float(taxable.total),
    )


def compute_tax(
    income: TaxIncome, inputs: TaxInputs, rules: RuleBook, fy: int, age: float,
    resident: bool = True, *, round_tax: bool = True,
) -> TaxResult:
    """Compute a financial year's tax, using only covered rules for that person."""
    effective_on, warnings = _policy_date(rules, fy)
    if inputs.tds_awareness:
        warnings += ("TDS awareness: reconcile withholding credits when filing.",)
    if inputs.state:
        warnings += ("NEEDS VERIFICATION: state-specific levies are outside this forecast.",)
    if inputs.regime == "compare":
        old = _compute_regime(income, inputs, rules, fy, effective_on, age, resident,
                              "old", round_tax, warnings)
        new = _compute_regime(income, inputs, rules, fy, effective_on, age, resident,
                              "new", round_tax, warnings)
        selected = new if new.total <= old.total else old
        return replace(selected, old_total=old.total, new_total=new.total)
    return _compute_regime(income, inputs, rules, fy, effective_on, age, resident,
                           inputs.regime, round_tax, warnings)


def withdrawal_tax(
    base_income: TaxIncome, income_withdrawals: TaxIncome, gross_withdrawals: float,
    inputs: TaxInputs, rules: RuleBook, fy: int, age: float, resident: bool = True,
    *, round_tax: bool = True,
) -> TaxResult:
    """Compare two complete FY income totals, before and after withdrawals."""
    base = compute_tax(base_income, inputs, rules, fy, age, resident, round_tax=round_tax)
    combined = compute_tax(income_withdrawals, inputs, rules, fy, age, resident, round_tax=round_tax)
    incremental = combined.total - base.total
    return replace(combined, on_withdrawals=incremental,
                   effective_withdrawal_rate=incremental / gross_withdrawals
                   if gross_withdrawals > 0 else 0.0)
