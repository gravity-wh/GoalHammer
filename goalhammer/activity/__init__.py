"""The activity layer: exactly the eight verbs Hammer already speaks.

Why pin them here instead of discovering them at runtime?

* Hammer's `vlsi.core.*` keys are the only plugin selection point, so the set
  of activities is a *closed* vocabulary, not an open one.  Writing it down
  means a typo or a wishful ninth activity fails at import time instead of
  20 minutes into a run.
* The evaluator needs one gate per activity, and a gate is meaningless without
  knowing what IR keys the activity consumes and produces.  Those key names are
  copied from Hammer's own `config/defaults.yml` (see `_IR_KEYS` below), so this
  module is a *declaration*, not a second source of truth that can drift.
* The state machine (added later, from the user's transition table) will refer
  to activities by these names.  Keeping the enum stable is what lets the two
  modules be developed independently.

Nothing in this module imports Hammer.  That is on purpose: the skeleton must
be importable, testable and `gh plan`-able on a machine with no EDA tools at
all.  `goalhammer.ir` is the only place allowed to touch `hammer`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, FrozenSet, Literal, Optional, Tuple

#: The eight Hammer activities.  Order matters only for display.
ACTIVITIES: Tuple[str, ...] = (
    "synthesis",
    "par",
    "drc",
    "lvs",
    "sim",
    "power",
    "formal",
    "timing",
)

Activity = Literal[
    "synthesis", "par", "drc", "lvs", "sim", "power", "formal", "timing"
]

#: Where `hammer-vlsi` writes the per-activity release.  Both files land in
#: `obj_dir`; the `-full` variant carries the whole Hammer IR database while the
#: plain one carries only the keys this activity produced.  The evaluator reads
#: the plain one by default because it is small and unambiguous.
OUTPUT_TEMPLATE = "{activity}-output.json"
OUTPUT_FULL_TEMPLATE = "{activity}-output-full.json"


def output_file(activity: str) -> str:
    return OUTPUT_TEMPLATE.format(activity=activity)


def output_full_file(activity: str) -> str:
    return OUTPUT_FULL_TEMPLATE.format(activity=activity)


class ActivityError(ValueError):
    """An activity name that Hammer does not have."""


def _check(name: str) -> str:
    if name not in ACTIVITIES:
        raise ActivityError(
            "unknown activity %r; GoalHammer pins Hammer's eight: %s"
            % (name, ", ".join(ACTIVITIES))
        )
    return name


# ---------------------------------------------------------------------------
# IR keys
# ---------------------------------------------------------------------------
#: Copied from hammer/config/defaults.yml.  Only the keys that matter for
#: gating are listed; a plugin may read more, but the evaluator only ever needs
#: these to answer "did this activity actually consume/produce what it claims".
_IR_KEYS: Dict[str, Dict[str, Tuple[str, ...]]] = {
    "synthesis": {
        "inputs": ("input_files", "defines", "top_module", "retime_modules"),
        "outputs": (
            "output_files",
            "output_sdc",
            "output_all_regs",
            "output_seq_cells",
            "sdf_file",
        ),
    },
    "par": {
        "inputs": ("input_files", "top_module", "post_synth_sdc"),
        "outputs": (
            "output_gds",
            "output_netlist",
            "output_physical_netlist",
            "output_sim_netlist",
            "output_ilms",
            "output_sdc",
        ),
    },
    "drc": {
        "inputs": ("layout_file", "top_module", "drc_rules_to_run"),
        "outputs": (),
    },
    "lvs": {
        "inputs": ("layout_file", "top_module", "schematic_files", "hcells_list"),
        "outputs": (),
    },
    "sim": {
        "inputs": (
            "top_module",
            "input_files",
            "defines",
            "timescale",
            "tb_name",
            "tb_dut",
            "level",
            "sdf_file",
            "execute_sim",
        ),
        "outputs": ("waveforms", "saifs"),
    },
    "power": {
        "inputs": ("top_module", "database", "spefs", "waveforms", "tb_name"),
        "outputs": (),
    },
    "formal": {
        "inputs": ("check", "input_files", "top_module"),
        "outputs": (),
    },
    "timing": {
        "inputs": ("input_files", "top_module", "post_synth_sdc", "spefs", "sdf_file", "max_paths"),
        "outputs": (),
    },
}

#: `vlsi.core.<key>` that selects the plugin for each activity.  This is the
#: mapping GoalHammer relies on to stay out of Hammer's way: it never names a
#: tool, it names the slot the tool is plugged into.
SELECTOR_KEY: Dict[str, str] = {
    "synthesis": "vlsi.core.synthesis_tool",
    "par": "vlsi.core.par_tool",
    "drc": "vlsi.core.drc_tool",
    "lvs": "vlsi.core.lvs_tool",
    "sim": "vlsi.core.sim_tool",
    "power": "vlsi.core.power_tool",
    "formal": "vlsi.core.formal_tool",
    "timing": "vlsi.core.timing_tool",
}

#: Hammer's stock no-op plugin for each activity.  Used by `gh plan --nop` to
#: prove the skeleton end to end without any EDA tool installed.
NOP_PLUGIN: Dict[str, str] = {
    "synthesis": "hammer.synthesis.nop",
    "par": "hammer.par.nop",
    "drc": "hammer.drc.nop",
    "lvs": "hammer.lvs.nop",
    "sim": "hammer.sim.mocksim",
    "power": "hammer.power.nop",
    "formal": "hammer.formal.nop",
    "timing": "hammer.timing.nop",
}


@dataclass(frozen=True)
class ActivitySpec:
    """What an activity is, in terms the evaluator can check.

    `gates` is the ordered list of gate names the evaluator will look for when
    this activity's output is judged.  An empty tuple means "this activity has
    no direct gate; it only feeds another activity's gate" - which is the case
    for the four signoff activities, whose verdicts are consumed by the `par`
    gate rather than posted separately.
    """

    name: str
    selector_key: str
    nop_plugin: str
    inputs: Tuple[str, ...]
    outputs: Tuple[str, ...]
    #: Artifact kinds this activity must leave behind for a run to count.
    #: Hooked to Hammer's release file first, then to the real tool outputs.
    required_release: bool = True
    gates: Tuple[str, ...] = ()
    note: str = ""

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "selector_key": self.selector_key,
            "nop_plugin": self.nop_plugin,
            "inputs": list(self.inputs),
            "outputs": list(self.outputs),
            "required_release": self.required_release,
            "gates": list(self.gates),
            "note": self.note,
        }


def _spec(name: str, gates: Tuple[str, ...] = (), note: str = "", required_release: bool = True) -> ActivitySpec:
    n = _check(name)
    keys = _IR_KEYS[n]
    return ActivitySpec(
        name=n,
        selector_key=SELECTOR_KEY[n],
        nop_plugin=NOP_PLUGIN[n],
        inputs=keys["inputs"],
        outputs=keys["outputs"],
        required_release=required_release,
        gates=gates,
        note=note,
    )


SPECS: Dict[str, ActivitySpec] = {
    "synthesis": _spec(
        "synthesis",
        gates=("synthesis.release", "syn.ppa_present"),
        note="produces netlist + SDC + area/timing/power estimates",
    ),
    "par": _spec(
        "par",
        gates=("par.release", "par.gds_present"),
        note="consumes post-synth netlist, produces GDS/netlist/SPEF",
    ),
    "drc": _spec(
        "drc",
        gates=("drc.release", "drc.clean"),
        note="signoff; verdict is consumed by the par gate, not posted alone",
    ),
    "lvs": _spec(
        "lvs",
        gates=("lvs.release", "lvs.clean"),
        note="signoff; verdict is consumed by the par gate",
    ),
    "sim": _spec(
        "sim",
        gates=("sim.release", "sim.pass"),
        note="functional or gate-level simulation; produces SAIF for power",
    ),
    "power": _spec(
        "power",
        gates=("power.release", "power.reported"),
        note="needs activity (SAIF/waveforms) from sim or an estimated default",
    ),
    "formal": _spec(
        "formal",
        gates=("formal.release", "formal.equivalent"),
        note="default check is lec; only lec is supported by Hammer's plugins today",
    ),
    "timing": _spec(
        "timing",
        gates=("timing.release", "timing.wns", "timing.tns"),
        note="standalone STA; par also reports timing, so this is for post-ECO re-check",
    ),
}

#: Activities whose verdict is aggregated into the `par` gate rather than
#: posted as an independent state.  Written down because the state machine
#: needs it: these four never own a layer.
SIGNOFF_ACTIVITIES: FrozenSet[str] = frozenset({"drc", "lvs", "timing", "power"})


def spec_for(name: str) -> ActivitySpec:
    return SPECS[_check(name)]


def all_specs() -> Tuple[ActivitySpec, ...]:
    return tuple(SPECS[a] for a in ACTIVITIES)


def plugin_of(name: str) -> str:
    """The `vlsi.core.*` key an activity is selected by."""
    return SELECTOR_KEY[_check(name)]


def is_signoff(name: str) -> bool:
    return _check(name) in SIGNOFF_ACTIVITIES


__all__ = [
    "ACTIVITIES",
    "Activity",
    "ActivitySpec",
    "ActivityError",
    "SPECS",
    "SIGNOFF_ACTIVITIES",
    "SELECTOR_KEY",
    "NOP_PLUGIN",
    "OUTPUT_TEMPLATE",
    "OUTPUT_FULL_TEMPLATE",
    "output_file",
    "output_full_file",
    "spec_for",
    "all_specs",
    "plugin_of",
    "is_signoff",
]
