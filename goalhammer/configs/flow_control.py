"""Incremental Hammer-style redo flow controller."""

from __future__ import annotations

from typing import List, Optional

from goalhammer.schemas.state import EvalDepth


class RedoFlowController:
    """Map changed configuration keys to incremental redo targets and step ranges."""

    SYN_KEYS = {"synthesis.effort", "synthesis.flatten", "synthesis.retime", "clock_uncertainty"}
    PAR_KEYS = {"core_utilization", "place_density", "pin_layer", "clock_period_ns"}

    def compute_redo_target(
        self, changed_keys: List[str], current_depth: EvalDepth
    ) -> tuple[str, Optional[str], Optional[str]]:
        key_set = set(changed_keys)
        if key_set & self.SYN_KEYS or current_depth < EvalDepth.DEPTH_3_SHALLOW_SYN:
            return ("redo-syn", "syn_map", "par_route")
        if key_set & self.PAR_KEYS:
            return ("redo-par", "par_floorplan", "par_sta")
        return ("redo-timing", "par_sta", "par_sta")
