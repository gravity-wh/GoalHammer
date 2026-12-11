"""Agent core: deliberately the smallest thing that can work.

This is intentionally **not written yet**.  Two reasons, both practical:

1. Per the design, the agent is a mini-swe-style loop: one bash action per
   turn, linear messages, no tool-calling API.  That loop is ~120 lines, and it
   is only worth writing once the state machine's transition table exists -
   because the agent's system prompt is generated *from* the current layer, and
   the layer vocabulary is not final.
2. Writing it now would produce a prompt that names layers ("L0", "L3e", ...)
   that the user's table will rename.  Prompt text that has to be rewritten is
   worse than prompt text that does not exist yet.

What is fixed here is the *interface* the loop will satisfy, so the CLI and the
tests can be written against it today:

    class Agent:
        def run(self, task: str, *, max_steps: int = 60) -> Result

Every turn: `model.query(messages)` -> one fenced command -> execute via a
stateless subprocess -> append observation -> repeat.  No state lives in the
shell; the shell is a pure function of the command string.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional

#: Size cap from the design doc.  A number, not an aspiration, because this
#: module's whole value is that it stays readable in one screen.
MAX_LINES = 200


@dataclass
class Result:
    exit_status: str
    submission: str = ""
    steps: int = 0
    extra: Dict[str, Any] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.extra is None:
            self.extra = {}


def build_system_prompt(*, cwd: str, goal_notes: str, layer: str, allowed: List[str], blocked: List[str]) -> str:
    """Compose the per-turn system block.

    Kept as a pure function so that the prompt is testable and diffable.  The
    content is intentionally about *boundaries*, not about method: telling the
    model which layer it is in and what is forbidden is enough; telling it how
    to fix RTL would just add tokens the model already knows.
    """
    return "\n".join(
        [
            "You are a digital IC design agent working in a bash-only loop.",
            "Working directory: %s" % cwd,
            "Current layer: %s" % layer,
            "Allowed: %s" % (", ".join(allowed) or "(none)"),
            "Blocked: %s" % (", ".join(blocked) or "(none)"),
            "",
            goal_notes.strip(),
            "",
            "Reply with exactly one fenced command:",
            "```bash",
            "<command>",
            "```",
        ]
    )


Platform = Callable[[str, int], Mapping[str, Any]]


class Agent:  # pragma: no cover - placeholder
    """Placeholder.  See module docstring for why it is empty."""

    def __init__(self, platform: Platform, prompt_fn=build_system_prompt):
        self.platform = platform
        self.prompt_fn = prompt_fn

    def run(self, task: str, *, max_steps: int = 60) -> Result:
        raise NotImplementedError(
            "agent loop lands after the transition table; see goalhammer/agent/__init__.py"
        )


__all__ = ["MAX_LINES", "Result", "Agent", "Platform", "build_system_prompt"]
