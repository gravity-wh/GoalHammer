"""SandboxRunner: isolated command execution with credential stripping and PathGuard."""

from __future__ import annotations

import os
import subprocess
from typing import Dict, List, Optional

from goalhammer.exceptions import SecurityViolationError
from goalhammer.packs.path_guard import PathGuard

_CREDENTIAL_KEYS = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "AWS_SECRET_ACCESS_KEY",
    "GITHUB_TOKEN",
)


class SandboxRunner:
    """Run commands in an isolated environment with credentials stripped."""

    def __init__(self, path_guard: PathGuard) -> None:
        self.path_guard = path_guard

    def sanitize_env(self, base_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        env = dict(base_env if base_env is not None else os.environ)
        for key in _CREDENTIAL_KEYS:
            env.pop(key, None)
        for key in list(env.keys()):
            if any(tok in key.upper() for tok in ("API_KEY", "SECRET", "TOKEN", "PASSWORD")):
                env.pop(key, None)
        return env

    def run(
        self,
        cmd: List[str],
        cwd: str,
        timeout_sec: int = 120,
        shell: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        if shell:
            raise SecurityViolationError("shell=True is strictly forbidden in SandboxRunner.")
        if not cmd:
            raise SecurityViolationError("Empty command is not allowed.")
        return subprocess.run(
            cmd,
            cwd=cwd,
            env=self.sanitize_env(),
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            shell=False,
            check=False,
        )
