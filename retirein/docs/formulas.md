# Formulas

## Monthly rates

An annual effective rate (r) becomes (m_r=(1+r)^{1/12}-1). This conversion applies to market returns, forecast inflation and forecast contribution growth where compounding occurs every month. A scheme can define its own accrual base and credit timing. One percentage point equals 0.01 in the engine.

## Expenses

A category with today's monthly amount (E_0) has a month-(t) amount

```text
E(t) = E0 × (1 + category inflation)^(t/12) × spending multiplier(age)
```

Only active categories enter the monthly sum. A scheduled change replaces the category's base amount in today's rupees. Annual inflation mode increments an integer exponent in the configured calendar month. The price index starts at 1. One-off goals appear once on the monthly grid.

The real counterpart of any nominal flow at month (t) equals nominal INR divided by the general price index at (t). ₹50,000 compounded for 25 years at 6% gives ₹2,14,593.54.

## Accumulation

```text
Start-of-month contributions: B(t+1) = (B(t) + C(t)) × (1 + monthly return)
End-of-month contributions:   B(t+1) = B(t) × (1 + monthly return) + C(t)
```

For level end-of-month deposits and (n) periods, (FV=B_0(1+m)^n+C[(1+m)^n-1]/m). At zero return, (FV=B_0+nC). With monthly deposit growth (s), the deposit term becomes (C[(1+m)^n-(1+s)^n]/(m-s)). At (m=s), it is (nC(1+m)^{n-1}). These formulas validate unconstrained investment accounts.

## Required corpus

For each retirement month (t), subtract guaranteed after-tax income from expenses to estimate the cash need. Discount the nominal need from payment month (t) to retirement month (R). Beginning-of-month payments have an exponent (t-R). The retirement and horizon months are both included.

```text
Required corpus = sum of net cash need(t) × (1 + post-retirement monthly return)^(-(t−R))
Funded ratio = projected retirement corpus / required retirement corpus
Surplus or shortfall = projected retirement corpus − required retirement corpus
```

For a level real cash need (d) and (n) payments, use an annuity due at real monthly rate (q). The real annual rate before monthly conversion is ((1+r)/(1+i)-1). The annuity factor is ((1+q)[1-(1+q)^{-n}]/q) and its limit at (q=0) is (n).

## Withdrawals and taxes

Cash delivered by a redemption equals gross proceeds less incremental tax, penalty and exit load. The cost basis attributable to redeemed units determines the gain. Look up scheme limits and tax-year parameters in the versioned rule catalogue. A forecast that advances beyond the last verified tax year carries a warning. Negative account balances are prohibited and any residual cash need becomes a shortfall.

The retirement flow at each month uses income after modeled tax, then draws enough to cover the remaining expense. Expenses include loan payments, emergencies after eligible insurance and tax on explicit scheme exits. A chosen strategy can request more than this gap; surplus cash goes to the retirement cash account. The audit ledger records source, gross, tax, penalties, loads and delivered net amount. Account cost basis and tax subbalances decline in proportion to redeemed units. Tax is estimated incrementally against the current person's financial-year income. The `taxes` series is modeled cash tax, while `tax_by_fy` reports the full projected liability. Timing of actual withholding and filing payments is simplified.

## Retirement strategies

All strategy `step` outputs are nominal monthly cash targets. The engine also covers the actual expense gap if that target is lower.

| Strategy | Target before the expense-gap floor |
| --- | --- |
| Expense driven | Current expense less income after modeled tax |
| Fixed real | Initial monthly amount multiplied by the general price index relative to retirement |
| Fixed percentage | Corpus at the start of each retirement year multiplied by the selected annual withdrawal rate, divided into 12 equal monthly targets |
| Guardrails | Inflation-adjusted initial amount, adjusted once every 12 months if its annualized rate against current corpus crosses the configured upper or lower band |
| Bucket | Expense gap; cash and debt reserves target the configured years of net need |
| Floor and upside | Essential expense gap plus affordable discretionary cash, capped by the selected portfolio percentage |

The bucket strategy fills cash and debt reserves at retirement. Annual refills follow the selected rule: always, when the portfolio regains its high-water value, when it exceeds the configured growth threshold, or never. Refills sell eligible accounts through the standard net withdrawal quote and transfer proceeds to the reserve, so tax and exit costs are charged once. It does not otherwise rebalance the full portfolio. Guardrails compare their annualized withdrawal rate with current corpus and skip the annual inflation adjustment after a year of negative modeled investment returns when that switch is enabled.

## Scheme exits and annuities

The standard modeled NPS Tier 1 exit occurs at the chosen retirement month. It reads the applicable normal or early annuity fraction and small-corpus threshold from the dated rule book. A purchased annuity pays `purchase × entered annual rate / 12 × (1 + escalation)^(elapsed months / 12)`. The entered rate is an assumption, not a provider quote. A joint-life annuity applies the configured survivor ratio after the owner's modeled death. NPS systematic and deferred exit choices are not yet modeled.

EPF settlement requires entered service years. Short-service exit remains blocked until its eligibility and tax treatment are verified. PPF remains subject to its dated withdrawal and maturity gates. Property sale at the entered sale age deducts entered sale cost and estimates tax on positive gain. Missing acquisition basis and exemptions can materially change that estimate.

## Risk and decisions

Success means the path has no modeled cash shortfall through the horizon under its strategy and liquidity constraints. `essential_shortfalls` is reported separately. Estimates depend on assumptions about return distributions, the investment mix, inflation, spending and emergency probabilities. Scenario sensitivities change one input at a time. Solver values depend on both their target and search bounds.

## RetireIN architecture

Version 1 of the engine contract uses Python 3.11, Pydantic 2 at the boundary and NumPy float64 for projections. Streamlit imports the engine and owns browser-session state. The engine performs no network requests or persistence. Source references are data.

### Time and accounting

The first month starts on the first day of the chosen calendar month. Balances at index zero are opening stocks. For a horizon month N, flow indices are 0 through N, inclusive, and closing stocks occupy indices 1 through N+1. Retirement occurs before flows in month R. Returns and inflation are effective annual rates converted geometrically. Financial years start in April. Convert start and end ages to offsets in months and treat expense windows as start-inclusive and end-exclusive. Keep account balances and ledger flows nominal in the engine and deflate at the reporting boundary using the same month's price index.

Cash movements between accounts require paired entries. Track tax withheld or paid separately from penalties and exit loads. Costs recorded in a liquidity quote cannot also be charged in the annual settlement. Guaranteed income and expenses belong to a person when that distinction affects tax or survivorship. Missing cost basis, service data or rule coverage must be visible in the results.

### Frozen entry points

| Module | API |
| --- | --- |
| schemas | `Plan`, `Profile`, `Employment`, `Expense`, `Goal`, `Asset`, `Loan`, `Insurance`, `Income`, `Macro`, `TaxInputs`, `Emergency`, `Strategy`, `SimulationSettings`, `AssumptionsSnapshot`. Pydantic models round-trip with `Plan.model_validate_json` and `model_dump_json`. |
| rules_loader | `load_rules(directory: Path \| None = None) -> RuleBook`. `RuleBook.get(key: str, on: date, default: Any = None) -> Any`, `version: str`, `warnings: tuple[str, ...]`, and provenance. Missing or unverified rules must not be treated as legal permissions. |
| tax | `compute_tax(income: TaxIncome, inputs: TaxInputs, rules: RuleBook, fy: int, age: float, resident: bool = True) -> TaxResult`. FY is its opening calendar year. `TaxIncome` fields include salary, slab income, equity short and long gains, rent, NPS and gratuity. Return total, breakdown and warnings. Compare regimes explicitly. |
| expenses | `monthly_rate(rate: float) -> float`, `expense_schedule(plan: Plan) -> ExpenseSchedule`, `required_corpus(need: NDArray[np.float64], annual_return: float) -> float`. ExpenseSchedule carries `total`, `essential`, `deflator` and `goals`, indexed by flow month. |
| accumulation | `accumulate(plan: Plan, rules: RuleBook, annual_returns: NDArray[np.float64] \| None = None) -> AccumulationResult`. Carry opening-through-retirement balances by account ID, contributions, eligible liquidity, state needed at exit and warnings. The final row is at R. |
| annuity | `annuity_income(purchase: float, annual_rate: float, elapsed_months: int = 0, escalation: float = 0) -> float`. |
| emergency | `withdraw(accounts: list[AccountState], target: float, context: WithdrawalContext) -> WithdrawalResult`. Quotes and debits include source, gross, gain or taxable income, tax, penalty, exit load, net, post-debit balance. Preserve account basis and use the same debit logic for every withdrawal. |
| strategies | `make_strategy(config: Strategy) -> WithdrawalStrategy`, implementing `step(state: StrategyState, t: int) -> float`, a nominal cash target. |
| decumulation | `decumulate(plan: Plan, rules: RuleBook, accumulation: AccumulationResult, expenses: ExpenseSchedule, annual_returns: NDArray[np.float64] \| None = None) -> DecumulationResult`. Carry per-month gross/net cash flows, nominal and real balances, taxes, shortfalls, audit ledger and success. |
| scenarios | `run_plan(plan: Plan, rules: RuleBook, scenario: str = "base") -> PlanResult`. Aggregate projected corpus, required corpus, funded ratio, shortfall, accumulation, retirement and snapshot. |
| montecarlo | `simulate(plan: Plan, rules: RuleBook, settings: SimulationSettings, rng: np.random.Generator) -> SimulationResult`. Reuse monthly timing and deterministic logic where applicable. Report which rules and semantics each stochastic mode implements. |
| solvers | `solve_sip`, `earliest_retirement`, `solve_spending`, `solve_return`, `runway`, `sensitivity` accept Plan and RuleBook. Return explicit unsolved states. MC comparisons use common random draws. |

Supporting dataclasses belong to their owning modules. Account-specific extras must be typed Pydantic fields. The implementation owner publishes dataclass fields before a dependent phase and the orchestrator records any additive contract clarification.

#### Shared state

- Arrays use `numpy.typing.NDArray[numpy.float64]`. A one-dimensional returns override is an effective annual rate for each calendar month, expressed as a fraction. A two-dimensional override is indexed by month and asset class per `Macro.asset_classes`. Asset-specific explicit inputs retain their precedence in the normal base path.
- `AccountState(asset: Asset, balance: float, cost_basis: float, own_contributions: float = 0, prior_withdrawals: int = 0)` lives in `emergency.py`. Models can carry additive fields for opening date, accrued interest and liquidity limits. Preserve the schema asset identifier through transfers. Partial withdrawals update basis in proportion to units redeemed unless a lot record exists.
- `AccumulationResult` publishes `accounts: list[AccountState]` at R, `balances: dict[str, Array]` with R+1 nominal stock samples, `contributions: dict[str, Array]` with R flow samples, `deflator: Array` with R+1 samples, `warnings` and `projected_corpus`. Add a job-loss and emergency cash ledger where relevant.
- `DecumulationResult` publishes `balances: Array` with retirement opening and each subsequent close, `withdrawals: Array`, `net_withdrawals: Array`, `income: Array`, `expenses: Array`, `shortfalls: Array`, `essential_shortfalls: Array`, `tax_by_fy`, `audit`, `success`, `depletion_age`, `warnings`. Its flow arrays are retirement-relative. Disclose whether each income series is pre- or post-tax.
- `PlanResult` publishes `accumulation`, `retirement`, `required_corpus`, `projected_corpus`, `funded_ratio`, `surplus`, `snapshot`, `warnings`. Attach a pre-tax retirement path when the tax comparison is requested by the report. Compute the retirement present value from the underlying target cash needs, including any unfunded component.

### Risks and gates

- A user scenario may have required rules with incomplete official provenance. Render these gaps visibly and keep affected transactions blocked or explicitly label user-entered overrides as assumptions.
- Forecasting future tax years uses the last eligible verified policy with a fallback warning. Tax cash timing, withholding and final settlement must reconcile.
- Annual EPF credit and the PPF minimum-balance calculation differ from ordinary compounded investment growth.
- A fast Monte Carlo path is only comparable to the deterministic engine for features it actually implements. Unsupported combinations require explicit validation or a disclosed simulation scope.
- Percentile construction and memory use must be benchmarked with 10,000 paths and 601 flow months. A 50,000-path run must bound peak memory.
- Stochastic longevity and bootstrapped inputs require provenance. Placeholder mortality rates cannot support a verified mortality claim.
- Cross-check the example expense arithmetic independently before adopting a golden target.

### Decisions

- No destructive migrations or external deployment are required. README deployment instructions are part of the repository.
- Single-currency INR balances use raw amounts. The report applies Indian number formatting.
- Net required spending is floored at zero per month for the corpus-needed metric. Actual surplus cash uses a separate flow.
