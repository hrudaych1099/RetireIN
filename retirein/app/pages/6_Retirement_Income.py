import pandas as pd
import plotly.express as px
import streamlit as st

from retirein.app.ui import (
    corpus_path,
    init,
    json_detail,
    metrics,
    money,
    notices,
    path_chart,
    plan_data,
    result,
    save,
)
from retirein.engine.expenses import expense_schedule
from retirein.engine.rules_loader import load_rules

plan = init()
st.title("Retirement income")
data = plan_data(plan)
strategy = data["strategy"]
strategy["kind"] = st.selectbox("Withdrawal approach", ["expense_driven", "fixed_real", "fixed_percentage", "guardrails", "bucket", "floor_upside"], index=["expense_driven", "fixed_real", "fixed_percentage", "guardrails", "bucket", "floor_upside"].index(plan.strategy.kind))
strategy = json_detail("Withdrawal and annuity settings (JSON)", strategy, key="strategy_json")
if st.button("Save withdrawal approach"):
    data["strategy"] = strategy
    save(data)
outcome = result(plan)
if outcome is not None:
    metrics(outcome)
    retirement = outcome.retirement
    a, b, c = st.columns(3)
    a.metric("Modeled retirement cash needs met", "Yes" if retirement.success else "No")
    b.metric("First retirement cash shortfall age", "None modeled" if retirement.depletion_age is None else f"{retirement.depletion_age:.1f}")
    c.metric("Total shortfall · nominal", money(sum(retirement.shortfalls)))
    path_chart([row for row in corpus_path(plan, outcome) if row[0] >= plan.retirement_month], "Retirement corpus · nominal and real INR")
    flow = pd.DataFrame({"Month from retirement": range(len(retirement.expenses)), "Expenses · nominal ₹": retirement.expenses, "Income · nominal ₹": retirement.income, "Gross withdrawal · nominal ₹": retirement.withdrawals, "Net withdrawal · nominal ₹": retirement.net_withdrawals, "Shortfall · nominal ₹": retirement.shortfalls})
    st.dataframe(flow, hide_index=True, width="stretch")
    view = st.segmented_control("Income chart rupees", ["Nominal", "Today's rupees"], default="Nominal")
    price = expense_schedule(plan).deflator[plan.retirement_month:]
    factor = price if view == "Today's rupees" else 1.0
    income = {
        name.capitalize(): values / factor / 100_000
        for name, values in retirement.income_components.items()
    }
    income["Net withdrawals"] = retirement.net_withdrawals / factor / 100_000
    stack = pd.DataFrame(income)
    st.plotly_chart(px.area(stack, labels={"index": "Month from retirement", "value": "Income (₹ lakh)"},
                            title="Income sources after estimated tax"), width="stretch")
    taxes = [
        {"Person": owner, "Financial year": f"{year}–{year + 1}",
         "Estimated tax (₹)": tax.total, "Withdrawal tax (₹)": tax.on_withdrawals,
         "Effective withdrawal tax rate": f"{tax.effective_withdrawal_rate:.1%}",
         "Old regime (₹)": tax.old_total, "New regime (₹)": tax.new_total}
        for (owner, year), tax in retirement.tax_by_fy.items()
    ]
    if taxes:
        st.subheader("Financial-year tax estimate")
        st.dataframe(taxes, hide_index=True, width="stretch")
    if outcome.pretax_retirement is not None:
        st.metric("Required corpus before tax", money(outcome.pretax_required_corpus), border=True,
                  help="[Required corpus calculation](./Methods#required-retirement-corpus)")
    st.markdown("[Withdrawal formulas and rules](./Methods)")
    notices(outcome)

st.subheader("Planning decisions")
question = st.selectbox("Calculate", ["Additional monthly SIP", "Retirement age meeting target",
                                      "Maximum monthly spending", "Required annual return", "Years of runway"])
confidence = st.selectbox("Target", ["Monthly cash-flow check", "80% of simulated paths", "90% of simulated paths", "95% of simulated paths"])
st.caption("Simulated targets pool assets and approximate taxes and access. The age search samples whole-year checkpoints and checks nearby months.")
if st.button("Solve planning decision"):
    from retirein.engine.solvers import (
        earliest_retirement,
        runway,
        solve_return,
        solve_sip,
        solve_spending,
    )

    selected = {
        "Additional monthly SIP": solve_sip, "Retirement age meeting target": earliest_retirement,
        "Maximum monthly spending": solve_spending, "Required annual return": solve_return,
    }
    with st.spinner("Evaluating candidate plans…"):
        try:
            rules = load_rules()
            if question == "Years of runway":
                decision = runway(plan, rules)
            else:
                target = {"80% of simulated paths": 0.8, "90% of simulated paths": 0.9, "95% of simulated paths": 0.95}.get(confidence)
                decision = selected[question](plan, rules, target=target or 1.0,
                                              seed=plan.simulation.seed if target is not None else None)
            if not decision.solved or decision.value is None:
                st.warning(decision.reason or "No solution was found within the search bounds.")
            elif decision.monthly_spending is not None:
                st.metric(question, money(decision.monthly_spending), border=True)
            elif question == "Additional monthly SIP":
                st.metric(question, money(decision.value), border=True)
            elif question == "Required annual return":
                st.metric(question, f"{decision.value:.1%}", border=True)
            else:
                st.metric(question, f"{decision.value:.1f}", border=True)
        except ValueError as error:
            st.error(f"The decision could not be evaluated. {error}")
