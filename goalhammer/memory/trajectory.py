"""TrajectoryRecorder: append-only JSONL trajectory log with secret redaction."""

from __future__ import annotations

from pathlib import Path
import re
from typing import List, Optional

from goalhammer.schemas.memory import TrajectoryStep

_SECRET_PATTERN = re.compile(
    r"(sk-[A-Za-z0-9_-]{12,}|AIza[0-9A-Za-z_-]{20,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})"
)


def redact_secrets(text: str) -> str:
    return _SECRET_PATTERN.sub("[REDACTED]", text)


class TrajectoryRecorder:
    """Persist semi-Markov trajectory steps to trajectory.jsonl."""

    def __init__(self, trace_path: str) -> None:
        self.trace_path = Path(trace_path)
        self.trace_path.parent.mkdir(parents=True, exist_ok=True)

    def append_step(self, step: TrajectoryStep) -> None:
        """Redact sensitive tokens and append a single TrajectoryStep as JSONL."""
        sanitized = step.model_copy(
            update={
                "action_diff_summary": redact_secrets(step.action_diff_summary),
                "diagnostic": step.diagnostic.model_copy(
                    update={"compressed_summary": redact_secrets(step.diagnostic.compressed_summary)}
                ),
            }
        )
        with self.trace_path.open("a", encoding="utf-8") as fh:
            fh.write(sanitized.model_dump_json() + "\n")

    def load_episode(self, parent_commit_filter: Optional[str] = None) -> List[TrajectoryStep]:
        """Load recorded steps in chronological order, optionally filtered by parent_commit."""
        if not self.trace_path.exists():
            return []
        steps: List[TrajectoryStep] = []
        for line in self.trace_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            step = TrajectoryStep.model_validate_json(line)
            if parent_commit_filter is None or step.parent_commit == parent_commit_filter:
                steps.append(step)
        return steps
