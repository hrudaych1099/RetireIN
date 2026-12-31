"""Monthly nominal cash targets for retirement withdrawal policies."""

from __future__ import annotations

from dataclasses import dataclass

from .schemas import Strategy


@dataclass(frozen=True)
class StrategyState:
    opening_corpus: float
    balance: float
    expense: float
    income: float
    deflator: float
    retirement_deflator: float
    previous_balance: float | None = None
    cash_balance: float = 0.0
    debt_balance: float = 0.0
    essential_expense: float = 0.0
    previous_year_return: float | None = None


class WithdrawalStrategy:
    def __init__(self, config: Strategy) -> None:
        self.config = config
        self._guardrail_real: float | None = None
        self._high_water: float = 0.0
        self._annual_budget: float = 0.0
        self._guardrail_nominal: float = 0.0
        self._last_deflator: float = 1.0

    def step(self, state: StrategyState, t: int) -> float:
        """Return a nonnegative cash target before selecting accounts."""
        config = self.config
        net_need = max(0.0, state.expense - state.income)
        opening_target = (
            config.target_monthly_spend
            if config.target_monthly_spend is not None
            else state.opening_corpus * config.initial_withdrawal_rate / 12
        )
        inflation = state.deflator / max(state.retirement_deflator, 1e-12)
        if config.kind == "expense_driven":
            return net_need
        if config.kind == "fixed_real":
            return max(0.0, opening_target * inflation)
        if config.kind == "fixed_percentage":
            if t % 12 == 0:
                self._annual_budget = max(0.0, state.balance * config.initial_withdrawal_rate)
            return self._annual_budget / 12
        if config.kind == "guardrails":
            if self._guardrail_real is None:
                self._guardrail_real = opening_target
                self._guardrail_nominal = opening_target
                self._last_deflator = state.deflator
            if t and t % 12 == 0 and state.opening_corpus > 0:
                if not (config.guardrail_skip_inflation_after_loss and (state.previous_year_return or 0) < 0):
                    self._guardrail_nominal *= state.deflator / max(self._last_deflator, 1e-12)
                self._last_deflator = state.deflator
                current_rate = 12 * self._guardrail_nominal / max(state.balance, 1e-12)
                upper = config.initial_withdrawal_rate * (1 + config.guardrail_band)
                lower = config.initial_withdrawal_rate * (1 - config.guardrail_band)
                if current_rate > upper:
                    self._guardrail_nominal *= 1 - config.guardrail_adjustment
                elif current_rate < lower:
                    self._guardrail_nominal *= 1 + config.guardrail_adjustment
            return max(0.0, self._guardrail_nominal)
        if config.kind == "bucket":
            self._high_water = max(self._high_water, state.balance)
            return net_need
        if config.kind == "floor_upside":
            floor = max(0.0, state.essential_expense - state.income)
            upside = max(0.0, opening_target * inflation - floor)
            return floor + min(upside, max(0.0, state.balance * config.initial_withdrawal_rate / 12 - floor))
        raise ValueError(f"Unknown strategy: {config.kind}")


def make_strategy(config: Strategy) -> WithdrawalStrategy:
    return WithdrawalStrategy(config)
