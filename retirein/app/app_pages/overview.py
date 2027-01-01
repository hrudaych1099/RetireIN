"""Overview page with a quick-start retirement plan."""

import streamlit as st

from retirein.app.ui import (
    corpus_path,
    init,
    inr_number,
    metrics,
    notices,
    path_chart,
    pct,
    plan_data,
    result,
    save,
)
from retirein.engine.schemas import Plan

plan = init()
st.title("RetireIN")
st.caption("A monthly retirement estimate for India. Start with a few inputs, then refine the plan from the navigation.")

advanced = st.toggle("Show advanced plan guidance", value=False, help="Explain where to refine the plan in detail.", key="show_advanced_guidance")
if advanced:
    st.info("Use the Plan pages to enter income, spending, accounts, taxes, emergencies, and risk assumptions.", icon=":material/info:")

with st.container(border=True):
    st.subheader("Quick-start assumptions")
    st.caption("Use this for an initial estimate: ages set the timeline, current assets and monthly investment set the starting funds, spending and pension set the cash need, and return and inflation set how those amounts change.")
    st.caption("Calculate updates the plan's accounts, spending, and income with these values.")
    with st.form("quick_start"):
        a, b, c = st.columns(3, gap="large")
        with a:
            age = st.number_input("Current age", min_value=0.0, max_value=130.0, value=float(plan.current_age), step=1.0)
            retirement_age = st.number_input("Retirement age", min_value=0.0, max_value=130.0, value=float(plan.profile.retirement_age), step=1.0)
            horizon = st.number_input("Plan through age", min_value=0.0, max_value=130.0, value=float(plan.profile.planning_horizon_age), step=1.0)
        with b:
            corpus = inr_number("Current investible assets", sum(asset.current_balance for asset in plan.assets), key="quick_corpus")
            monthly_sip = inr_number("Monthly investment", sum(asset.contribution for asset in plan.assets if asset.contribution_frequency == "monthly"), key="quick_sip")
            spend = inr_number("Monthly retirement spending in today's rupees", sum(expense.amount_today for expense in plan.expenses), key="quick_spend")
        with c:
            investment_return = pct("Expected annual return", plan.macro.equity_return, key="quick_return")
            inflation = pct("Annual inflation", plan.macro.general_inflation, key="quick_inflation")
            pension = inr_number("Monthly employee pension at retirement", sum(income.monthly_amount for income in plan.incomes if income.kind in {"pension", "eps", "ops", "ups"}), key="quick_pension")
        calculate = st.form_submit_button("Calculate", type="primary", icon=":material/calculate:")

if calculate:
    data = plan_data(plan)
    data["profile"]["date_of_birth"] = None
    data["profile"]["current_age"] = age
    data["profile"]["retirement_age"] = retirement_age
    data["profile"]["planning_horizon_age"] = horizon
    data["assets"] = [{"id": "quick-portfolio", "kind": "mutual_fund", "name": "Quick Start investments", "current_balance": corpus, "contribution": monthly_sip, "asset_class": "equity", "tax_category": "exempt", "expected_return": investment_return}]
    data["expenses"] = [{"category": "Retirement spending", "amount_today": spend}]
    data["incomes"] = [{"name": "Employee pension", "kind": "pension", "monthly_amount": pension, "start_age": retirement_age, "tax_category": "slab"}] if pension else []
    data["macro"]["general_inflation"] = inflation
    data["macro"]["equity_return"] = investment_return
    if save(data):
        plan = Plan.model_validate_json(st.session_state.plan_json)

if plan.assets or plan.expenses:
    outcome = result(plan)
    if outcome is not None:
        metrics(outcome)
        with st.container(border=True):
            st.subheader("Projected corpus path")
            path_chart(corpus_path(plan, outcome))
        if any(asset.id == "quick-portfolio" for asset in plan.assets):
            st.caption("Quick Start assumes fully accessible investments and excludes investment tax. Use Assets and Profile to model account restrictions, investment tax, rent, or family pension.")
        notices(outcome)
else:
    st.info("Enter your values and select Calculate to see a result.", icon=":material/insights:")
    notices()
