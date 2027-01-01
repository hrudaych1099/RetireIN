import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from retirein.app.ui import init, money, notices, plan_data, result, save
from retirein.engine.rules_loader import load_rules
from retirein.engine.schemas import SimulationSettings

plan = init()
st.title("Risk and Monte Carlo")
st.caption("This page explores how the result changes when future returns and inflation vary. The simulated success percentage is the share of modeled paths that meet the cash target, not a promise that the plan will succeed.")
st.caption("Use the monthly projection to check account access. Fast simulations illustrate market risk with pooled assets, approximate tax and scheme cash flows, and hypothetical return, volatility and inflation defaults.")
data = plan_data(plan)
st.caption("Path count controls how many possible outcomes are sampled; the seed makes the same test repeatable. Choose a return model before running the simulation.")
a, b, c = st.columns(3)
paths = a.number_input("Simulation paths", 1, 50_000, int(plan.simulation.paths), step=100)
seed = b.number_input("Random seed", 0, 2_147_483_647, int(plan.simulation.seed))
mode = c.selectbox("Mode", ["parametric", "historical"], index=["parametric", "historical"].index(plan.simulation.mode))
step = st.selectbox("Return step", ["monthly", "annual"] if mode == "parametric" else ["monthly"],
                    index=int(mode == "parametric" and plan.simulation.return_step == "annual"))
history = st.file_uploader("Historical monthly returns CSV", type="csv", help="For historical mode, supply monthly returns. The app processes the upload in server memory for your session.")
source = st.text_input("Historical data source", value=plan.simulation.historical_source or "")
license_name = st.text_input("Historical data license", value=plan.simulation.historical_license or "")
settings_data = data["simulation"]
settings_data.update({"paths": paths, "seed": seed, "mode": mode, "return_step": step,
                      "historical_csv": history.getvalue().decode("utf-8", errors="replace") if history else settings_data.get("historical_csv"),
                      "historical_source": source or None, "historical_license": license_name or None})
if st.button("Save simulation settings"):
    save(data)
if st.button("Run risk simulation", type="primary"):
    try:
        from retirein.engine.montecarlo import simulate
        with st.spinner(f"Simulating {paths:,} paths…"):
            settings = SimulationSettings.model_validate(settings_data)
            sim = simulate(plan, load_rules(), settings, np.random.default_rng(seed))
        st.session_state.risk_result = sim
        st.session_state.risk_input = plan.model_dump_json() + settings.model_dump_json()
    except (ImportError, ValueError, RuntimeError, UnicodeDecodeError) as error:
        st.error(f"Risk simulation could not complete: {error}")
try:
    settings_key = SimulationSettings.model_validate(settings_data).model_dump_json()
except ValueError:
    settings_key = ""
sim = st.session_state.get("risk_result") if st.session_state.get("risk_input") == plan.model_dump_json() + settings_key else None
if sim is not None:
    st.caption("Read the success percentage alongside the shortfall amount and the corpus range. A low corpus path shows how an unfavorable sequence can affect the plan.")
    st.metric("Simulated paths meeting the modeled cash target", f"{sim.success_probability:.1%}", border=True)
    st.caption(f"{sim.paths:,} paths · seed {sim.seed} · scope: {', '.join(sim.scope)}")
    st.metric("Mean shortfall among failed paths · today's rupees", money(sim.expected_real_shortfall), border=True)
    st.caption("Emergency funding estimate unavailable" if sim.probability_needing_borrowing is None else f"Paths with a modeled emergency funding gap or borrowing: {sim.probability_needing_borrowing:.1%}")
    percentiles = sim.percentile_paths
    if isinstance(percentiles, dict) and percentiles:
        units = st.segmented_control("Fan chart rupees", ["Nominal", "Today's rupees"], default="Nominal")
        if units == "Today's rupees":
            percentiles = sim.real_percentile_paths or percentiles
        fig = go.Figure()
        for name, values in percentiles.items():
            months = plan.retirement_month + np.arange(len(values))
            fig.add_trace(go.Scatter(x=months, y=np.asarray(values) / 10_000_000, name=f"P{name}"))
        fig.update_layout(title=f"Corpus fan · {units}", xaxis_title="Month from plan start", yaxis_title="Corpus (₹ crore)")
        st.plotly_chart(fig, width="stretch")
        st.caption("Real lines use each path's modeled inflation and show purchasing power in today's rupees.")
    ages = np.asarray(sim.depletion_ages, dtype=float)
    ages = ages[np.isfinite(ages)]
    if len(ages):
        st.metric("Median age at first cash gap among paths with a gap", f"{np.median(ages):.1f}", border=True)
        st.plotly_chart(go.Figure(go.Histogram(x=ages)).update_layout(
            title="First modeled cash gap across failed paths", xaxis_title="Age", yaxis_title="Paths",
        ), width="stretch")
    for warning in sim.warnings:
        st.warning(str(warning))
st.subheader("Sensitivity")
st.caption("Sensitivity changes one assumption at a time to show which inflation or return inputs move the projected surplus most. The withdrawal-rate comparison explores different horizons and equity shares.")
base = result(plan)
if base is not None:
    if st.button("Calculate sensitivity tornado"):
        from retirein.engine.solvers import sensitivity

        with st.spinner("Changing one assumption at a time…"):
            changes = sensitivity(plan, load_rules()).changes
        ordered = sorted(changes, key=lambda name: max(map(abs, changes[name])))
        tornado = go.Figure()
        for i, label in enumerate(("Lower input", "Higher input")):
            tornado.add_bar(y=[name.replace("_", " ") for name in ordered],
                            x=[changes[name][i] / 100_000 for name in ordered], name=label, orientation="h")
        tornado.update_layout(barmode="relative", title="Effect on nominal retirement surplus",
                              xaxis_title="Change in ₹ lakh")
        st.plotly_chart(tornado, width="stretch")
    st.markdown("[Risk definitions and rules](./Methods)")
    grid_mode = st.segmented_control("Withdrawal-rate comparison", ["Deterministic", "Monte Carlo"], default="Deterministic")
    if st.button("Compare withdrawal rates, horizons and equity shares"):
        from retirein.engine.solvers import swr_grid
        with st.spinner("Comparing withdrawal rates across 25–40 years and 30–70% equity…"):
            grid = swr_grid(plan, load_rules(), seed=plan.simulation.seed if grid_mode == "Monte Carlo" else None)
        table = pd.DataFrame(grid.rows)
        if not table.empty:
            st.dataframe(table.style.format({"retirement_age": "{:.0f}", "equity_share": "{:.0%}", "withdrawal_rate": "{:.1%}", "success": "{:.1%}"}), hide_index=True, width="stretch")
            for i, horizon in enumerate(grid.horizons):
                fig = go.Figure(go.Heatmap(z=grid.success[0, i] * 100,
                                           x=[f"{rate:.1%}" for rate in grid.rates],
                                           y=[f"{share:.0%}" for share in grid.equity_shares],
                                           zmin=0, zmax=100, colorscale="Greens"))
                fig.update_layout(title=f"{horizon} years in retirement", xaxis_title="Starting withdrawal rate",
                                  yaxis_title="Equity share", height=270)
                st.plotly_chart(fig, width="stretch")
        st.caption(f"{grid.scope} · {grid.paths_per_cell or 'deterministic'} paths per cell. Initial withdrawal rate is a share of corpus at retirement.")
    notices(base)
