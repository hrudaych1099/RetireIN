# Assumptions and scope

RetireIN is a monthly planning projection in nominal INR. It is not a tax filing calculation, scheme eligibility certificate or annuity quote. Values entered by the user, including returns, inflation, longevity, costs and scheme history, are assumptions. Rule-book entries distinguish verified dated rules from model assumptions and items needing verification.

## Time and cash

The first flow month is the plan's start calendar month. Retirement starts before the retirement-month flow. The horizon month is included. Stocks include the retirement opening and one close after each retirement flow. All cash flows and balances in the engine are nominal; displayed real values divide by the same general price index. Income received beyond current living expense remains in cash. A shortfall records cash that could not be delivered under the modeled account restrictions.

Guaranteed income is assigned to a person for tax and the entered death ages. A survivor share applies only where entered. Without a death age, that person remains alive through the planning horizon. Existing real estate rent is projected while the property remains owned. Sale at an entered sale age moves net proceeds to cash. A sale date, cost basis, transaction cost and exemptions should be reviewed by the user.

## Investments and schemes

Generic investments compound at the selected effective annual return converted to a monthly rate. An explicit asset return takes precedence in the base path. EPF and PPF accrue prescribed interest during the year and credit it in March. PPF balance history and a deposit's cutoff-day treatment affect access and interest. Unavailable historical balances restrict modeled access. A small-savings rate carried forward from an expired quarter is a forecast assumption.

Withdrawal quotes enforce modeled maturity, age, liquidity and account restrictions. The NPS Tier 1 path covers the standard annuity-and-lump-sum route and permitted full exits. A government exit or an ambiguous early non-government exit needs an entered route. Automatic qualification by subscription period requires an identified standard All Citizen account and its opening date. A generic maturity date cannot release Tier I funds. Systematic redemptions, specialist exits, provider pricing and NPS Tier 2 tax detail need further work. Annuity income can start later than purchase. Joint-life income uses the entered survivor ratio. Product guarantees and return-of-purchase-price bequests remain outside the projection.

The engine uses aggregate cost basis and proportional redemptions. It does not choose individual tax lots. The entered acquisition date and dated holding-period rules distinguish short- and long-term listed equity and other gains. When the acquisition date is missing, the model uses short-term treatment and warns. A missing cost basis can change estimated tax substantially. Fund distributions and real estate tax exemptions require user review.

## Tax and events

Tax is computed separately for primary and spouse, per Indian financial year, using the selected regime and the dated rule catalogue. Forecast years use the last eligible verified policy where the tax module permits that fallback. The model takes incremental withdrawal tax out of withdrawal proceeds and reduces cash income by estimated tax. Actual TDS, advance tax, carry-forward losses, credits and assessment settlement are not fully modeled. A pre-tax comparison path skips income and withdrawal tax while retaining the same nominal cash mechanics.

For the FY 2026–27 tax pass, enter one opening purchase lot per asset row, with actual cost and acquisition date. The planner does not aggregate broker tax lots or establish STT eligibility. A qualifying old equity lot uses the entered statutory reference value as its 31 January 2018 fair value. A Sovereign Gold Bond requires a dated statutory maturity and confirmation of continuous ownership from original issue for the redemption exclusion. Fund classification is supplied by the user. Generic debt is estimated as a specified fund with a warning. Scheduled property sales keep actual cash proceeds and assess any entered stamp-duty value separately. The indexed comparison uses user-supplied indexed cost for a single eligible resident sale without mixed gains, capital losses or surcharge. Other property exemptions, unquoted-share valuation and nonresident withholding require separate assessment.

Opening capital losses are the unused balances from filed returns immediately before the plan starts. Enter original tax year, owner and amounts by term. Forecast carry-forward is opt-in and assumes qualifying timely filing. Within-year overpayments can absorb later modeled tax in the same year. They do not become refund cash. The model uses the supplied let-out property interest and property tax for the income-tax base, excludes maintenance from that base and keeps maintenance in cash flow. Enter the underlying EMI separately under Loans. Negative property income is subject to regime-specific set-off. Unused property losses do not roll forward.

Leave encashment uses the employer's statutory eligible leave salary, already limited to allowed service entitlement, and the ten-month average. Enter prior exemptions from before the model, rather than including events already recorded in the plan. The ordinary gratuity projection applies the statutory cash ceiling separately from tax exemption. For that estimate, the entered wage is the statutory monthly wage; an available primary-payroll basic-plus-DA fallback is approximate. Use confirmed proceeds for other employment terms. EPF dates and gross and confirmed net proceeds must come from an eligible settlement and a reviewed tax calculation, including any recomputation. Recognised deposit/SCSS/NSC interest is modeled from account growth in both phases. This is an accrual approximation, with contractual coupon schedules, NSC reinvestment deductions and actual withholding subject to separate input and verification.

Emergencies are deterministic in the base projection at their entered month or age; probability and age hazards are for stochastic analysis. Eligible health insurance reduces a medical event by modeled deductible, copay, sublimit and remaining sum insured for that financial year. Borrowed emergency cash creates an EMI loan. Insurance claim timing, exclusions and restoration are simplified.

The six withdrawal policies are described in [formulas.md](formulas.md). Bucket reserves refill at retirement and on qualifying annual checks. Glide paths use blended returns. Taxes on actual glide-path trades require transaction-level holdings. The essential expense gap is the minimum living-expense withdrawal target. A lower strategy budget can leave discretionary spending unmet.

### Rules needing verification

- `tax.state_and_tds` needs state-specific payroll tax and withholding rules.
- `mortality.ialm_placeholder` needs licensed, verified mortality rates. The default uses a fixed horizon.
- `epf.interest_rate` needs the final FY 2025–26 government declaration and confirmation for later years.
- `epf.medical_advance_limit` needs the operative limit, qualifying purposes and transition provisions.
- `epf.premature_settlement_wait_months` needs the operative notification and transition date for the announced reform.
- `nsc.premature_exception` requires a documented statutory exception for early payment.

## Simulation and decisions

The fast Monte Carlo engine samples correlated market shocks, general inflation and retirement emergencies. Monthly cash flows continue in both monthly and annual parametric return modes. Historical bootstrap accepts user-supplied monthly CSV text with source and licence fields. Scheme settlements, tax and pre-retirement emergency cash movements use a deterministic reference. The stochastic portfolio uses aggregated holdings and a fixed asset mix. It estimates aggregate borrowing need during emergencies. Stochastic loan origination, source-level withdrawal restrictions and guardrail, bucket or floor-plus-upside controls remain outside the fast model.

Post-tax corpus need uses modeled redemption costs for the gross-up. When a modeled withdrawal lacks a usable quote, taxes can remain outside the estimate. The default deterministic solver requires the recorded monthly cash needs to be met in both phases. A funded ratio above 100% can coexist with a cash gap. The age search samples annual checkpoints and refines hits by month, so an isolated window can be missed. Seeded percentage targets use the fast simulation's stated scope.
