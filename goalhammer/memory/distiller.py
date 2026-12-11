"""OfflineSkillDistiller: S6 group-relative skill distillation."""

from __future__ import annotations

from collections import defaultdict
import hashlib
from typing import Dict, List

from goalhammer.memory.skill_registry import SkillRegistry
from goalhammer.schemas.memory import (
    ApplicabilityCondition,
    PatternStrategySkill,
    SkillConfidence,
    TrajectoryStep,
)
from goalhammer.schemas.pack import ProjectPackSpec
from goalhammer.schemas.pdk import TechSpec
from goalhammer.schemas.state import StatusCode


class OfflineSkillDistiller:
    """Distill positive strategies and AVOID warnings from grouped sibling trajectories."""

    def group_by_parent(self, steps: List[TrajectoryStep]) -> Dict[str, List[TrajectoryStep]]:
        groups: Dict[str, List[TrajectoryStep]] = defaultdict(list)
        for step in steps:
            groups[step.parent_commit].append(step)
        return dict(groups)

    def distill_from_episode(
        self,
        steps: List[TrajectoryStep],
        pack: ProjectPackSpec,
        pdk: TechSpec,
    ) -> List[PatternStrategySkill]:
        groups = self.group_by_parent(steps)
        distilled: List[PatternStrategySkill] = []

        for parent_commit, siblings in groups.items():
            positives = [s for s in siblings if s.outcome_label == "POSITIVE_COMMIT"]
            negatives = [s for s in siblings if s.outcome_label == "NEGATIVE_ROLLBACK"]

            # Distill positive strategies from siblings with positive FoM
            for pos in positives:
                fom = pos.diagnostic.delta_metrics.fom or 0.0
                if fom <= 0.0:
                    continue
                metrics = [b.metric_name for b in pos.diagnostic.bottleneck_map] or ["wns_ns"]
                skill_id = self._make_id("pos", parent_commit, pos.action_diff_summary)
                conf = SkillConfidence.HIGH if fom >= 5.0 else SkillConfidence.MEDIUM
                distilled.append(
                    PatternStrategySkill(
                        skill_id=skill_id,
                        pattern_name=f"opt_{metrics[0]}",
                        applicability=ApplicabilityCondition(
                            bottleneck_metrics=metrics,
                            pdk_names=[pdk.pdk_name],
                        ),
                        strategy_summary=pos.action_diff_summary[:320],
                        confidence=conf,
                        avoid_flag=False,
                        empirical_fom_delta_pct=fom,
                        sec_pass_count=1,
                        failure_count=0,
                        origin_pack_id=pack.pack_id,
                    )
                )

            # Distill AVOID warnings from repeated equivalence/functional failures
            equiv_or_func_fails = [
                n
                for n in negatives
                if n.diagnostic.status_code
                in (StatusCode.ERR_EQUIV_VIOLATION, StatusCode.ERR_FUNC_FAIL)
            ]
            if equiv_or_func_fails:
                sample = equiv_or_func_fails[0]
                metrics = [b.metric_name for b in sample.diagnostic.bottleneck_map] or [
                    sample.diagnostic.status_code.value
                ]
                skill_id = self._make_id("avoid", parent_commit, sample.action_diff_summary)
                distilled.append(
                    PatternStrategySkill(
                        skill_id=skill_id,
                        pattern_name=f"avoid_{sample.diagnostic.status_code.value.lower()}",
                        applicability=ApplicabilityCondition(
                            bottleneck_metrics=metrics,
                            pdk_names=[pdk.pdk_name],
                        ),
                        strategy_summary=sample.action_diff_summary[:320],
                        avoid_reason=f"Triggered {sample.diagnostic.status_code.value} ({len(equiv_or_func_fails)}x)",
                        confidence=SkillConfidence.AVOID,
                        avoid_flag=True,
                        empirical_fom_delta_pct=sample.diagnostic.delta_metrics.fom,
                        sec_pass_count=0,
                        failure_count=len(equiv_or_func_fails),
                        origin_pack_id=pack.pack_id,
                    )
                )

        return distilled

    def merge_into_registry(
        self,
        new_skills: List[PatternStrategySkill],
        registry: SkillRegistry,
    ) -> None:
        existing = {s.skill_id: s for s in registry.all_skills()}
        for skill in new_skills:
            if skill.skill_id in existing:
                prev = existing[skill.skill_id]
                merged = skill.model_copy(
                    update={
                        "sec_pass_count": prev.sec_pass_count + skill.sec_pass_count,
                        "failure_count": prev.failure_count + skill.failure_count,
                    }
                )
                registry.upsert(merged)
            else:
                registry.upsert(skill)

    @staticmethod
    def _make_id(prefix: str, parent_commit: str, summary: str) -> str:
        digest = hashlib.sha1(f"{parent_commit}:{summary}".encode("utf-8")).hexdigest()[:10]
        return f"{prefix}_{digest}"
