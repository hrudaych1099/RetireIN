"""Print the five reproducible acceptance runs as structured JSON."""

import json
from math import isfinite, sqrt
from time import perf_counter

import numpy as np

from retirein.engine.montecarlo import simulate
from retirein.engine.rules_loader import load_rules
from retirein.engine.scenarios import run_plan

from .personas import BENCHMARK_SETTINGS, evaluation_personas


def results() -> dict:
    rules = load_rules()
    rows = []
    for persona, plan in evaluation_personas().items():
        result = run_plan(plan, rules)
        settings = BENCHMARK_SETTINGS
        start = perf_counter()
        risk = simulate(plan, rules, settings, np.random.default_rng(settings.seed))
        runtime = perf_counter() - start
        p = risk.success_probability
        baseline = (
            run_plan(plan.model_copy(update={"emergencies": []}), rules)
            if plan.emergencies else result
        )
        final = result.retirement.balances[-1]
        monthly = plan.retirement_month
        funded = result.funded_ratio
        finite_ages = risk.depletion_ages[np.isfinite(risk.depletion_ages)]
        rows.append({
            "persona": persona,
            "retirement_age": plan.profile.retirement_age,
            "horizon_age": plan.age_at_month(plan.horizon_month),
            "retirement_month_from_start": monthly,
            "projected_nominal_inr": round(result.projected_corpus),
            "projected_real_inr": round(result.projected_corpus / result.accumulation.deflator[-1]),
            "required_nominal_inr": round(result.required_corpus),
            "required_real_inr": round(result.required_corpus / result.accumulation.deflator[-1]),
            "funded_ratio": round(funded, 5) if isfinite(funded) else None,
            "deterministic_success": bool(result.retirement.success),
            "deterministic_depletion_age": result.retirement.depletion_age,
            "deterministic_terminal_inr": round(float(final)),
            "without_emergency_depletion_age": baseline.retirement.depletion_age,
            "mc_success": p,
            "mc_binomial_se_percentage_points": 100 * sqrt(p * (1 - p) / settings.paths),
            "mc_median_depletion_age_among_failures": (
                float(np.median(finite_ages)) if finite_ages.size else None
            ),
            "mc_median_terminal_nominal_inr": round(float(np.median(risk.final_balances))),
            "mc_p10_terminal_nominal_inr": round(float(np.percentile(risk.final_balances, 10))),
            "mc_runtime_seconds": round(runtime, 3),
            "mc_scope": list(risk.scope),
            "warnings": list(dict.fromkeys((*result.warnings, *risk.warnings))),
        })
    return {
        "rule_version": rules.version,
        "rules_needing_verification": list(rules.warnings),
        "paths_per_persona": BENCHMARK_SETTINGS.paths,
        "seed": BENCHMARK_SETTINGS.seed,
        "personas": rows,
    }


if __name__ == "__main__":
    print(json.dumps(results(), indent=2, ensure_ascii=True, allow_nan=False))
