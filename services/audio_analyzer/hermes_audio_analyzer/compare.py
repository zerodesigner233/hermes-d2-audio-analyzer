"""基线 vs 当前 的阈值对比（D1 渲染回归用）：输出逐指标 diff 与超阈值告警。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .schema import AudioReport

#: 默认阈值（未指定 --thresholds 时使用）。值为 {"min": x, "max": y}，可只写一端。
DEFAULT_THRESHOLDS: dict[str, dict[str, float]] = {
    "integrated_lufs": {"min": -24.0, "max": -9.0},
    "true_peak_dbfs": {"max": -1.0},
    "sample_peak_dbfs": {"max": -0.1},
    "silence_ratio": {"max": 0.25},
    "band.low_rms_dbfs": {"min": -60.0},
}

STATUS_OK = "OK"
STATUS_BREACH = "BREACH"
STATUS_NO_VALUE = "NO_VALUE"


@dataclass
class CompareRow:
    metric: str
    baseline: float | None
    current: float | None
    delta: float | None
    min_value: float | None
    max_value: float | None
    status: str
    note: str = ""


@dataclass
class CompareResult:
    rows: list[CompareRow] = field(default_factory=list)
    breaches: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    delta_tolerance: float = 0.0
    baseline_file: str = ""
    current_file: str = ""

    @property
    def ok(self) -> bool:
        return not self.breaches

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "baseline_file": self.baseline_file,
            "current_file": self.current_file,
            "delta_tolerance": self.delta_tolerance,
            "breaches": self.breaches,
            "changed": self.changed,
            "rows": [
                {
                    "metric": r.metric,
                    "baseline": r.baseline,
                    "current": r.current,
                    "delta": r.delta,
                    "min": r.min_value,
                    "max": r.max_value,
                    "status": r.status,
                    "note": r.note,
                }
                for r in self.rows
            ],
        }


def _as_report(obj: AudioReport | dict) -> AudioReport:
    return obj if isinstance(obj, AudioReport) else AudioReport.model_validate(obj)


def compare_reports(
    baseline: AudioReport | dict,
    current: AudioReport | dict,
    thresholds: dict[str, dict[str, float]] | None = None,
    *,
    delta_tolerance: float = 0.0,
) -> CompareResult:
    b = _as_report(baseline)
    c = _as_report(current)
    th = DEFAULT_THRESHOLDS if thresholds is None else thresholds
    bm, cm = b.numeric_metrics(), c.numeric_metrics()
    metrics = list(dict.fromkeys(list(bm.keys()) + list(th.keys())))
    result = CompareResult(delta_tolerance=delta_tolerance, baseline_file=b.input.path, current_file=c.input.path)

    for metric in metrics:
        bv, cv = bm.get(metric), cm.get(metric)
        rule = th.get(metric) or {}
        lo, hi = rule.get("min"), rule.get("max")
        delta = None if (bv is None or cv is None) else round(cv - bv, 4)

        if bv is None and cv is None:
            status, note = STATUS_NO_VALUE, "两侧均无值"
        elif cv is None:
            status, note = STATUS_NO_VALUE, "当前报告无此值"
        else:
            breaches = []
            if lo is not None and cv < lo:
                breaches.append(f"< min {lo}")
            if hi is not None and cv > hi:
                breaches.append(f"> max {hi}")
            if breaches:
                status, note = STATUS_BREACH, "; ".join(breaches)
            else:
                status, note = STATUS_OK, ""

        if delta is not None and abs(delta) > delta_tolerance and metric not in result.changed:
            result.changed.append(metric)
        if status == STATUS_BREACH:
            result.breaches.append(metric)

        result.rows.append(
            CompareRow(
                metric=metric, baseline=bv, current=cv, delta=delta,
                min_value=lo, max_value=hi, status=status, note=note,
            )
        )
    return result
