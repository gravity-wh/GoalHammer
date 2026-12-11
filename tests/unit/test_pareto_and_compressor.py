from goalhammer.evaluators import LogCompressor, ParetoRegistry
from goalhammer.plugins.pdks import Asap7PdkPlugin, Sky130HdPdkPlugin, UnitNormalizer
from goalhammer.schemas import DeltaMetrics, GoalConfig, InvariantSpec, ObjectiveAxis, ParetoRelation


def test_pareto_dominance_and_hypervolume():
    goal = GoalConfig(
        goal_id="g1",
        invariants=InvariantSpec(),
        objectives=[
            ObjectiveAxis(metric="area_um2", direction="minimize", priority_weight=1.0),
            ObjectiveAxis(metric="wns_ns", direction="maximize", priority_weight=1.0),
        ],
    )
    reg = ParetoRegistry(goal)
    r1 = reg.evaluate_candidate(DeltaMetrics(area_um2=100.0, wns_ns=-0.5), commit_hash="c1")
    assert r1 == ParetoRelation.DOMINATES

    r2 = reg.evaluate_candidate(DeltaMetrics(area_um2=80.0, wns_ns=-0.2), commit_hash="c2")
    assert r2 == ParetoRelation.DOMINATES
    assert len(reg.frontier) == 1
    assert reg.frontier[0].commit_hash == "c2"
    assert reg.compute_hypervolume_delta() > 0.0


def test_log_compressor_under_token_budget():
    raw_log = "\n".join(
        [
            f"Startpoint: reg_{i} Endpoint: out_{i} rtl/core.sv:{10 + i} slack: -{0.1 * (i + 1):.3f}"
            for i in range(10)
        ]
    )
    comp = LogCompressor()
    items = comp.compress_sta_and_rtl(raw_log)
    assert len(items) == 5
    formatted = comp.format_under_token_budget(items, max_tokens=150)
    assert len(formatted) <= 600


def test_pdk_unit_normalization():
    sky = Sky130HdPdkPlugin().get_tech_spec()
    asap7 = Asap7PdkPlugin().get_tech_spec()
    assert UnitNormalizer.normalize_timing(2.5, sky) == 2.5
    assert abs(UnitNormalizer.normalize_timing(2500.0, asap7) - 2.5) < 1e-9
