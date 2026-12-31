import streamlit as st

from retirein.app.ui import (
    clean_rows,
    editor,
    init,
    json_detail,
    notices,
    plan_data,
    save,
)

plan = init()
st.title("Expenses and goals")
st.caption("Enter monthly expenses and one-time goals in today's rupees. An empty inflation rate uses the general assumption. Windows are start-inclusive and end-exclusive.")
data = plan_data(plan)
expenses = editor("Expenses", data["expenses"], ["category", "amount_today", "inflation_rate", "start_age", "end_age", "essential"], key="expenses_editor", help="Inflation rates are decimal fractions, for example 0.06 for 6%.")
goals = editor("Goals", data["goals"], ["name", "amount_today", "target_age", "target_year", "inflation_rate", "flexible"], key="goals_editor", help="Choose either target age or calendar year for each goal.")
data["spending_shape"] = st.selectbox("Spending shape", ["constant_real", "retirement_smile"], index=["constant_real", "retirement_smile"].index(plan.spending_shape))
data["spending_curve"] = json_detail("Spending curve and expense step changes (advanced JSON)", data["spending_curve"], key="spending_json")
if st.button("Save expenses and goals", type="primary"):
    data["expenses"] = clean_rows(expenses)
    data["goals"] = clean_rows(goals)
    save(data)
notices()
