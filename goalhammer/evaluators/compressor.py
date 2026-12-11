"""LogCompressor: compress raw OpenROAD/Yosys logs into <=5 BottleneckItems and <150 tokens."""

from __future__ import annotations

import re
from typing import List

from goalhammer.schemas.diagnostic import BottleneckItem


class LogCompressor:
    """Compress verbose EDA logs into structured BottleneckItems under a strict token budget."""

    _PATH_RE = re.compile(
        r"(?:Startpoint|Endpoint|Path|Critical\s+Path)\s*:\s*([^\s;]+).*?(?:slack|wns|delay)\s*[:=]?\s*(-?[0-9.]+)",
        re.IGNORECASE | re.DOTALL,
    )
    _LINE_RE = re.compile(r"([A-Za-z0-9_./-]+\.s?v):(\d+)")

    def compress_sta_and_rtl(self, raw_log: str, rtl_dir: str = "") -> List[BottleneckItem]:
        """Extract up to 5 BottleneckItems from STA/synthesis logs."""
        items: List[BottleneckItem] = []
        for match in self._PATH_RE.finditer(raw_log):
            if len(items) >= 5:
                break
            signal = match.group(1)
            val = float(match.group(2))
            line_m = self._LINE_RE.search(raw_log)
            module = line_m.group(1) if line_m else "top"
            line_range = (int(line_m.group(2)), int(line_m.group(2))) if line_m else None
            items.append(
                BottleneckItem(
                    module=module,
                    signal_or_path=signal,
                    line_range=line_range,
                    metric_name="wns_ns",
                    severity_value=abs(val),
                    summary=f"Critical path {signal} slack={val:.3f}ns"[:240],
                )
            )
        if not items and raw_log.strip():
            first_line = raw_log.strip().splitlines()[0][:200]
            items.append(
                BottleneckItem(
                    module="top",
                    signal_or_path="unknown",
                    metric_name="log_error",
                    severity_value=1.0,
                    summary=first_line,
                )
            )
        return items[:5]

    def format_under_token_budget(
        self, items: List[BottleneckItem], max_tokens: int = 150
    ) -> str:
        """Format bottleneck items into compact text strictly within max_tokens (~4 chars/token)."""
        char_budget = min(600, max_tokens * 4)
        lines: List[str] = []
        used = 0
        for item in items:
            line = f"[{item.module}:{item.metric_name}={item.severity_value:.2f}] {item.summary}"
            if used + len(line) + 1 > char_budget:
                remaining = char_budget - used
                if remaining > 16:
                    lines.append(line[: remaining - 3] + "...")
                break
            lines.append(line)
            used += len(line) + 1
        return "\n".join(lines)
