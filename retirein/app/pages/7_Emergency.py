import json
from dataclasses import asdict

import pandas as pd
import streamlit as st

from retirein.app.ui import (
    clean_rows,
    editor,
    init,
    metrics,
    money,
    notices,
    plan_data,
    result,
    save,
)

plan = init()
st.title("Emergency readiness")
st.caption("This page compares the plan with and without a specified unexpected cost. It shows whether accessible funds and insurance cover the event, and where a cash gap or borrowing appears.")
data = plan_data(plan)
st.caption("Enter an event's amount and timing to test it. Use insurance eligibility only when the event is covered by the policy you entered.")
st.caption("Model events by age or month. Amounts use today's rupees unless amount_basis is nominal. Enter probabilities as fractions from 0 to 1.")
st.caption("Use a scheme withdrawal purpose only after confirming eligibility. Model property proceeds with a dated whole-property sale in Assets.")
frame = editor("Emergency events", data["emergencies"], ["name", "kind", "age", "month", "amount", "amount_basis", "probability", "duration_months", "insurance_eligible", "allowed_sources"], key="emergencies_editor")
if st.button("Save emergencies", type="primary"):
    data["emergencies"] = clean_rows(frame)
    save(data)
if plan.emergencies:
    base = result(plan.model_copy(update={"emergencies": []}), scenario="base")
    stress = result(plan, scenario="base")
    if base is not None:
        st.subheader("Baseline")
        st.caption("The baseline leaves out the emergency so you can see the plan's normal result.")
        metrics(base)
    if stress is not None:
        st.subheader("Stress event")
        st.caption("The stress result includes the event. Compare its cash gaps and corpus with the baseline.")
        metrics(stress)
        audit = (*getattr(stress.accumulation, "events", ()), *getattr(stress.retirement, "audit", ()))
        if audit:
            st.subheader("Withdrawal audit")
            st.caption("This table records how the model tried to fund the event from accounts or borrowing.")
            records = []
            for entry in audit:
                row = asdict(entry) if hasattr(entry, "__dataclass_fields__") else dict(entry)
                for key, value in row.items():
                    if isinstance(value, (dict, list, tuple)):
                        row[key] = json.dumps(value, default=str)
                records.append(row)
            st.dataframe(pd.DataFrame(records), hide_index=True, width="stretch")
        st.metric("Stress shortfall · nominal", money(sum(stress.retirement.shortfalls)), border=True)
        notices(stress)
else:
    st.info("Add an event to compare a baseline and stress scenario.")
    notices()

if plan.emergencies and st.button("Calculate recovery contribution and runway"):
    from retirein.engine.rules_loader import load_rules
    from retirein.engine.solvers import runway, solve_sip

    rules = load_rules()
    for label, candidate in [("Baseline", plan.model_copy(update={"emergencies": []})), ("With emergencies", plan)]:
        with st.spinner(f"Solving {label.lower()} recovery…"):
            contribution = solve_sip(candidate, rules)
            depletion = runway(candidate, rules)
        contribution_text = money(contribution.value) + "/month" if contribution.solved and contribution.value is not None else f"Unsolved: {contribution.reason}"
        st.write(f"{label} needs {contribution_text} in additional monthly contributions. Modeled runway is {depletion.value:.1f} years from retirement.")
