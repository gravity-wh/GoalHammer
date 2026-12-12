"""MiniSweKernel: minimal linear message loop with single-Bash-action execution."""

from __future__ import annotations

import re
import shlex
from typing import Callable, List, Optional

from goalhammer.core.prompt_builder import PromptAssembler
from goalhammer.core.sandbox import SandboxRunner

_BASH_BLOCK_RE = re.compile(r"```bash\s*\n(.*?)```", re.DOTALL)


class MiniSweKernel:
    """Minimalist agent kernel maintaining linear messages and executing single bash actions."""

    def __init__(
        self,
        sandbox: SandboxRunner,
        prompt_assembler: PromptAssembler,
        llm_fn: Optional[Callable[[List[dict]], str]] = None,
        work_dir: str = ".",
    ) -> None:
        self.sandbox = sandbox
        self.prompt_assembler = prompt_assembler
        self.llm_fn = llm_fn
        self.work_dir = work_dir
        self.messages: List[dict] = []

    def init_session(self, static_prefix: List[dict]) -> None:
        self.messages = list(static_prefix)

    def parse_bash_action(self, reply: str) -> Optional[List[str]]:
        """Extract single fenced ```bash ... ``` command into argv list."""
        match = _BASH_BLOCK_RE.search(reply)
        if not match:
            return None
        cmd_text = match.group(1).strip()
        if not cmd_text:
            return None
        return shlex.split(cmd_text)

    def step(self, dynamic_suffix: dict) -> str:
        """Append dynamic suffix, invoke LLM if configured, and execute any bash action."""
        self.messages.append(dynamic_suffix)
        if self.llm_fn is None:
            return ""
        reply = self.llm_fn(self.messages)
        self.messages.append({"role": "assistant", "content": reply})

        argv = self.parse_bash_action(reply)
        if argv:
            self.sandbox.run(argv, cwd=self.work_dir, shell=False)
        return reply
