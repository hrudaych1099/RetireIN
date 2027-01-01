import streamlit as st

from retirein.app.components.exports import excel_report, pdf_report
from retirein.app.ui import corpus_path, init, metrics, money, notices, result
from retirein.engine.rules_loader import load_rules

plan = init()
st.title("Report")
st.caption("This page summarizes the current plan's account value at retirement, estimated amount needed, monthly cash coverage, assumptions, and verification notices. Download it to compare saved retirement-date scenarios or discuss the inputs with your family.")
outcome = result(plan)
if outcome is not None:
    metrics(outcome)
    path = corpus_path(plan, outcome)
    summary = {"Plan start": plan.start_date.isoformat(), "Current age": plan.current_age, "Retirement age": plan.profile.retirement_age, "Projected corpus · nominal INR": money(outcome.projected_corpus), "Required corpus · nominal INR": money(outcome.required_corpus), "Funded ratio": f"{outcome.funded_ratio:.1%}", "Surplus / shortfall · nominal INR": money(outcome.surplus), "Modeled retirement cash needs met": "Yes" if outcome.retirement.success else "No",
               "Total retirement cash gap (nominal INR)": money(sum(outcome.retirement.shortfalls))}
    assumptions = {"General inflation": f"{plan.macro.general_inflation:.1%}", "Equity return": f"{plan.macro.equity_return:.1%}", "Tax regime": plan.tax.regime, "Rule version": outcome.snapshot.rule_version, "Start date": plan.start_date.isoformat()}
    warnings = tuple(dict.fromkeys((*load_rules().warnings, *outcome.warnings)))
    snapshot_json = outcome.snapshot.model_dump_json(indent=2)
    a, b = st.columns(2)
    with a:
        st.download_button("Download PDF report", pdf_report(summary, path, assumptions, warnings), "retirein-report.pdf", "application/pdf")
    with b:
        st.download_button("Download Excel report", excel_report(summary, path, snapshot_json, warnings), "retirein-report.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    st.caption("Exports include nominal and real corpus paths, assumptions, and verification notices. The plan contains personal details you entered; share it only with the intended audience.")
    notices(outcome)
