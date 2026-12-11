"""MiniSweKernel: minimal linear message loop with single-Bash-action execution."""

from __future__ import annotations

from typing import Callable, List, Optional

from goalhammer.core.prompt_builder import PromptAssembler
from goalhammer.core.sandbox import SandboxRunner


class MiniSweKernel:
    """Minimalist agent kernel maintaining linear messages and executing actions."""

    def __init__(
        self,
        sandbox: SandboxRunner,
        prompt_assembler: PromptAssembler,
        llm_fn: Optional[Callable[[List[dict]], str]] = None,
    ) -> None:
        self.sandbox = sandbox
        self.prompt_assembler = prompt_assembler
        self.llm_fn = llm_fn
        self.messages: List[dict] = []

    def init_session(self, static_prefix: List[dict]) -> None:
        self.messages = list(static_prefix)

    def step(self, dynamic_suffix: dict) -> str:
        """Append dynamic suffix, invoke LLM if configured, and return action text."""
        self.messages.append(dynamic_suffix)
        if self.llm_fn is None:
            return ""
        reply = self.llm_fn(self.messages)
        self.messages.append({"role": "assistant", "content": reply})
        return reply
