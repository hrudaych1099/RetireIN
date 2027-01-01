import streamlit as st

from retirein.app.ui import (
    clean_rows,
    editor,
    init,
    inr_number,
    json_detail,
    notices,
    pct,
    plan_data,
    save,
)

plan = init()
st.title("Expenses and goals")
st.caption("Enter household monthly costs and one-time goals in today's rupees.")
data = plan_data(plan)

st.subheader("Monthly expenses")
st.caption("Monthly costs are the cash the household needs to cover. Mark necessities as essential so the result can show when even those costs cannot be met. Set start or end ages only for costs that change over time.")
expense_options = [None, *range(len(plan.expenses))]
chosen_expense = st.selectbox("Expense to edit", expense_options,
                              format_func=lambda index: "Add monthly expense" if index is None else plan.expenses[index].category)
expense = data["expenses"][chosen_expense] if chosen_expense is not None else {}
expense_key = f"expense_{chosen_expense}"
with st.form("expense_form", clear_on_submit=True):
    a, b = st.columns(2)
    with a:
        category = st.text_input("What is the expense?", expense.get("category", ""), key=f"{expense_key}_category",
                                 placeholder="e.g. Groceries and household bills")
        monthly_amount = inr_number("Monthly cost in today's rupees", expense.get("amount_today", 0), key=f"{expense_key}_amount")
        essential = st.checkbox("Essential expense", value=expense.get("essential", True), key=f"{expense_key}_essential")
    with b:
        custom_inflation = st.checkbox("Use a different inflation rate", value=expense.get("inflation_rate") is not None,
                                       key=f"{expense_key}_custom_inflation")
        inflation_input = pct("Annual inflation for this expense", expense.get("inflation_rate") or plan.macro.general_inflation,
                              key=f"{expense_key}_inflation")
        start_age = st.number_input("Start at primary person's age (0 = now)", 0.0, 130.0, float(expense.get("start_age") or 0),
                                    key=f"{expense_key}_start")
        end_age = st.number_input("End at primary person's age (0 = ongoing)", 0.0, 130.0, float(expense.get("end_age") or 0),
                                  key=f"{expense_key}_end")
    saved_expense = st.form_submit_button("Save monthly expense", type="primary")
if saved_expense:
    if not category.strip():
        st.error("Enter a name for this expense.")
    else:
        updated = {**expense, "category": category.strip(), "amount_today": monthly_amount, "essential": essential,
                   "inflation_rate": inflation_input if custom_inflation else None,
                   "start_age": start_age or None, "end_age": end_age or None}
        if chosen_expense is None:
            data["expenses"].append(updated)
        else:
            data["expenses"][chosen_expense] = updated
        if save(data):
            st.rerun()
if chosen_expense is not None and st.button("Remove selected expense"):
    data["expenses"].pop(chosen_expense)
    if save(data):
        st.rerun()

st.subheader("One-time goals")
st.caption("Add large costs that will happen once, such as repairs or a planned purchase. The amount and timing show whether enough cash is available when the goal occurs.")
goal_options = [None, *range(len(plan.goals))]
chosen_goal = st.selectbox("Goal to edit", goal_options,
                           format_func=lambda index: "Add one-time goal" if index is None else plan.goals[index].name)
goal = data["goals"][chosen_goal] if chosen_goal is not None else {}
goal_key = f"goal_{chosen_goal}"
with st.form("goal_form", clear_on_submit=True):
    a, b = st.columns(2)
    with a:
        goal_name = st.text_input("What is the goal?", goal.get("name", ""), key=f"{goal_key}_name",
                                  placeholder="e.g. Home repairs")
        goal_amount = inr_number("Cost in today's rupees", goal.get("amount_today", 0), key=f"{goal_key}_amount")
        flexible = st.checkbox("This goal can be postponed", value=goal.get("flexible", False), key=f"{goal_key}_flexible")
    with b:
        target_type = st.radio("When will it happen?", ["At an age", "In a calendar year"],
                               index=int(goal.get("target_year") is not None), key=f"{goal_key}_target_type")
        goal_age = st.number_input("Primary person's age (if using age)", 0.0, 130.0,
                                   float(goal.get("target_age") or plan.profile.retirement_age), key=f"{goal_key}_age")
        goal_year = st.number_input("Calendar year (if using year)", 1900, 2200,
                                    int(goal.get("target_year") or plan.start_date.year), key=f"{goal_key}_year")
    saved_goal = st.form_submit_button("Save goal", type="primary")
if saved_goal:
    if not goal_name.strip():
        st.error("Enter a name for this goal.")
    else:
        updated_goal = {**goal, "name": goal_name.strip(), "amount_today": goal_amount,
                        "target_age": goal_age if target_type == "At an age" else None,
                        "target_year": goal_year if target_type == "In a calendar year" else None,
                        "flexible": flexible}
        if chosen_goal is None:
            data["goals"].append(updated_goal)
        else:
            data["goals"][chosen_goal] = updated_goal
        if save(data):
            st.rerun()
if chosen_goal is not None and st.button("Remove selected goal"):
    data["goals"].pop(chosen_goal)
    if save(data):
        st.rerun()

with st.expander("Advanced spending settings and tables"):
    st.caption("Use these for custom goal inflation, spending curves, and bulk edits. Table rates are decimal fractions.")
    expenses = editor("Expenses", data["expenses"], ["category", "amount_today", "inflation_rate", "start_age", "end_age", "essential"], key="expenses_editor")
    goals = editor("Goals", data["goals"], ["name", "amount_today", "target_age", "target_year", "inflation_rate", "flexible"], key="goals_editor")
    data["spending_shape"] = st.selectbox("Spending pattern", ["constant_real", "retirement_smile"],
                                          index=["constant_real", "retirement_smile"].index(plan.spending_shape),
                                          format_func=lambda value: "Follows inflation" if value == "constant_real" else "Changes with age")
    data["spending_curve"] = json_detail("Spending curve (advanced JSON)", data["spending_curve"], key="spending_json")
    if st.button("Save advanced spending settings"):
        data["expenses"] = clean_rows(expenses)
        data["goals"] = clean_rows(goals)
        if save(data):
            st.rerun()
notices()
