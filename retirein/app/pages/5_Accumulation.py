import pandas as pd
import streamlit as st

from retirein.app.ui import (
    corpus_path,
    init,
    metrics,
    money,
    notices,
    path_chart,
    result,
)

plan = init()
st.title("Accumulation to retirement")
st.caption("This page shows how balances and deposits build up to the primary person's retirement date. Projected corpus is the modeled account value then; required corpus is the estimated amount needed to fund later cash needs. Check which accounts hold the money.")
outcome = result(plan)
if outcome is not None:
    metrics(outcome)
    path = [row for row in corpus_path(plan, outcome) if row[0] <= plan.retirement_month]
    path_chart(path, "Accumulation · nominal and real INR")
    accounts = outcome.accumulation
    rows = []
    for account_id, balances in accounts.balances.items():
        rows.append({"Account": account_id, "Opening · nominal": money(balances[0]), "At retirement · nominal": money(balances[-1]), "Contributions · nominal": money(sum(accounts.contributions.get(account_id, [])))})
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.caption("The account table separates opening balances, deposits, and balances at retirement; growth and account rules explain the remaining change.")
    st.caption("End-of-month contributions grow according to the entered contribution growth and account rules.")
    st.markdown("[Accumulation formulas and rules](./Methods)")
    notices(outcome)
