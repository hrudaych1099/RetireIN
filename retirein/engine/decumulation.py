"""Retirement cash ledger on the plan's nominal monthly grid."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np
from numpy.typing import NDArray

from .accumulation import (
    AccumulationResult,
    advance_loan,
    annual_return,
    gratuity_amount,
    gratuity_month,
    loan_prepayment,
    maturity_month,
    rental_annual_value,
    rental_income,
)
from .annuity import annuity_income
from .emergency import (
    AccountState,
    WithdrawalContext,
    WithdrawalLine,
    emergency_amount,
    event_months,
    insurance_offset,
    withdraw,
)
from .expenses import (
    ExpenseSchedule,
    _financial_year_end_month,
    financial_year,
    monthly_rate,
)
from .rules_loader import FINANCIAL_YEAR_END_MONTH, RuleBook
from .schemas import Asset, Emergency, Loan, Owner, Plan
from .strategies import StrategyState, make_strategy
from .tax import (
    TaxIncome,
    TaxResult,
    compute_tax,
    credits_taxable_interest,
    nps_exit_receipt,
    post_incremental_tax,
    property_sale,
    retirement_receipt,
    sale_tax_item,
    with_capital_loss_history,
)

Array = NDArray[np.float64]


@dataclass(frozen=True)
class AuditEvent:
    month: int
    kind: str
    name: str
    gross: float
    net: float
    lines: tuple[WithdrawalLine, ...] = ()
    insurance_offset: float = 0.0
    shortfall: float = 0.0


@dataclass(frozen=True)
class DecumulationResult:
    balances: Array
    withdrawals: Array
    net_withdrawals: Array
    income: Array
    expenses: Array
    shortfalls: Array
    essential_shortfalls: Array
    tax_by_fy: dict[tuple[Owner, int], TaxResult]
    audit: tuple[AuditEvent, ...]
    success: bool
    depletion_age: float | None
    warnings: tuple[str, ...]
    real_balances: Array = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    income_net: Array = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    taxes: Array = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    account_balances: dict[str, Array] = field(default_factory=dict)
    loan_balances: Array = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    income_components: dict[str, Array] = field(default_factory=dict)


def _person_age(plan: Plan, owner: Owner, month: int) -> float:
    spouse = plan.profile.spouse
    if owner == "spouse" and spouse is not None:
        return spouse.age + month / 12
    return plan.age_at_month(month)


def _alive(plan: Plan, owner: Owner, month: int) -> bool:
    spouse = plan.profile.spouse
    if owner == "spouse" and spouse is not None:
        return spouse.death_age is None or _person_age(plan, owner, month) < spouse.death_age
    return plan.profile.death_age is None or plan.age_at_month(month) < plan.profile.death_age


def _add_income(current: TaxIncome, field_name: str, amount: float) -> TaxIncome:
    return replace(current, **{field_name: getattr(current, field_name) + amount})


def _rule_float(rules: RuleBook, key: str, plan: Plan, month: int, warnings: set[str]) -> float | None:
    value = rules.get(key, plan.date_at_month(month))
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    warning = rules.lookup_warning(key, plan.date_at_month(month))
    if warning:
        warnings.add(warning)
    return None


def _owner_retirement_month(plan: Plan, owner: Owner) -> int:
    spouse = plan.profile.spouse
    return plan.retirement_month if owner == "primary" or spouse is None else max(
        plan.retirement_month, round((spouse.retirement_age - spouse.age) * 12),
    )


def _nps_annuity_share(
    account: AccountState, plan: Plan, rules: RuleBook, month: int, warnings: set[str],
) -> float | None:
    asset = account.asset
    nps = asset.nps
    if nps is None:
        warnings.add(f"NEEDS VERIFICATION: {asset.id} NPS sector and exit facts required.")
        return None
    if nps.exit_route == "defer":
        return None
    normal_age = _rule_float(rules, "nps.normal_age", plan, month, warnings)
    if normal_age is None:
        return None
    age = _person_age(plan, asset.owner, month)
    if nps.exit_route is not None:
        normal = nps.exit_route == "normal"
    elif nps.government:
        warnings.add(f"NEEDS VERIFICATION: {asset.id} enter the confirmed government NPS exit route.")
        return None
    elif age >= normal_age or (nps.pensionable_exit_age is not None and age >= nps.pensionable_exit_age):
        normal = True
    elif nps.all_citizen is True and nps.opening_date is not None:
        minimum_years = _rule_float(rules, "nps.normal_subscription_years", plan, month, warnings)
        if minimum_years is None:
            return None
        normal = month - plan.month_at_date(nps.opening_date) >= minimum_years * 12
    else:
        warnings.add(f"NEEDS VERIFICATION: {asset.id} confirm the NPS exit route before age {normal_age:g}.")
        return None
    suffix = "gov" if nps.government else "nongov"
    minimum = _rule_float(rules, f"nps.normal_annuity_{suffix}" if normal else "nps.early_annuity",
                          plan, month, warnings)
    threshold_key = "nps.normal_full_exit_threshold" if normal else "nps.early_full_exit_threshold"
    if normal and not nps.government and nps.opening_date is not None:
        opening_month = plan.month_at_date(nps.opening_date)
        if _person_age(plan, asset.owner, opening_month) >= normal_age:
            threshold_key = "nps.late_joiner_full_exit_threshold"
    threshold = _rule_float(rules, threshold_key, plan, month, warnings)
    if minimum is None or threshold is None:
        return None
    requested = plan.strategy.annuitization_pct
    if account.balance <= threshold and requested in {None, 0.0}:
        return 0.0
    if requested is not None and requested < minimum:
        warnings.add(f"{asset.id}: increased the requested NPS annuity share to the applicable minimum.")
    return max(minimum, requested or 0.0)


def decumulate(
    plan: Plan, rules: RuleBook, accumulation: AccumulationResult,
    expenses: ExpenseSchedule, annual_returns: Array | None = None, *, apply_tax: bool = True,
) -> DecumulationResult:
    """Project stocks and auditable net cash flows from retirement through the horizon."""
    start = plan.retirement_month
    count = plan.horizon_month - start + 1
    if annual_returns is not None and (annual_returns.shape[0] <= plan.horizon_month or annual_returns.ndim not in (1, 2)):
        raise ValueError("Returns override must cover every plan month")
    accounts = [replace(account, ppf_balance_history=dict(account.ppf_balance_history), withdrawals_by_fy=dict(account.withdrawals_by_fy)) for account in accumulation.accounts]
    original_corpus = sum(account.balance + account.accrued_interest for account in accounts)
    reserve_id = "_retirement_cash"
    while any(account.asset.id == reserve_id for account in accounts):
        reserve_id += "_"
    reserve = AccountState(Asset(id=reserve_id, kind="cash", asset_class="cash",
                                 tax_category="interest"), 0.0, 0.0, settled=True)
    accounts.append(reserve)
    bucket_debt: AccountState | None = None
    if plan.strategy.kind == "bucket":
        bucket_id = "_retirement_debt"
        while any(account.asset.id == bucket_id for account in accounts):
            bucket_id += "_"
        bucket_debt = AccountState(Asset(id=bucket_id, kind="mutual_fund", asset_class="debt",
                                         tax_category="exempt", expected_return=plan.macro.debt_return), 0.0, 0.0)
        accounts.append(bucket_debt)
    balances = np.zeros(count + 1, dtype=np.float64)
    gross = np.zeros(count, dtype=np.float64)
    net = np.zeros(count, dtype=np.float64)
    income = np.zeros(count, dtype=np.float64)
    income_net = np.zeros(count, dtype=np.float64)
    income_components = {
        category: np.zeros(count, dtype=np.float64)
        for category in ("pension", "annuity", "rent", "earnings", "other")
    }
    outlay = np.zeros(count, dtype=np.float64)
    shortfalls = np.zeros(count, dtype=np.float64)
    essential_shortfalls = np.zeros(count, dtype=np.float64)
    taxes = np.zeros(count, dtype=np.float64)
    loan_balances = np.zeros(count + 1, dtype=np.float64)
    account_balances = {a.asset.id: np.zeros(count + 1, dtype=np.float64) for a in accounts}
    warnings = set(accumulation.warnings)
    if plan.strategy.rebalance_tax and plan.glide_path:
        warnings.add("NEEDS VERIFICATION: glide-path fund rebalancing is modeled as blended returns. Its transaction tax is unavailable.")
    audit: list[AuditEvent] = []
    tax_income: dict[tuple[Owner, int], TaxIncome] = dict(accumulation.tax_income_by_fy)
    tax_paid: dict[tuple[Owner, int], float] = dict(accumulation.tax_paid_by_fy)
    tax_by_fy: dict[tuple[Owner, int], TaxResult] = {}
    withdrawal_gross: dict[tuple[Owner, int], float] = {}
    withdrawal_tax: dict[tuple[Owner, int], float] = {}
    strategy = make_strategy(plan.strategy)
    bucket_anchor = original_corpus
    bucket_high_water = original_corpus
    year_growth_factor = 1.0
    previous_year_return: float | None = None
    scheduled_events: dict[int, list[Emergency]] = {month: [] for month in range(start, plan.horizon_month + 1)}
    for event in plan.emergencies:
        for month in event_months(plan, event):
            if month >= start:
                scheduled_events[month].append(event)
    claim_used: dict[int, float] = {}
    for record in accumulation.events:
        claim_fy = financial_year(plan.date_at_month(record.month))
        claim_used[claim_fy] = claim_used.get(claim_fy, 0.0) + record.insurance_offset
    loans = list(accumulation.loans)
    facilities = [replace(facility) for facility in accumulation.borrowing_facilities]
    annuities: list[tuple[Owner, float, int, float, float, str, float]] = []
    incomes = [*plan.incomes, *accumulation.eps_pensions]
    for account in accounts:
        asset = account.asset
        details = asset.annuity
        if details is None:
            continue
        began = start if details.start_age is None else round(
            (details.start_age - _person_age(plan, asset.owner, 0)) * 12,
        )
        purchase = details.monthly_amount * 12 if details.monthly_amount is not None else asset.current_balance
        rate = 1.0 if details.monthly_amount is not None else details.annual_rate
        annuities.append((asset.owner, purchase, began, rate, details.escalation,
                          details.annuity_type, details.survivor_ratio))

    def tax_result(owner: Owner, month: int, income_data: TaxIncome) -> TaxResult:
        fy = financial_year(plan.date_at_month(month))
        age = _person_age(plan, owner, plan.month_at_date(_financial_year_end_month(fy)))
        tax_inputs = plan.tax if owner == "primary" else plan.tax.model_copy(update={
            "other_income": plan.tax.spouse_other_income,
            "deductions": plan.tax.spouse_deductions,
            "age_category": None,
        })
        adjusted = with_capital_loss_history(income_data, tax_income, owner, fy, tax_inputs, rules)
        return compute_tax(adjusted, tax_inputs, rules, fy, age, plan.profile.resident_status == "resident", round_tax=False)

    def commit_tax(owner: Owner, month: int, after: TaxIncome) -> float:
        if not apply_tax:
            return 0.0
        key = owner, financial_year(plan.date_at_month(month))
        before = tax_income.get(key, TaxIncome())
        if after == before:
            return 0.0
        delta = tax_result(owner, month, after).total - tax_result(owner, month, before).total
        after, increment = post_incremental_tax(after, before, delta)
        tax_income[key] = after
        tax_paid[key] = tax_paid.get(key, 0.0) + increment
        return increment

    def add_tax_income(owner: Owner, month: int, field_name: str, amount: float) -> float:
        if not amount or not apply_tax:
            return 0.0
        key = owner, financial_year(plan.date_at_month(month))
        before = tax_income.get(key, TaxIncome())
        after = _add_income(before, field_name, amount)
        return commit_tax(owner, month, after)

    def sale_item(
        account: AccountState, month: int, gain: float, gross: float, *, maturity: bool = False,
    ) -> tuple[str, float]:
        asset = account.asset
        maturity_date = asset.maturity.date if maturity and asset.maturity is not None else None
        when = maturity_date or plan.date_at_month(month)
        fraction = account.remaining_opening_lot
        if not maturity:
            fraction *= gross / account.balance
        return sale_tax_item(asset, gain, gross, when, rules, warnings,
                             lot_fraction=fraction, scheduled_maturity=maturity_date is not None)

    def draw(
        target: float, month: int, event: Emergency | None = None,
        ordered_sources: list[str] | None = None,
    ) -> tuple[float, float, tuple[WithdrawalLine, ...]]:
        if target <= 1e-8:
            return 0.0, 0.0, ()
        by_id = {account.asset.id: account for account in accounts}

        def quote(asset: Asset, amount: float, gain: float) -> float:
            if not apply_tax:
                return 0.0
            field_name, taxable = sale_item(by_id[asset.id], month, gain, amount)
            if field_name == "exempt_income" or taxable <= 0:
                return 0.0
            owner = asset.owner
            key = owner, financial_year(plan.date_at_month(month))
            previous = tax_income.get(key, TaxIncome())
            update = _add_income(previous, field_name, taxable)
            delta = tax_result(owner, month, update).total - tax_result(owner, month, previous).total
            return max(0.0, delta - previous.unsettled_tax_credit)
        def commit(asset: Asset, amount: float, gain: float) -> None:
            key = asset.owner, financial_year(plan.date_at_month(month))
            withdrawal_gross[key] = withdrawal_gross.get(key, 0.0) + amount
            if not apply_tax:
                return
            field_name, taxable = sale_item(by_id[asset.id], month, gain, amount)
            if field_name != "exempt_income":
                paid = add_tax_income(asset.owner, month, field_name, taxable)
                withdrawal_tax[key] = withdrawal_tax.get(key, 0.0) + paid
        context = WithdrawalContext(plan, rules, month, event=event, tax_quote=quote, tax_commit=commit,
                                    ordered_sources=ordered_sources, borrowing_facilities=facilities)
        result = withdraw(accounts, target, context)
        warnings.update(result.warnings)
        loans.extend(result.borrowing)
        return result.net, result.shortfall, result.audit

    def refill_buckets(month: int, t: int, net_need: float) -> None:
        nonlocal bucket_anchor, bucket_high_water
        if bucket_debt is None or t % 12:
            return
        total = sum(a.balance + a.accrued_interest for a in accounts)
        rule = plan.strategy.bucket_refill_rule
        allowed = (
            t == 0 or rule == "annual"
            or (rule == "high_water_mark" and total >= bucket_high_water)
            or (rule == "threshold" and total >= bucket_anchor * (1 + plan.strategy.bucket_refill_threshold))
        )
        if not allowed:
            return
        cash_accounts = [a for a in accounts if a.asset.kind in {"cash", "emergency_fund"}]
        debt_accounts = [a for a in accounts if a is bucket_debt or a.asset.asset_class == "debt"]
        growth_sources = [
            a for a in accounts if a not in cash_accounts and a not in debt_accounts
            and a.asset.kind not in {"eps", "annuity", "gratuity", "nps", "ppf", "epf"}
        ]
        cash_target = max(0.0, net_need * 12 * plan.strategy.bucket_cash_years)
        cash_gap = max(0.0, cash_target - sum(a.balance for a in cash_accounts))
        if cash_gap:
            paid, _, lines = draw(cash_gap, month, ordered_sources=[a.asset.id for a in [*debt_accounts, *growth_sources]])
            reserve.balance += paid
            reserve.cost_basis += paid
            taxes[t] += sum(line.tax for line in lines)
            if lines:
                audit.append(AuditEvent(month, "bucket_cash_refill", "cash", sum(line.gross for line in lines), paid, lines))
        debt_target = max(0.0, net_need * 12 * plan.strategy.bucket_debt_years)
        debt_gap = max(0.0, debt_target - sum(a.balance for a in debt_accounts))
        if debt_gap:
            paid, _, lines = draw(debt_gap, month, ordered_sources=[a.asset.id for a in growth_sources])
            bucket_debt.balance += paid
            bucket_debt.cost_basis += paid
            taxes[t] += sum(line.tax for line in lines)
            if lines:
                audit.append(AuditEvent(month, "bucket_debt_refill", "debt", sum(line.gross for line in lines), paid, lines))
        bucket_anchor = sum(a.balance + a.accrued_interest for a in accounts)
        bucket_high_water = max(bucket_high_water, bucket_anchor)

    def settle_asset(account: AccountState, month: int, amount: float) -> None:
        account.balance = 0.0
        account.cost_basis = 0.0
        account.settled = True
        reserve.balance += amount
        reserve.cost_basis += amount
        audit.append(AuditEvent(month, "transfer", account.asset.id, amount, amount))

    def settle_schemes(account: AccountState, month: int) -> float:
        asset = account.asset
        if account.settled or account.balance <= 0 or month != _owner_retirement_month(plan, asset.owner):
            return 0.0
        if asset.kind == "nps" and (asset.nps is None or asset.nps.tier == 1):
            share = _nps_annuity_share(account, plan, rules, month, warnings)
            if share is None:
                return 0.0
            wealth = account.balance
            purchase = wealth * share
            lump = wealth - purchase
            if purchase:
                began = month if plan.strategy.annuity_start_age is None else max(
                    month, plan.month_at_age(plan.strategy.annuity_start_age),
                )
                annuities.append((asset.owner, purchase, began, plan.strategy.annuity_rate,
                                  plan.strategy.annuity_escalation, plan.strategy.annuity_type,
                                  plan.strategy.annuity_survivor_ratio))
                audit.append(AuditEvent(month, "nps_annuity_purchase", asset.id, purchase, 0))
            settle_asset(account, month, lump)
            audit.append(AuditEvent(month, "nps_exit", asset.id, lump, lump))
            fy = financial_year(plan.date_at_month(month))
            prior = tax_income.get((asset.owner, fy), TaxIncome())
            return commit_tax(asset.owner, month, nps_exit_receipt(prior, lump, wealth, fy, rules)) if apply_tax else 0.0
        if asset.kind == "epf" and maturity_month(plan, asset) is None:
            service = asset.epf.service_years if asset.epf is not None else None
            if service is None and asset.epf is not None and asset.epf.employment_start_date is not None:
                service = -plan.month_at_date(asset.epf.employment_start_date) / 12
            if service is not None and asset.owner == "primary":
                service += float(np.count_nonzero(accumulation.salary)) / 12
            minimum = _rule_float(rules, "epf.final_settlement_service_exemption", plan, month, warnings)
            age_limit = _rule_float(rules, "epf.final_settlement_retirement_age", plan, month, warnings)
            if age_limit is None or _person_age(plan, asset.owner, month) < age_limit:
                warnings.add(f"NEEDS VERIFICATION: {asset.id} early EPF settlement eligibility.")
            elif service is None or minimum is None or service < minimum:
                warnings.add(f"NEEDS VERIFICATION: {asset.id} EPF service eligibility and exit tax treatment.")
            else:
                charge = add_tax_income(asset.owner, month, "epf_taxable_interest",
                                        account.taxable_accrued_interest)
                settle_asset(account, month, account.balance + account.accrued_interest)
                account.accrued_interest = 0.0
                account.taxable_accrued_interest = 0.0
                return charge
        return 0.0

    def grow_accounts(month: int) -> float:
        nonlocal year_growth_factor
        when = plan.date_at_month(month)
        fy = financial_year(when)
        invested_open = sum(a.balance + a.accrued_interest for a in accounts if a.asset.kind not in {"eps", "annuity", "gratuity"})
        growth_total = 0.0
        interest_tax = 0.0
        for account in accounts:
            if account.balance <= 0 or account.asset.kind in {"eps", "annuity", "gratuity"}:
                continue
            annual = annual_return(plan, account.asset, month, rules, annual_returns, warnings)
            if account.asset.kind in {"epf", "ppf"} and not account.settled:
                timing_rule = "epf.interest_first_month_after_contribution" if account.asset.kind == "epf" else "ppf.interest_cutoff_day"
                if rules.get(timing_rule, when) is None:
                    warning = rules.lookup_warning(timing_rule, when)
                    if warning:
                        warnings.add(warning)
                    continue
                earned = account.balance * annual / 12
                account.accrued_interest += earned
                growth_total += earned
                if account.asset.kind == "epf":
                    account.taxable_accrued_interest += account.taxable_balance * annual / 12
                if when.month == FINANCIAL_YEAR_END_MONTH:
                    account.balance += account.accrued_interest
                    account.accrued_interest = 0.0
                    if account.asset.kind == "epf":
                        taxable = account.taxable_accrued_interest
                        account.taxable_balance += taxable
                        account.taxable_accrued_interest = 0.0
                        interest_tax += add_tax_income(account.asset.owner, month, "epf_taxable_interest", taxable)
                    else:
                        account.ppf_balance_history[fy] = account.balance
                continue
            growth = account.balance * monthly_rate(annual)
            account.balance += growth
            growth_total += growth
            if growth > 0 and credits_taxable_interest(account.asset):
                interest_tax += add_tax_income(account.asset.owner, month, "interest", growth)
                account.cost_basis += growth
        if invested_open > 1e-8:
            year_growth_factor *= 1 + growth_total / invested_open
        return interest_tax

    for t in range(count):
        month = start + t
        fy = financial_year(plan.date_at_month(month))
        exit_tax_due = 0.0
        if t and t % 12 == 0:
            previous_year_return = year_growth_factor - 1
            year_growth_factor = 1.0
        exit_tax_due += sum(settle_schemes(account, month) for account in accounts)
        if t == 0 and plan.strategy.annuitization_pct:
            liquid = [
                a for a in accounts if a is not reserve and a.asset.kind in {"cash", "mutual_fund", "equity", "gold", "other"}
                and a.asset.owner == "primary" and a.asset.liquidity == "liquid" and a.balance > 0
                and (a.asset.available_age is None or plan.age_at_month(month) >= a.asset.available_age)
                and ((matures := maturity_month(plan, a.asset)) is None or matures <= month)
            ]
            gross_budget = sum(a.balance for a in liquid) * plan.strategy.annuitization_pct
            remaining = gross_budget
            purchase = 0.0
            for account in liquid:
                taken = min(account.balance, remaining)
                if taken:
                    load = taken * account.asset.exit_load_rate
                    gain = taken * (1 - account.cost_basis / account.balance) - load
                    field_name, taxable = sale_item(account, month, gain, taken)
                    tax = add_tax_income(account.asset.owner, month, field_name, taxable)
                    taxes[t] += tax
                    purchase += taken - load - taken * account.asset.penalty_rate - tax
                    account.cost_basis *= (account.balance - taken) / account.balance
                    account.remaining_opening_lot *= (account.balance - taken) / account.balance
                    account.balance -= taken
                    remaining -= taken
            if purchase > 0:
                began = month if plan.strategy.annuity_start_age is None else max(
                    month, plan.month_at_age(plan.strategy.annuity_start_age),
                )
                annuities.append(("primary", purchase, began, plan.strategy.annuity_rate,
                                  plan.strategy.annuity_escalation, plan.strategy.annuity_type,
                                  plan.strategy.annuity_survivor_ratio))
                audit.append(AuditEvent(month, "annuity_purchase", "strategy", gross_budget - remaining, purchase))
        for account in accounts:
            if account is reserve or account.settled:
                continue
            asset = account.asset
            gratuity_due = asset.kind == "gratuity" and gratuity_month(plan, asset) == month
            leave_due = asset.kind == "leave_encashment" and maturity_month(plan, asset) == month
            if gratuity_due or leave_due:
                stated = asset.maturity.proceeds if asset.maturity is not None else None
                proceeds = gratuity_amount(plan, asset, rules, month, warnings) if gratuity_due else (
                    account.balance if stated is None else stated
                )
                if apply_tax:
                    prior = tax_income.get((asset.owner, fy), TaxIncome())
                    previous = [item for (owner, _), item in tax_income.items() if owner == asset.owner]
                    update = retirement_receipt(
                        prior, asset, proceeds, plan.date_at_month(month), rules, warnings,
                        earlier_private_gratuity=sum(item.private_gratuity_exempt for item in previous),
                        earlier_leave_exemption=sum(item.leave_encashment_exempt for item in previous),
                    )
                    exit_tax_due += commit_tax(asset.owner, month, update)
                settle_asset(account, month, proceeds)
            elif asset.kind == "epf" and maturity_month(plan, asset) == month:
                stated = asset.maturity.proceeds if asset.maturity is not None else None
                net_settlement = asset.epf.confirmed_net_settlement if asset.epf is not None else None
                if stated is None or net_settlement is None:
                    warnings.add(f"NEEDS VERIFICATION: {asset.id} dated EPF settlement requires confirmed proceeds net of tax.")
                    continue
                actual = net_settlement if apply_tax else stated
                taxes[t] += stated - actual
                settle_asset(account, month, actual)
                account.accrued_interest = 0.0
                account.taxable_accrued_interest = 0.0
            elif asset.kind != "nps" and maturity_month(plan, asset) == month:
                cost = account.balance * asset.property.sale_cost_rate if asset.property is not None else 0
                stated = asset.maturity.proceeds if asset.maturity is not None else None
                proceeds = max(0.0, account.balance - cost) if stated is None else stated
                if apply_tax and asset.kind == "real_estate":
                    when = asset.maturity.date if asset.maturity is not None and asset.maturity.date else plan.date_at_month(month)
                    prior = tax_income.get((asset.owner, fy), TaxIncome())
                    gross_sale = account.balance if stated is None else proceeds
                    sale = property_sale(prior, asset, gross_sale, proceeds, account.cost_basis, when, rules, warnings,
                                         resident=plan.profile.resident_status == "resident")
                    exit_tax_due += commit_tax(asset.owner, month, sale)
                elif apply_tax:
                    field_name, taxable = sale_item(account, month, proceeds - account.cost_basis, proceeds, maturity=True)
                    if field_name != "exempt_income":
                        exit_tax_due += add_tax_income(asset.owner, month, field_name, taxable)
                if cost:
                    audit.append(AuditEvent(month, "property_sale_cost", asset.id, cost, proceeds))
                settle_asset(account, month, proceeds)
        for entry in incomes:
            age = plan.age_at_month(month)
            if entry.start_age is not None and age < entry.start_age:
                continue
            if entry.end_age is not None and age >= entry.end_age:
                continue
            owner_alive = _alive(plan, entry.owner, month)
            amount = entry.monthly_amount * (1 + entry.growth_rate) ** (month / 12)
            recipient = entry.owner
            if not owner_alive:
                recipient = "spouse" if entry.owner == "primary" else "primary"
                if plan.profile.spouse is None or not _alive(plan, recipient, month):
                    continue
                amount *= entry.survivor_ratio
            if amount <= 0:
                continue
            income[t] += amount
            category = "pension" if entry.kind in {"eps", "ops", "ups", "pension"} else "annuity" if entry.kind == "annuity" else "rent" if entry.kind == "rent" else "slab_income"
            if entry.kind == "family_pension":
                category = "family_pension"
            tax = 0.0 if entry.tax_category == "exempt" else add_tax_income(recipient, month, category, amount)
            income_net[t] += amount - tax
            label = "pension" if category == "family_pension" else category
            if label not in income_components:
                label = "earnings" if entry.kind == "part_time" else "other"
            income_components[label][t] += amount - tax
            taxes[t] += tax
        for owner, purchase, began, rate, escalation, kind, survivor_ratio in annuities:
            if month < began:
                continue
            amount = annuity_income(purchase, rate, month - began, escalation)
            if not _alive(plan, owner, month):
                owner = "spouse" if owner == "primary" else "primary"
                amount *= survivor_ratio if (
                    kind == "joint_life" and plan.profile.spouse is not None and _alive(plan, owner, month)
                ) else 0.0
            if amount:
                income[t] += amount
                tax = add_tax_income(owner, month, "annuity", amount)
                income_net[t] += amount - tax
                income_components["annuity"][t] += amount - tax
                taxes[t] += tax
        spouse = plan.profile.spouse
        if spouse is not None and _person_age(plan, "spouse", month) < spouse.retirement_age and (
            _alive(plan, "spouse", month)
        ):
            pay = spouse.income / 12
            tax = add_tax_income("spouse", month, "salary", pay)
            income[t] += pay
            income_net[t] += pay - tax
            income_components["earnings"][t] += pay - tax
            taxes[t] += tax
        for account in accounts:
            asset = account.asset
            rental = asset.property
            if rental is not None and not rental.self_occupied and account.balance > 0 and _alive(plan, asset.owner, month):
                rent = rental_income(asset, month)
                income[t] += rent
                prior = tax_income.get((asset.owner, fy), TaxIncome())
                tax = commit_tax(asset.owner, month, replace(
                    prior,
                    rent=prior.rent + rental_annual_value(asset, month),
                    rental_loan_interest=prior.rental_loan_interest + rental.annual_deductible_loan_interest / 12,
                ))
                income_net[t] += rent - tax
                income_components["rent"][t] += rent - tax
                taxes[t] += tax
        if plan.tax.other_income:
            amount = plan.tax.other_income / 12
            tax = tax_result("primary", month, TaxIncome()).total / 12 if apply_tax else 0.0
            income[t] += amount
            income_net[t] += amount - tax
            income_components["other"][t] += amount - tax
            taxes[t] += tax
        if plan.profile.spouse is not None and plan.tax.spouse_other_income:
            amount = plan.tax.spouse_other_income / 12
            tax = tax_result("spouse", month, TaxIncome()).total / 12 if apply_tax else 0.0
            income[t] += amount
            income_net[t] += amount - tax
            income_components["other"][t] += amount - tax
            taxes[t] += tax
        base_expense = float(expenses.total[month])
        essential = float(expenses.essential[month])
        loan_due = 0.0
        next_loans: list[Loan] = []
        for loan in loans:
            if loan.outstanding <= 0:
                continue
            result = advance_loan(loan, loan.outstanding, loan.remaining_tenure, loan_prepayment(plan, loan, month))
            loan_due += result.payment
            if result.balance > 1e-8:
                next_loans.append(loan.model_copy(update={"outstanding": result.balance, "remaining_tenure": result.months_left}))
        loans = next_loans
        base_expense += loan_due
        essential += loan_due
        base_expense += exit_tax_due
        essential += exit_tax_due
        taxes[t] += exit_tax_due
        if plan.withdrawal_timing == "end":
            interest_tax = grow_accounts(month)
            taxes[t] += interest_tax
            base_expense += interest_tax
            essential += interest_tax
        refill_buckets(month, t, max(0.0, base_expense - income_net[t]))
        for event in scheduled_events[month]:
            amount = emergency_amount(plan, event, month)
            covered = insurance_offset(plan.insurance, event, amount, claim_used.get(fy, 0.0))
            claim_used[fy] = claim_used.get(fy, 0.0) + covered
            needed = max(0.0, amount - covered)
            paid, missing, lines = draw(needed, month, event)
            gross[t] += sum(line.gross for line in lines)
            net[t] += paid
            taxes[t] += sum(line.tax for line in lines)
            shortfalls[t] += missing
            outlay[t] += needed
            audit.append(AuditEvent(month, "emergency", event.name, amount, paid, lines, covered, missing))
        outlay[t] += base_expense
        available_income = income_net[t]
        withdrawal_need = max(0.0, base_expense - available_income)
        state = StrategyState(original_corpus, sum(a.balance + a.accrued_interest for a in accounts), base_expense, available_income, float(expenses.deflator[month]), float(expenses.deflator[start]), essential_expense=essential, previous_year_return=previous_year_return)
        target = max(0.0, essential - available_income, strategy.step(state, t))
        paid, _, lines = draw(target, month)
        gross[t] += sum(line.gross for line in lines)
        net[t] += paid
        taxes[t] += sum(line.tax for line in lines)
        shortfalls[t] += max(0.0, withdrawal_need - paid)
        essential_shortfalls[t] = max(0.0, essential - available_income - paid)
        surplus = max(0.0, available_income + paid - base_expense)
        if surplus:
            reserve.balance += surplus
            reserve.cost_basis += surplus
        if lines:
            audit.append(AuditEvent(month, "withdrawal", "living_expenses", sum(line.gross for line in lines), paid, lines))
        if plan.withdrawal_timing == "start":
            interest_tax = grow_accounts(month)
            taxes[t] += interest_tax
            _, unpaid_tax, tax_lines = draw(interest_tax, month)
            if tax_lines:
                gross[t] += sum(line.gross for line in tax_lines)
                taxes[t] += sum(line.tax for line in tax_lines)
                audit.append(AuditEvent(month, "interest_tax_funding", "interest_tax", interest_tax,
                                        interest_tax - unpaid_tax, tax_lines, shortfall=unpaid_tax))
            if unpaid_tax > 1e-8:
                shortfalls[t] += unpaid_tax
                essential_shortfalls[t] += unpaid_tax
                warnings.add("Interest tax was assessed without sufficient retirement cash to pay it.")
        balances[t + 1] = sum(account.balance + account.accrued_interest for account in accounts)
        loan_balances[t + 1] = sum(loan.outstanding for loan in loans)
        for account in accounts:
            account_balances[account.asset.id][t + 1] = account.balance + account.accrued_interest
        if apply_tax and (t == count - 1 or financial_year(plan.date_at_month(month + 1)) != fy):
            for owner in ("primary", "spouse"):
                tax_key = owner, fy
                if tax_key in tax_income or tax_key in withdrawal_gross:
                    income_data = tax_income.get(tax_key, TaxIncome())
                    total = tax_result(owner, month, income_data)
                    if income_data.unsettled_tax_credit > 1e-8:
                        warnings.add(f"FY {fy}-{fy + 1}: excess modeled tax payments require reconciliation. Refund cash is excluded.")
                    gross_fy = withdrawal_gross.get(tax_key, 0.0)
                    attributable = withdrawal_tax.get(tax_key, 0.0)
                    tax_by_fy[tax_key] = replace(
                        total, on_withdrawals=attributable,
                        effective_withdrawal_rate=attributable / gross_fy if gross_fy else 0.0,
                    )
                    warnings.update(tax_by_fy[tax_key].warnings)
    balances[0] = original_corpus
    loan_balances[0] = sum(loan.outstanding for loan in accumulation.loans)
    for account in accounts:
        account_balances[account.asset.id][0] = next((a.balance + a.accrued_interest for a in accumulation.accounts if a.asset.id == account.asset.id), 0.0)
    real = balances / expenses.deflator[start:start + count + 1] if len(expenses.deflator) > start + count else balances / np.r_[expenses.deflator[start:], expenses.deflator[-1]]
    success = bool(np.all(shortfalls <= 1e-6))
    first = np.flatnonzero(shortfalls > 1e-6)
    depletion_age = plan.age_at_month(start + int(first[0])) if len(first) else None
    return DecumulationResult(balances, gross, net, income, outlay, shortfalls, essential_shortfalls, tax_by_fy, tuple(audit), success, depletion_age, tuple(sorted(warnings)), real, income_net, taxes, account_balances, loan_balances, income_components)
