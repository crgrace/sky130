"""Dynamic latched comparator regeneration delay metrics."""

from __future__ import annotations


def analyze_comparator_delays(
    overdrive_mv: list[float],
    delay_ps: list[float],
    budget_ps: float = 1500.0,
) -> dict:
    return {
        "overdrive_mV": overdrive_mv,
        "regen_delay_ps": [round(x, 1) for x in delay_ps],
        "worst_delay_ps": round(max(delay_ps), 1),
        "pass_budget": bool(max(delay_ps) < budget_ps),
    }
