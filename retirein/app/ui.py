"""Shared Streamlit state, controls, result rendering and export adapters."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from pydantic import ValidationError

from retirein.engine.rules_loader import load_rules
from retirein.engine.schemas import Plan

DISCLAIMER = "Educational tool, not investment, tax, or legal advice."


def money(value: float) -> str:
    sign = "−" if value < 0 else ""
    value = abs(float(value))
    if value >= 10_000_000:
        return f"{sign}₹{value / 10_000_000:,.2f} crore"
    if value >= 100_000:
        return f"{sign}₹{value / 100_000:,.2f} lakh"
    return f"{sign}₹{value:,.0f}"


def inr_number(label: str, value: float, *, key: str, help: str | None = None) -> float:
    return float(st.number_input(label + " (₹)", min_value=0.0, value=float(value), step=10_000.0, key=key, help=help))


def pct(label: str, value: float, *, key: str, min_value: float = -99.0, max_value: float = 100.0) -> float:
    return float(st.number_input(label + " (%)", min_value=min_value, max_value=max_value, value=round(value * 100, 3), step=0.5, key=key)) / 100


def init() -> Plan:
    st.session_state.setdefault("plan_json", Plan().model_dump_json())
    st.session_state.setdefault("result_cache", {})
    st.sidebar.caption(f":material/verified_user: {DISCLAIMER}")
    rules = load_rules()
    if rules.warnings:
        st.sidebar.warning(
            f"{len(rules.warnings)} rule entries need verification. Review the notices before relying on this estimate.",
            icon=":material/warning:",
        )
    st.sidebar.caption(f":material/event_available: Latest verified rule date: {rules.latest_verified or 'unavailable'}")
    plan = Plan.model_validate_json(st.session_state.plan_json)
    with st.sidebar.expander("Import or export a plan", expanded=False):
        st.caption("The app processes plan data and uploads in server memory for your session. Name and date of birth are optional. Exports contain the details you enter.")
        st.download_button("Download plan JSON", plan.model_dump_json(indent=2), "retirein-plan.json", "application/json", key="plan_export", icon=":material/download:")
        uploaded = st.file_uploader("Import a plan JSON", type="json", key="plan_import")
        if uploaded is not None and st.button("Use imported plan", key="plan_import_confirm"):
            try:
                imported = Plan.model_validate_json(uploaded.getvalue())
            except ValidationError as error:
                st.error(f"The plan needs a correction: {friendly(error)}")
            else:
                st.session_state.plan_json = imported.model_dump_json()
                st.session_state.result_cache = {}
                st.rerun()
    return plan


def friendly(error: ValidationError) -> str:
    issue = error.errors()[0]
    location = " → ".join(str(part) for part in issue["loc"]) or "Plan"
    return f"{location}: {issue['msg']}"


def save(data: dict[str, Any]) -> bool:
    try:
        plan = Plan.model_validate(data)
    except ValidationError as error:
        st.error(f"Please check this input: {friendly(error)}")
        return False
    st.session_state.plan_json = plan.model_dump_json()
    st.session_state.result_cache = {}
    st.success("Plan updated.")
    return True


def plan_data(plan: Plan) -> dict[str, Any]:
    return plan.model_dump(mode="json")


def result(plan: Plan, *, scenario: str = "base") -> Any | None:
    rules = load_rules()
    key = hashlib.sha256((plan.model_dump_json() + rules.version + scenario).encode()).hexdigest()
    cached = st.session_state.result_cache
    if key not in cached:
        try:
            from retirein.engine.scenarios import run_plan
            with st.spinner("Calculating the monthly plan…"):
                cached[key] = run_plan(plan, rules, scenario=scenario)
        except (ImportError, ValueError, RuntimeError) as error:
            st.error(f"The plan could not be calculated: {error}")
            return None
    return cached[key]


def notices(outcome: Any | None = None) -> None:
    rules = load_rules()
    warnings = [*rules.warnings, *(getattr(outcome, "warnings", ()) if outcome is not None else ())]
    if warnings:
        with st.expander(f"Rule and model notices ({len(warnings)})"):
            for warning in dict.fromkeys(warnings):
                st.warning(str(warning))
    st.caption(f"Rules: {rules.version}. {DISCLAIMER} Values are estimates in INR.")


def corpus_path(plan: Plan, outcome: Any) -> list[tuple[int, float, float]]:
    acc = outcome.accumulation
    ret = outcome.retirement
    opening = np.sum(np.array(list(acc.balances.values())), axis=0) if acc.balances else np.array([0.0])
    acc_def = np.asarray(acc.deflator, dtype=float)
    rows = [(int(t), float(value), float(value / max(acc_def[t], 1e-12))) for t, value in enumerate(opening)]
    balances = np.asarray(ret.balances, dtype=float)
    ret_real = np.asarray(getattr(ret, "real_balances", []), dtype=float)
    for j in range(1, len(balances)):
        t = plan.retirement_month + j
        if len(ret_real) == len(balances):
            real = ret_real[j]
        else:
            real = balances[j] / (max(acc_def[-1], 1e-12) * (1 + plan.macro.general_inflation) ** (j / 12))
        rows.append((t, float(balances[j]), float(real)))
    return rows


def path_chart(path: list[tuple[int, float, float]], title: str = "Projected corpus") -> None:
    if not path:
        return
    months, nominal, real = zip(*path)
    shown = st.segmented_control("Value basis", ["Both", "Nominal", "Real"], default="Both", key="chart_basis_" + title)
    fig = go.Figure()
    if shown in ("Both", "Nominal"):
        fig.add_trace(go.Scatter(x=months, y=np.array(nominal) / 10_000_000, name="Nominal INR", line_color="#176951"))
    if shown in ("Both", "Real"):
        fig.add_trace(go.Scatter(x=months, y=np.array(real) / 10_000_000, name="Real INR · today's rupees", line_color="#355F8A"))
    fig.update_layout(title=title, xaxis_title="Months from plan start", yaxis_title="Corpus (₹ crore)", height=390, legend_orientation="h")
    st.plotly_chart(fig, width="stretch")


def metrics(outcome: Any) -> None:
    a, b, c, d = st.columns(4)
    a.metric("Projected at retirement · nominal", money(outcome.projected_corpus), help="Account balances at retirement in future rupees. Formula in Methods.", border=True)
    b.metric("Required at retirement · nominal", money(outcome.required_corpus), help="Present value at retirement of net cash needs. Formula in Methods.", border=True)
    c.metric("Funded ratio", "∞" if np.isinf(outcome.funded_ratio) else f"{outcome.funded_ratio:.0%}", help="Projected corpus divided by required corpus. Formula in Methods.", border=True)
    d.metric("Surplus / shortfall · nominal", money(outcome.surplus), help="Projected corpus minus required corpus, valued at retirement. Formula in Methods.", border=True)
    pre_shortfall = sum(getattr(outcome.accumulation, "pre_retirement_shortfalls", ()))
    if outcome.retirement.success and pre_shortfall <= 1e-6:
        st.success("The monthly projection covers the modeled cash needs through the planning horizon.", icon=":material/check_circle:")
    else:
        st.warning("The monthly projection shows a cash shortfall before or during retirement.", icon=":material/warning:")
    st.caption("Retirement corpus and required corpus are nominal at retirement. The blue chart line shows purchasing power in today's rupees.")


def editor(label: str, rows: list[dict[str, Any]], columns: list[str], *, key: str, help: str = "Add or remove rows as needed.") -> pd.DataFrame:
    st.caption(help)
    frame = pd.DataFrame([{column: row.get(column) for column in columns} for row in rows], columns=columns)
    return st.data_editor(frame, num_rows="dynamic", hide_index=True, width="stretch", key=key)


def clean_rows(frame: pd.DataFrame) -> list[dict[str, Any]]:
    def present(value: Any) -> bool:
        if value is None:
            return False
        if isinstance(value, (list, tuple, dict, np.ndarray)):
            return len(value) > 0
        if value == "":
            return False
        missing = pd.isna(value)
        return not bool(missing) if np.isscalar(missing) else True

    return [{key: value for key, value in row.items() if present(value)}
            for row in frame.to_dict("records") if any(present(value) for value in row.values())]


def json_detail(title: str, value: Any, *, key: str) -> Any:
    with st.expander(title):
        text = st.text_area("JSON", json.dumps(value, indent=2), height=250, key=key)
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        st.error(f"JSON needs a correction: {error}")
        return value
