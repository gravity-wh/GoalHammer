"""4+1 level configuration resolver with _meta action support and key history."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional
import yaml

from goalhammer.exceptions import ConfigValidationError


@dataclass(frozen=True)
class ResolvedIR:
    """Resolved configuration intermediate representation with audit history."""

    data: Dict[str, Any]
    history: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)


class ConfigResolver:
    """Merge configuration layers in fixed precedence order with _meta support."""

    PRECEDENCE_ORDER = (
        "global_defaults",
        "tool_defaults",
        "pdk_defaults",
        "pack_vlsi_inputs",
        "agent_patch",
    )

    def resolve(
        self,
        global_yml: str,
        tool_yml: str,
        pdk_yml: str,
        pack_yml: str,
        patch_yml: Optional[str] = None,
    ) -> ResolvedIR:
        layers = [
            ("global_defaults", self._load_yaml_or_empty(global_yml)),
            ("tool_defaults", self._load_yaml_or_empty(tool_yml)),
            ("pdk_defaults", self._load_yaml_or_empty(pdk_yml)),
            ("pack_vlsi_inputs", self._load_yaml_or_empty(pack_yml)),
        ]
        if patch_yml is not None:
            layers.append(("agent_patch", self._load_yaml_or_empty(patch_yml)))
        return self.resolve_dicts(layers)

    def resolve_dicts(self, layers: List[tuple[str, Dict[str, Any]]]) -> ResolvedIR:
        merged: Dict[str, Any] = {}
        history: Dict[str, List[Dict[str, Any]]] = {}

        for layer_name, layer_data in layers:
            if not isinstance(layer_data, dict):
                raise ConfigValidationError(f"Layer {layer_name} must be a mapping.")
            self._merge_dict(merged, layer_data, layer_name, prefix="", history=history)

        self._resolve_crossrefs(merged)
        return ResolvedIR(data=merged, history=history)

    def dump_key_history(self, resolved: ResolvedIR, key: str) -> List[Dict[str, Any]]:
        """Return full override provenance chain for a given dotted key."""
        return list(resolved.history.get(key, []))

    def _load_yaml_or_empty(self, path_str: str) -> Dict[str, Any]:
        if not path_str:
            return {}
        path = Path(path_str)
        if not path.exists():
            return {}
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        if loaded is None:
            return {}
        if not isinstance(loaded, dict):
            raise ConfigValidationError(f"Config file {path_str} must contain a YAML mapping.")
        return loaded

    def _merge_dict(
        self,
        target: Dict[str, Any],
        incoming: Dict[str, Any],
        layer_name: str,
        prefix: str,
        history: Dict[str, List[Dict[str, Any]]],
    ) -> None:
        meta = incoming.get("_meta", {})
        if meta and not isinstance(meta, dict):
            raise ConfigValidationError(f"Invalid _meta in layer {layer_name}: must be a dict.")

        for key, value in incoming.items():
            if key == "_meta":
                continue
            dotted = f"{prefix}.{key}" if prefix else key
            action = meta.get(key, "override")

            if isinstance(value, dict) and isinstance(target.get(key), dict) and action == "override":
                self._merge_dict(target[key], value, layer_name, dotted, history)
                continue

            if action == "append":
                existing = target.get(key, [])
                if not isinstance(existing, list) or not isinstance(value, list):
                    raise ConfigValidationError(f"_meta append requires list values for {dotted}.")
                new_val = list(existing) + copy.deepcopy(value)
                target[key] = new_val
            elif action in ("override", "lazysubst", "crossref"):
                target[key] = copy.deepcopy(value)
            else:
                raise ConfigValidationError(f"Unsupported _meta action '{action}' for {dotted}.")

            history.setdefault(dotted, []).append(
                {"layer": layer_name, "action": action, "value": copy.deepcopy(target[key])}
            )

    def _resolve_crossrefs(self, data: Dict[str, Any]) -> None:
        def _walk(node: Any) -> Any:
            if isinstance(node, dict):
                return {k: _walk(v) for k, v in node.items()}
            if isinstance(node, list):
                return [_walk(v) for v in node]
            if isinstance(node, str) and node.startswith("${") and node.endswith("}"):
                ref_key = node[2:-1].strip()
                return self._lookup_dotted(data, ref_key)
            return node

        resolved = _walk(data)
        data.clear()
        data.update(resolved)

    def _lookup_dotted(self, data: Dict[str, Any], dotted_key: str) -> Any:
        cur: Any = data
        for part in dotted_key.split("."):
            if not isinstance(cur, dict) or part not in cur:
                raise ConfigValidationError(f"Unresolved crossref key: {dotted_key}")
            cur = cur[part]
        return copy.deepcopy(cur)
