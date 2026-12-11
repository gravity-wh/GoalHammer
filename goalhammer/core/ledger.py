"""BudgetLedger: ARES patience counter, token/USD ledger, and circuit breaker."""

from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Literal, Optional

from goalhammer.memory.trajectory import redact_secrets
from goalhammer.schemas.goal import GoalConfig


class BudgetLedger:
    """Track LLM cost, turns, wall-clock time, and ARES patience escalation."""

    def __init__(self, goal: GoalConfig, trace_path: str = "trace.jsonl") -> None:
        self.goal = goal
        self.trace_path = Path(trace_path)
        self.trace_path.parent.mkdir(parents=True, exist_ok=True)
        self.start_time = time.monotonic()
        self.turns = 0
        self.total_cost_usd = 0.0
        self.total_input_tokens = 0
        self.total_output_tokens = 0
        self.stagnation_count = 0

    def record_llm_call(
        self, model: str, input_tokens: int, output_tokens: int, cost_usd: float
    ) -> None:
        """Persist sanitized LLM call record to trace.jsonl immediately."""
        self.turns += 1
        self.total_input_tokens += input_tokens
        self.total_output_tokens += output_tokens
        self.total_cost_usd += cost_usd
        entry = {
            "turn": self.turns,
            "model": redact_secrets(model),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": cost_usd,
            "total_cost_usd": self.total_cost_usd,
        }
        with self.trace_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")

    def update_patience(self, improved: bool) -> Literal["medium", "high"]:
        """Escalate reasoning effort to 'high' when stagnation reaches patience_threshold."""
        if improved:
            self.stagnation_count = 0
            return "medium"
        self.stagnation_count += 1
        if self.stagnation_count >= self.goal.patience_threshold:
            return "high"
        return "medium"

    def check_circuit_breaker(self) -> Optional[str]:
        """Return trigger reason if wall-clock, max_turns, or USD budget is exhausted."""
        elapsed = time.monotonic() - self.start_time
        if elapsed >= self.goal.wall_clock_limit_sec:
            return f"wall_clock_limit_sec ({self.goal.wall_clock_limit_sec}s) exceeded"
        if self.turns >= self.goal.max_turns:
            return f"max_turns ({self.goal.max_turns}) reached"
        if self.total_cost_usd >= self.goal.budget_limit_usd:
            return f"budget_limit_usd (${self.goal.budget_limit_usd:.2f}) reached"
        return None
