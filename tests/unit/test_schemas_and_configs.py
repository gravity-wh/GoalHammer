import pytest

from goalhammer.configs import ConfigResolver, PatchValidator, RedoFlowController
from goalhammer.exceptions import ConfigValidationError
from goalhammer.plugins.pdks import Sky130HdPdkPlugin
from goalhammer.schemas import EvalDepth


def test_config_resolver_precedence_and_meta_append():
    resolver = ConfigResolver()
    ir = resolver.resolve_dicts(
        [
            ("global_defaults", {"clock_period": 10.0, "flags": ["a"], "ref": "${clock_period}"}),
            ("tool_defaults", {"clock_period": 8.0}),
            ("pdk_defaults", {"flags": ["b"], "_meta": {"flags": "append"}}),
            ("pack_vlsi_inputs", {"clock_period": 5.0}),
            ("agent_patch", {"core_utilization": 0.65}),
        ]
    )
    assert ir.data["clock_period"] == 5.0
    assert ir.data["flags"] == ["a", "b"]
    assert ir.data["ref"] == 5.0
    history = resolver.dump_key_history(ir, "clock_period")
    assert [h["layer"] for h in history] == ["global_defaults", "tool_defaults", "pack_vlsi_inputs"]


def test_patch_validator_bounds_and_whitelist():
    pdk = Sky130HdPdkPlugin().get_tech_spec()
    validator = PatchValidator()

    ok = validator.validate_patch({"core_utilization": 0.55}, ["core_utilization"], pdk)
    assert ok.values["core_utilization"] == 0.55

    with pytest.raises(ConfigValidationError):
        validator.validate_patch({"clock_period_ns": 5.0}, ["core_utilization"], pdk)

    with pytest.raises(ConfigValidationError):
        validator.validate_patch({"core_utilization": 0.99}, ["core_utilization"], pdk)


def test_redo_flow_controller():
    ctrl = RedoFlowController()
    assert ctrl.compute_redo_target(["synthesis.effort"], EvalDepth.DEPTH_3_SHALLOW_SYN)[0] == "redo-syn"
    assert ctrl.compute_redo_target(["core_utilization"], EvalDepth.DEPTH_4_DEEP_PAR_STA)[0] == "redo-par"
