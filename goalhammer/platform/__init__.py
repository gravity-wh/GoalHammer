"""Small platform layer: run one command, return a structured observation.

The agent never keeps a shell alive.  Every call is a fresh subprocess, which
makes the loop resumable and the failure mode boring (a timeout, not a hung
pty).  On Windows - the authoring machine - the EDA tools are not present, so
the local platform is mostly used for `--nop` smoke runs and for `gh doctor`.
Remote execution (ssh to the EDA host) is a later addition; the interface is
already the shape it needs to be.
"""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional, Sequence


@dataclass(frozen=True)
class Observation:
    command: str
    returncode: int
    output: str
    seconds: float
    timed_out: bool = False

    def as_dict(self) -> Dict[str, Any]:
        return {
            "command": self.command,
            "returncode": self.returncode,
            "output": self.output,
            "seconds": round(self.seconds, 3),
            "timed_out": self.timed_out,
        }


def run_local(
    argv: Sequence[str],
    *,
    cwd: Optional[str] = None,
    timeout_s: int = 3600,
    env: Optional[Mapping[str, str]] = None,
    max_output: int = 12000,
) -> Observation:
    """Run argv once.  Output is truncated in the middle, not the tail.

    Truncating the tail would throw away the error line, which is the one thing
    the agent needs from a failed EDA run.  Keeping head and tail and eliding
    the middle is the same rule `nano.yaml`'s observation template uses.
    """
    started = time.time()
    full_env = dict(os.environ)
    if env:
        full_env.update(env)
    try:
        proc = subprocess.run(
            list(argv),
            cwd=cwd or None,
            env=full_env,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout_s,
        )
        rc, out, timed = proc.returncode, proc.stdout or "", False
    except subprocess.TimeoutExpired as exc:
        rc = -1
        out = exc.output or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        timed = True
    except FileNotFoundError as exc:
        rc, out, timed = 127, "%s: %s" % (argv[0] if argv else "?", exc), False

    if len(out) > max_output:
        head, tail = max_output // 3, max_output // 3
        out = out[:head] + "\n...[%d chars elided]...\n" % (len(out) - head - tail) + out[-tail:]

    return Observation(
        command=" ".join(argv),
        returncode=rc,
        output=out,
        seconds=time.time() - started,
        timed_out=timed,
    )


#: Signature the agent loop expects from any platform (local, ssh, container).
RunFn = "callable(argv, cwd=..., timeout_s=...) -> Observation"

__all__ = ["Observation", "run_local", "RunFn"]
