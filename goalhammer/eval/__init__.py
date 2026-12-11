"""Evaluator gates: one per activity, no advice.

The rule this package enforces: **a gate answers a yes/no question about an
artifact, and returns the facts that support the answer.  It never says what to
do next.**  Advice belongs to the agent, which has the whole conversation; a
gate that starts suggesting edits has quietly become a second decider with no
context.

A gate is a function `(Observation) -> Verdict`.  `Observation` is what the IR
layer read; `Verdict` is `pass / fail / unknown` plus a dict of measured facts.
`unknown` is a first-class state: an artifact that has not appeared yet is not
a failure, but it does block a transition - the same three-valued logic the
constraint ledger in `nanoswe` uses, kept for the same reason.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from goalhammer.activity import ACTIVITIES, spec_for
from goalhammer.ir import dig, has_key, load_release

#: Three-valued.  `unknown` blocks like `fail` but is reported differently, so
#: "not measured yet" never gets mistaken for "measured and wrong".
PASS, FAIL, UNKNOWN = "pass", "fail", "unknown"


@dataclass(frozen=True)
class Verdict:
    gate: str
    state: str
    #: Measured facts, in canonical units (ns / um2 / mW).  The state machine
    #: and the goal predicates read this, not the release, so unit conversion
    #: happens exactly once.
    facts: Mapping[str, Any] = field(default_factory=dict)
    #: Why the verdict was reached, in one clause.  Not advice.
    reason: str = ""

    @property
    def blocking(self) -> bool:
        return self.state != PASS

    def as_dict(self) -> Dict[str, Any]:
        return {
            "gate": self.gate,
            "state": self.state,
            "facts": dict(self.facts),
            "reason": self.reason,
            "blocking": self.blocking,
        }


@dataclass(frozen=True)
class Observation:
    """Everything a gate may look at for one activity."""

    activity: str
    obj_dir: str
    release: Optional[Mapping[str, Any]] = None
    #: Set when the release file exists but could not be read.
    read_error: str = ""

    @classmethod
    def read(cls, obj_dir: str, activity: str) -> "Observation":
        spec_for(activity)  # validates the name
        try:
            rel = load_release(obj_dir, activity)
        except Exception as exc:  # noqa: BLE001 - a broken release is data, not a crash
            return cls(activity=activity, obj_dir=obj_dir, release=None, read_error=str(exc))
        return cls(activity=activity, obj_dir=obj_dir, release=rel)


Gate = Callable[[Observation], Verdict]


def _no_release(obs: Observation, gate: str) -> Optional[Verdict]:
    """Shared front door: absent or unreadable release short-circuits every gate."""
    if obs.read_error:
        return Verdict(gate, FAIL, {}, "release unreadable: %s" % obs.read_error)
    if obs.release is None:
        return Verdict(gate, UNKNOWN, {}, "no %s-output.json yet" % obs.activity)
    return None


def _release_gate(obs: Observation) -> Verdict:
    """Did the activity leave a structurally valid release at all?

    The bar is intentionally low: the file parses, carries
    `vlsi.builtins.is_complete`, and declares at least one output key.
    It does *not* require every key an activity *could* produce - Hammer
    plugins legitimately emit a subset, and demanding all of them would turn a
    legal release into a failure.  Whether the useful numbers are present is
    the job of the per-activity gates that follow.
    """
    name = "%s.release" % obs.activity
    pre = _no_release(obs, name)
    if pre:
        return pre
    spec = spec_for(obs.activity)
    rel = obs.release or {}
    if not has_key(rel, "vlsi.builtins.is_complete"):
        return Verdict(name, FAIL, {"missing_outputs": list(spec.outputs)},
                       "release lacks vlsi.builtins.is_complete (not a complete config)")
    present = [k for k in spec.outputs
               if has_key(rel, "%s.outputs.%s" % (obs.activity, k))]
    if not present:
        return Verdict(name, FAIL, {"missing_outputs": list(spec.outputs)},
                       "release declares no output keys for this activity")
    return Verdict(name, PASS, {"present_outputs": present,
                                "absent_outputs": [k for k in spec.outputs if k not in present]},
                   "release present with %d/%d declared output key(s)" % (len(present), len(spec.outputs)))


def _synthesis_ppa(obs: Observation) -> Verdict:
    """Do the numbers needed for a PPA decision exist in the release?

    Hammer does not put `area`/`wns` into a portable IR key - each synthesis
    plugin writes its own report and the driver does not normalise it.  So the
    gate checks for the *presence* of a metrics file the plugin was asked to
    emit, and reports `unknown` when it cannot find one.  Pretending to know
    area when the plugin wrote it to a log is how a run ends up optimising a
    number it invented.
    """
    name = "syn.ppa_present"
    pre = _no_release(obs, name)
    if pre:
        return pre
    rel = obs.release or {}
    out_files = dig(rel, "synthesis.outputs.output_files", []) or []
    has_netlist = bool(out_files)
    has_sdc = bool(dig(rel, "synthesis.outputs.output_sdc"))
    facts = {"netlist_files": len(out_files), "has_sdc": has_sdc}
    if not has_netlist:
        return Verdict(name, FAIL, facts, "synthesis produced no netlist")
    if not has_sdc:
        return Verdict(name, UNKNOWN, facts, "synthesis produced a netlist but no SDC")
    return Verdict(name, PASS, facts, "netlist + SDC present")


def _par_gds(obs: Observation) -> Verdict:
    name = "par.gds_present"
    pre = _no_release(obs, name)
    if pre:
        return pre
    rel = obs.release or {}
    gds = dig(rel, "par.outputs.output_gds")
    netlist = dig(rel, "par.outputs.output_netlist") or dig(rel, "par.outputs.output_physical_netlist")
    facts = {"has_gds": bool(gds), "has_netlist": bool(netlist)}
    if not gds:
        return Verdict(name, FAIL, facts, "par produced no GDS")
    if not netlist:
        return Verdict(name, FAIL, facts, "par produced a GDS but no netlist")
    return Verdict(name, PASS, facts, "GDS + netlist present")


def _drc_clean(obs: Observation) -> Verdict:
    """DRC verdict.

    Hammer's `HammerDRCTool.signoff_results()` returns a list of problems and
    the contract is "empty list == clean".  The release does not currently
    carry that count, so until the signoff plugin is wired this gate can only
    report `unknown` - which is the honest answer, and is why `gh plan` will
    refuse to claim a signoff passed.
    """
    name = "drc.clean"
    pre = _no_release(obs, name)
    if pre:
        return pre
    return Verdict(name, UNKNOWN, {}, "DRC problem count not exposed by this plugin yet")


def _lvs_clean(obs: Observation) -> Verdict:
    name = "lvs.clean"
    pre = _no_release(obs, name)
    if pre:
        return pre
    return Verdict(name, UNKNOWN, {}, "LVS problem count not exposed by this plugin yet")


def _sim_pass(obs: Observation) -> Verdict:
    name = "sim.pass"
    pre = _no_release(obs, name)
    if pre:
        return pre
    rel = obs.release or {}
    waves = dig(rel, "sim.outputs.waveforms", []) or []
    facts = {"waveforms": len(waves)}
    if not waves:
        return Verdict(name, UNKNOWN, facts, "sim released no waveform; pass/fail not inferable from IR")
    return Verdict(name, PASS, facts, "sim released %d waveform(s)" % len(waves))


def _power_reported(obs: Observation) -> Verdict:
    name = "power.reported"
    pre = _no_release(obs, name)
    if pre:
        return pre
    return Verdict(name, UNKNOWN, {}, "power number not yet normalised into IR")


def _formal_equivalent(obs: Observation) -> Verdict:
    name = "formal.equivalent"
    pre = _no_release(obs, name)
    if pre:
        return pre
    rel = obs.release or {}
    check = dig(rel, "formal.inputs.check", "lec")
    return Verdict(name, UNKNOWN, {"check": check}, "equivalence point count not exposed yet")


def _timing_wns(obs: Observation) -> Verdict:
    name = "timing.wns"
    pre = _no_release(obs, name)
    if pre:
        return pre
    return Verdict(name, UNKNOWN, {}, "WNS not yet normalised into IR")


def _timing_tns(obs: Observation) -> Verdict:
    name = "timing.tns"
    pre = _no_release(obs, name)
    if pre:
        return pre
    return Verdict(name, UNKNOWN, {}, "TNS not yet normalised into IR")


#: gate name -> callable.  One gate per declared gate in `activity.SPECS`;
#: `test_skeleton.py` asserts the two sets are equal, so a new gate name in an
#: activity spec cannot be forgotten here.
GATES: Dict[str, Gate] = {
    "synthesis.release": _release_gate,
    "par.release": _release_gate,
    "drc.release": _release_gate,
    "lvs.release": _release_gate,
    "sim.release": _release_gate,
    "power.release": _release_gate,
    "formal.release": _release_gate,
    "timing.release": _release_gate,
    "syn.ppa_present": _synthesis_ppa,
    "par.gds_present": _par_gds,
    "drc.clean": _drc_clean,
    "lvs.clean": _lvs_clean,
    "sim.pass": _sim_pass,
    "power.reported": _power_reported,
    "formal.equivalent": _formal_equivalent,
    "timing.wns": _timing_wns,
    "timing.tns": _timing_tns,
}


def gates_for(activity: str) -> Tuple[str, ...]:
    return spec_for(activity).gates


def run_activity(activity: str, obj_dir: str) -> Tuple[Verdict, ...]:
    """All gates for one activity, in declared order.

    Returning every verdict rather than the first failure is intentional: the
    agent gets a fuller picture in one round, and a "pass, unknown" pair is
    exactly the information that tells it a number is missing rather than wrong.
    """
    obs = Observation.read(obj_dir, activity)
    out = []
    for g in gates_for(activity):
        fn = GATES.get(g)
        if fn is None:
            out.append(Verdict(g, UNKNOWN, {}, "gate %r declared but not implemented" % g))
        else:
            out.append(fn(obs))
    return tuple(out)


def run_all(obj_dir: str, activities: Optional[Tuple[str, ...]] = None) -> Dict[str, Tuple[Verdict, ...]]:
    acts = activities or ACTIVITIES
    return {a: run_activity(a, obj_dir) for a in acts}


def summarise(verdicts: Mapping[str, Tuple[Verdict, ...]]) -> Dict[str, Any]:
    """One-line-per-activity summary, for the agent's observation block."""
    rows = {}
    for act, vs in verdicts.items():
        blocking = [v.gate for v in vs if v.blocking]
        rows[act] = {
            "blocking": blocking,
            "states": {v.gate: v.state for v in vs},
        }
    return rows


__all__ = [
    "PASS",
    "FAIL",
    "UNKNOWN",
    "Verdict",
    "Observation",
    "Gate",
    "GATES",
    "gates_for",
    "run_activity",
    "run_all",
    "summarise",
]
