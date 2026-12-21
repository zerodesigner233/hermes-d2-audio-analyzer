"""JSON / Markdown 渲染。Markdown 只做客观指标展示，不给主观调音建议。"""
from __future__ import annotations

import json

from .compare import CompareResult
from .schema import AudioReport


def _fmt(v, unit: str = "") -> str:
    if v is None:
        return "N/A"
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, float):
        return f"{v:.2f}{unit}"
    return f"{v}{unit}"


def report_to_json(report: AudioReport) -> str:
    return json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"


def report_to_markdown(report: AudioReport) -> str:
    i, m = report.input, report.metrics
    lines = [
        f"# 音频分析报告：{i.path}",
        "",
        "## 输入",
        "",
        "| 项 | 值 |",
        "|---|---|",
        f"| 文件名 | `{i.path}` |",
        f"| SHA-256 | `{i.sha256}` |",
        f"| 大小 | {i.size_bytes} bytes |",
        f"| 格式 / 编码 | {i.format_name} / {i.codec} |",
        f"| 采样率 / 声道 | {i.sample_rate} Hz / {i.channels} |",
        f"| 时长 | {i.duration_s:.3f} s |",
        f"| 比特率 | {i.bit_rate if i.bit_rate is not None else 'N/A'} |",
        "",
        "## 客观指标",
        "",
        "| 指标 | 值 | 来源 / 说明 |",
        "|---|---|---|",
        f"| integrated_lufs | {_fmt(m.integrated_lufs, ' LUFS')} | ffmpeg loudnorm input_i（EBU R128 积分响度） |",
        f"| true_peak_dbfs | {_fmt(m.true_peak_dbfs, ' dBFS')} | loudnorm input_tp（近似值，非认证仪表） |",
        f"| sample_peak_dbfs | {_fmt(m.sample_peak_dbfs, ' dBFS')} | volumedetect max_volume |",
        f"| rms_dbfs | {_fmt(m.rms_dbfs, ' dBFS')} | volumedetect mean_volume |",
        f"| clipped | {_fmt(m.clipped)} | sample_peak ≥ -0.1 dBFS |",
        f"| silence_ratio | {m.silence_ratio:.4f} | 静音（<{m.silence_threshold_db} dB，≥{m.silence_min_duration_s}s）占比 |",
        "",
        "## 频段能量（RMS 近似，二阶滤波，仅作相对比较）",
        "",
        "| 频段 | 值 |",
        "|---|---|",
        f"| low (<{m.band.band_edges_hz[0]:.0f} Hz) | {_fmt(m.band.low_rms_dbfs, ' dBFS')} |",
        f"| mid ({m.band.band_edges_hz[0]:.0f}–{m.band.band_edges_hz[1]:.0f} Hz) | {_fmt(m.band.mid_rms_dbfs, ' dBFS')} |",
        f"| high (>{m.band.band_edges_hz[1]:.0f} Hz) | {_fmt(m.band.high_rms_dbfs, ' dBFS')} |",
        "",
        "## 静音段",
        "",
    ]
    if m.silence_segments:
        lines += ["| # | start (s) | end (s) | duration (s) |", "|---|---|---|---|"]
        for idx, s in enumerate(m.silence_segments, 1):
            lines.append(f"| {idx} | {s.start_s:.3f} | {s.end_s:.3f} | {s.duration_s:.3f} |")
    else:
        lines.append("无（阈值内没有 ≥ 最短长度的静音段）")
    lines += ["", "## 警告", ""]
    lines += [f"- {w}" for w in report.warnings] or ["无"]
    t = report.tool_versions
    lines += [
        "",
        "## 可复现信息",
        "",
        f"- schema_version: {report.schema_version}",
        f"- analyzer: {t.analyzer}",
        f"- ffmpeg: {t.ffmpeg}",
        f"- ffprobe: {t.ffprobe}",
        f"- analyzed_at: {report.analyzed_at}",
        f"- stable_hash (排除 analyzed_at): {report.stable_hash()}",
        "",
        "> 边界：只输出信号→指标的客观测量，不构成调音/母带建议；true_peak 为 loudnorm 估算。",
        "",
    ]
    return "\n".join(lines)


def compare_to_markdown(result: CompareResult) -> str:
    lines = [
        "# 阈值对比报告",
        "",
        f"- baseline：`{result.baseline_file}`　current：`{result.current_file}`",
        f"- delta_tolerance：{result.delta_tolerance}　结论：{'通过' if result.ok else '有超阈值项（BREACH ' + str(len(result.breaches)) + '）'}",
        "",
        "| 指标 | baseline | current | Δ | 阈值 | 状态 | 说明 |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in result.rows:
        rule = []
        if r.min_value is not None:
            rule.append(f"≥{r.min_value}")
        if r.max_value is not None:
            rule.append(f"≤{r.max_value}")
        lines.append(
            f"| {r.metric} | {_fmt(r.baseline)} | {_fmt(r.current)} | {_fmt(r.delta)} | {' '.join(rule) or '—'} | {r.status} | {r.note} |"
        )
    lines += ["", f"- 超阈值指标：{', '.join(result.breaches) if result.breaches else '无'}",
              f"- 有变化指标（|Δ| > {result.delta_tolerance}）：{', '.join(result.changed) if result.changed else '无'}", ""]
    return "\n".join(lines)


def batch_to_markdown(summary: dict) -> str:
    lines = [
        "# 批量分析汇总",
        "",
        f"- 目录：`{summary['directory']}`　文件数：{summary['total']}　成功：{summary['ok']}　失败：{summary['failed']}",
        "",
        "| 文件 | 状态 | integrated_lufs | true_peak | sample_peak | clipped | silence_ratio |",
        "|---|---|---|---|---|---|---|",
    ]
    for item in summary["files"]:
        if item.get("ok"):
            mm = item.get("metrics", {})
            lines.append(
                f"| {item['file']} | OK | {_fmt(mm.get('integrated_lufs'))} | {_fmt(mm.get('true_peak_dbfs'))} | "
                f"{_fmt(mm.get('sample_peak_dbfs'))} | {_fmt(mm.get('clipped'))} | {mm.get('silence_ratio')} |"
            )
        else:
            lines.append(f"| {item['file']} | FAILED | — | — | — | — | — |")
    if summary.get("failures"):
        lines += ["", "## 失败明细", ""]
        lines += [f"- `{f['file']}`：{f['error']}" for f in summary["failures"]]
    lines.append("")
    return "\n".join(lines)
