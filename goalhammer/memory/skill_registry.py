"""SkillRegistry: S2 conditional skill & avoid-warning retrieval."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List

from goalhammer.schemas.diagnostic import BottleneckItem
from goalhammer.schemas.memory import PatternStrategySkill, SkillConfidence
from goalhammer.schemas.pdk import TechSpec


class SkillRegistry:
    """Persistent skill store supporting S2 conditional injection and runtime feedback."""

    _CONF_RANK = {
        SkillConfidence.HIGH: 3,
        SkillConfidence.MEDIUM: 2,
        SkillConfidence.LOW: 1,
        SkillConfidence.AVOID: 0,
    }

    def __init__(self, store_path: str) -> None:
        self.store_path = Path(store_path)
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        self._skills: Dict[str, PatternStrategySkill] = {}
        self._load()

    def _load(self) -> None:
        if not self.store_path.exists():
            return
        raw = json.loads(self.store_path.read_text(encoding="utf-8"))
        for item in raw:
            skill = PatternStrategySkill.model_validate(item)
            self._skills[skill.skill_id] = skill

    def save(self) -> None:
        payload = [s.model_dump(mode="json") for s in self._skills.values()]
        self.store_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def upsert(self, skill: PatternStrategySkill) -> None:
        self._skills[skill.skill_id] = skill
        self.save()

    def all_skills(self) -> List[PatternStrategySkill]:
        return list(self._skills.values())

    def query_for_s2(
        self,
        bottlenecks: List[BottleneckItem],
        pdk: TechSpec,
        top_k: int = 2,
        max_avoid: int = 2,
    ) -> tuple[List[PatternStrategySkill], List[PatternStrategySkill]]:
        """Retrieve matching positive strategies and avoid warnings for S2_BOTTLENECK_DIAGNOSE."""
        if not bottlenecks:
            return ([], [])

        metric_names = {b.metric_name for b in bottlenecks}
        max_sev = max(b.severity_value for b in bottlenecks)

        positives: List[PatternStrategySkill] = []
        avoids: List[PatternStrategySkill] = []

        for skill in self._skills.values():
            cond = skill.applicability
            if cond.pdk_names and pdk.pdk_name not in cond.pdk_names:
                continue
            if not (set(cond.bottleneck_metrics) & metric_names):
                continue
            if cond.min_severity is not None and max_sev < cond.min_severity:
                continue

            if skill.avoid_flag or skill.confidence == SkillConfidence.AVOID:
                avoids.append(skill)
            else:
                positives.append(skill)

        positives.sort(
            key=lambda s: (self._CONF_RANK[s.confidence], s.empirical_fom_delta_pct or 0.0),
            reverse=True,
        )
        avoids.sort(key=lambda s: s.failure_count, reverse=True)
        return (positives[:top_k], avoids[:max_avoid])

    def record_runtime_outcome(self, skill_id: str, passed_gate: bool, improved: bool) -> None:
        """Update hit rate and confidence after S2 skill reuse."""
        skill = self._skills.get(skill_id)
        if skill is None:
            return
        sec_pass = skill.sec_pass_count + (1 if passed_gate else 0)
        fails = skill.failure_count + (0 if passed_gate else 1)

        if fails >= 3 and not improved:
            new_conf = SkillConfidence.AVOID
            avoid_flag = True
        elif passed_gate and improved and sec_pass >= 2:
            new_conf = SkillConfidence.HIGH
            avoid_flag = False
        elif passed_gate and improved:
            new_conf = SkillConfidence.MEDIUM
            avoid_flag = False
        else:
            new_conf = SkillConfidence.LOW
            avoid_flag = skill.avoid_flag

        self._skills[skill_id] = skill.model_copy(
            update={
                "sec_pass_count": sec_pass,
                "failure_count": fails,
                "confidence": new_conf,
                "avoid_flag": avoid_flag,
            }
        )
        self.save()
