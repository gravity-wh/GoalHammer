"""Run Hammer/EDA commands on a remote host over ssh.

Why base64?  A command travels through three shells on this setup:
Windows git-bash -> ssh -> the remote login shell.  A ``$P`` variable, a
``*`` glob or a nested quote is eaten by one of them, and the failure mode is
silent (empty output, rc 0).  Encoding the payload means only
``[A-Za-z0-9+/=]`` passes through the quote parser.  This is the same
protocol ``nano-ic-agent/src/nanoswe/eda/remote.py`` uses in production.

The remote side needs only bash + coreutils + base64.  No agent code, no
Hammer install on the *calling* machine: hammer-vlsi lives on the EDA host.

``run_ssh`` returns the same :class:`~goalhammer.platform.Observation` as
``run_local``, so a caller can swap the transport without changing shape.
"""

from __future__ import annotations

import base64
import shlex
import subprocess
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence

from goalhammer.platform import Observation

DEFAULT_ALIAS = "vm102-bridge"

#: BatchMode is essential: a missing key must be an error, never a password
#: prompt that hangs the agent loop.
_BASE_OPTS = (
    "-o", "BatchMode=yes",
    "-o", "StrictHostKeyChecking=no",
    "-o", "ConnectTimeout=10",
    "-o", "ServerAliveInterval=30",
    "-o", "ServerAliveCountMax=4",
    "-o", "LogLevel=ERROR",
)


@dataclass(frozen=True)
class SSHHost:
    """One EDA machine, identified by an ssh config alias."""

    alias: str = DEFAULT_ALIAS
    python: str = "/root/eda-venvs/hammer/bin/python"
    #: Login shell so /etc/profile.d exports (Synopsys PATH/license) apply.
    login_shell: bool = True

    def wrap(self, script: str) -> str:
        blob = base64.b64encode(script.encode("utf-8")).decode("ascii")
        inner = "base64 -d <<'__GH__' | bash -s\n%s\n__GH__" % blob
        return "bash -lc " + shlex.quote(inner) if self.login_shell else inner


def b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _truncate(text: str, max_output: int) -> str:
    """Keep head and tail; the error line is usually in the tail."""
    if len(text) <= max_output:
        return text
    head, tail = max_output // 3, max_output // 3
    return text[:head] + "\n...[%d chars elided]...\n" % (len(text) - head - tail) + text[-tail:]


def run_script(
    script: str,
    *,
    host: SSHHost | None = None,
    timeout_s: int = 3600,
    max_output: int = 12000,
) -> Observation:
    """Run one bash script remotely and return a structured Observation.

    This is the primitive.  ``run_ssh`` builds a script from argv and calls it.
    The script's own exit code is preserved by ``bash -s``.
    """
    h = host or SSHHost()
    started = time.time()
    try:
        proc = subprocess.run(
            ["ssh", *_BASE_OPTS, h.alias, h.wrap(script)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout_s,
        )
        out = proc.stdout or ""
        # ssh notices (e.g. post-quantum warning) go to stderr.  Keep them
        # visible only on failure so they never pollute a successful result.
        if proc.returncode != 0 and proc.stderr:
            out += "\n[ssh stderr] " + proc.stderr
        rc, timed = proc.returncode, False
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        out += "\n[ssh timed out after %ds]" % timeout_s
        rc, timed = -1, True
    except FileNotFoundError as exc:
        return Observation(command="ssh " + h.alias, returncode=127,
                           output="ssh client not found: %s" % exc,
                           seconds=0.0, timed_out=False)

    return Observation(
        command="ssh %s -- <script %d bytes>" % (h.alias, len(script)),
        returncode=rc,
        output=_truncate(out, max_output),
        seconds=time.time() - started,
        timed_out=timed,
    )


def run_ssh(
    argv: Sequence[str],
    *,
    host: SSHHost | None = None,
    cwd: str = "",
    timeout_s: int = 3600,
    env: Optional[Mapping[str, str]] = None,
    max_output: int = 12000,
) -> Observation:
    """Run one argv remotely.  Quote each token once, then hand to bash -s."""
    command = shlex.join([str(a) for a in argv])
    lines: List[str] = []
    if env:
        lines.extend("export %s=%s" % (k, shlex.quote(str(v))) for k, v in env.items())
    if cwd:
        lines.append("cd %s || exit 96" % shlex.quote(cwd))
    lines.append(command)
    obs = run_script("\n".join(lines), host=host, timeout_s=timeout_s,
                     max_output=max_output)
    # Preserve the real command in the observation for logs / the agent loop.
    h = host or SSHHost()
    return Observation(
        command="ssh %s -- %s" % (h.alias, command),
        returncode=obs.returncode,
        output=obs.output,
        seconds=obs.seconds,
        timed_out=obs.timed_out,
    )


def push_bytes(data: bytes, remote_path: str, *,
               host: SSHHost | None = None, timeout_s: int = 300) -> Observation:
    """Ship a binary blob to the remote host.

    The blob goes on **stdin**, not in argv: a tarball of a design repo is
    megabytes, and every shell between here and the host has an argv length
    limit that it enforces by silently truncating.  base64 keeps the payload
    ASCII, so the CRLF that Windows ssh sometimes injects into stdin cannot
    corrupt it; the remote `tr -d '\\r'` is the belt to that suspenders.
    """
    h = host or SSHHost()
    blob = base64.b64encode(data)
    cmd = "tr -d '\\r' | base64 -d > %s" % shlex.quote(remote_path)
    started = time.time()
    try:
        proc = subprocess.run(
            ["ssh", *_BASE_OPTS, h.alias, cmd],
            input=blob, capture_output=True, timeout=timeout_s,
        )
        out = (proc.stdout or b"").decode("utf-8", "replace")
        err = (proc.stderr or b"").decode("utf-8", "replace")
        if proc.returncode != 0 and err:
            out += "\n[ssh stderr] " + err
        rc = proc.returncode
    except subprocess.TimeoutExpired:
        out, rc = "[push timed out after %ds]" % timeout_s, -1
    return Observation(
        command="ssh %s -- push %d bytes -> %s" % (h.alias, len(data), remote_path),
        returncode=rc, output=out, seconds=time.time() - started,
        timed_out=rc == -1,
    )


def probe(host: SSHHost | None = None, timeout_s: int = 60) -> Dict[str, Any]:
    """Collect facts about the remote host in one round trip."""
    h = host or SSHHost()
    bindir = h.python.rsplit("/", 1)[0]
    script = f"""echo "--- identity ---"
hostname; whoami; uname -m
echo "--- python ---"
{h.python} -c "import sys; print(sys.version.split()[0])" 2>&1
echo "--- hammer ---"
PATH={shlex.quote(bindir)}:$PATH {h.python} -c "import hammer; print(hammer.__file__)" 2>&1
echo "--- hammer-vlsi bin ---"
ls -l {shlex.quote(bindir)}/hammer-vlsi 2>&1 || true
echo "--- tools ---"
for x in vcs verdi; do p=$(command -v $x 2>/dev/null) && echo "$x=$p" || echo "$x=MISSING"; done
echo "--- versions ---"
vcs -ID 2>&1 | grep -m1 'Compiler version' || true
verdi -ver 2>&1 | grep -m1 'Version' || true
echo "--- license ---"
echo "SNPSLMD_LICENSE_FILE=${{SNPSLMD_LICENSE_FILE:-UNSET}}"
"""
    obs = run_script(script, host=h, timeout_s=timeout_s, max_output=20000)
    return {"ok": obs.returncode == 0, "observation": obs.as_dict()}


__all__ = ["SSHHost", "run_script", "run_ssh", "push_bytes", "probe", "b64",
           "DEFAULT_ALIAS"]
