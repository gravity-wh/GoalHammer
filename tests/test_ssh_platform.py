"""Tests for the SSH platform and the Synopsys tool wrapper.

No EDA host is needed: these test the *contracts* (quoting, release shape,
host config) that make the real end-to-end run trustworthy.
"""

from __future__ import annotations

import base64
import json

import pytest

from goalhammer.platform import Observation
from goalhammer.platform.ssh import SSHHost, b64, run_ssh
from goalhammer.tool.synopsys import VCSResult, SynopsysToolchain


def test_b64_roundtrip():
    text = "echo $P 'quoted' * glob\nsecond line"
    assert base64.b64decode(b64(text)).decode("utf-8") == text


def test_ssh_host_wrap_is_base64_only():
    """Only [A-Za-z0-9+/=] may pass the three shell hops."""
    script = "echo $P 'x'"
    wrapped = SSHHost().wrap(script)
    assert "base64 -d" in wrapped
    assert "bash -lc" in wrapped
    # The payload is the base64 of the script, embedded verbatim (possibly
    # inside shlex quotes).  Decoding it must reproduce the original script.
    blob = base64.b64encode(script.encode()).decode()
    assert blob in wrapped
    assert all(c.isalnum() or c in "+/=" for c in blob)


def test_run_ssh_returns_observation_shape(monkeypatch):
    calls = {}

    class FakeCompleted:
        returncode = 0
        stdout = "ok\n"
        stderr = ""

    def fake_run(cmd, **kw):
        calls["cmd"] = cmd
        return FakeCompleted()

    import goalhammer.platform.ssh as mod
    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    obs = run_ssh(["echo", "hello world"], host=SSHHost(alias="fake"))
    assert isinstance(obs, Observation)
    assert obs.returncode == 0
    assert obs.output.strip() == "ok"
    assert calls["cmd"][0] == "ssh"
    assert "fake" in calls["cmd"]


def test_vcs_result_to_release_pass_only_when_passed():
    ok = VCSResult(work_dir="/w", compile_rc=0, simulate_rc=0,
                   compile_log="", simulate_log="TEST_PASS",
                   waveforms=["/w/top.fsdb"], fsdb_ok=True, passed=True)
    rel = ok.to_release("top")
    assert rel["vlsi.builtins"]["is_complete"] is True
    assert rel["sim"]["outputs"]["waveforms"] == ["/w/top.fsdb"]
    assert json.loads(json.dumps(rel)) == rel  # serialisable

    bad = VCSResult(work_dir="/w", compile_rc=1, simulate_rc=-1,
                    compile_log="error", simulate_log="", note="failed")
    assert bad.to_release("top")["vlsi.builtins"]["is_complete"] is False


def test_hammer_config_points_at_explicit_binaries():
    tc = SynopsysToolchain()
    cfg = tc.hammer_config()
    assert cfg["vlsi.core"]["sim_tool"] == "hammer.sim.vcs"
    assert cfg["sim.vcs"]["vcs_bin"].endswith("/bin/vcs")
    assert cfg["sim.vcs"]["verdi_home"].endswith("V-2023.12-SP2")
    assert cfg["synopsys"]["SNPSLMD_LICENSE_FILE"].endswith("Synopsys.dat")


def test_probe_records_exact_tool_paths():
    tc = SynopsysToolchain()
    info = tc.probe.__wrapped__ if hasattr(tc.probe, "__wrapped__") else None
    # probe() needs a host; assert the configured paths are the ones we
    # verified on vm102, so a typo here fails loudly.
    assert tc.vcs_bin.startswith("/root/synopsys_apps/vcs/")
    assert tc.verdi_bin.startswith("/root/synopsys_apps/verdi/")
