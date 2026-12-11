"""Base EDA tool plugin interface and shared subprocess execution helper."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
import shutil
import subprocess
from typing import Any, Dict, List, Literal

from goalhammer.exceptions import ConfigValidationError, ToolUnavailableError
from goalhammer.schemas.pdk import TechSpec


@dataclass(frozen=True)
class RawToolResult:
    """Raw output from an EDA tool execution."""

    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False


class BaseToolPlugin(ABC):
    """Abstract base class for EDA tool plugins (Hammer Action taxonomy)."""

    action_name: Literal["lint", "sim", "formal", "synthesis", "par", "timing", "drc", "lvs"]
    tool_name: str

    @abstractmethod
    def validate_params(self, params: Dict[str, Any], pdk: TechSpec) -> None:
        """Validate parameters against PDK bounds; raise ConfigValidationError on violation."""

    @abstractmethod
    def render_script(self, params: Dict[str, Any], pdk: TechSpec, work_dir: str) -> str:
        """Render deterministic Tcl / Shell / SBY script and return its path."""

    @abstractmethod
    def execute(self, script_path: str, timeout_sec: int) -> RawToolResult:
        """Execute whitelisted binary without shell=True, supporting timeout kill."""

    @abstractmethod
    def parse_metrics(self, raw_result: RawToolResult, pdk: TechSpec) -> Dict[str, Any]:
        """Parse tool-native output into structured metrics."""

    @staticmethod
    def _run_binary(cmd: List[str], timeout_sec: int, cwd: str | None = None) -> RawToolResult:
        if not cmd or shutil.which(cmd[0]) is None:
            raise ToolUnavailableError(f"Required EDA tool '{cmd[0] if cmd else ''}' is unavailable.")
        try:
            proc = subprocess.run(
                cmd,
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                shell=False,
                check=False,
            )
            return RawToolResult(returncode=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)
        except subprocess.TimeoutExpired as exc:
            return RawToolResult(
                returncode=124,
                stdout=exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""),
                stderr=exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or ""),
                timed_out=True,
            )

    @staticmethod
    def _check_tunable_bounds(params: Dict[str, Any], pdk: TechSpec) -> None:
        for key, (low, high) in pdk.tunable_bounds.items():
            if key in params:
                val = params[key]
                if not isinstance(val, (int, float)) or isinstance(val, bool) or not (low <= float(val) <= high):
                    raise ConfigValidationError(f"Parameter '{key}'={val} out of bounds [{low}, {high}].")
