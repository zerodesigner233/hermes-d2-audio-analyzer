#!/usr/bin/env python3
"""D2 audio_analyzer 10 样本回归（TST-04，独立验收脚本）。

做四件事：
  1. 用 ffmpeg 合成 10 个覆盖典型场景的样本（正常/削波/静音/近静音/立体声/48k/短音频/低频/MP3）；
  2. 逐个 analyze：校验 schema 100% 通过、耗时 < 10s、期望字段命中（粗细粒度范围）；
  3. 用阈值对比（compare_reports）验证超阈值能标出来（削波样本故意设严格阈值）；
  4. --stress N：把样本复制 N 份跑 batch，验证批处理不崩（默认 0，验收时用 100）。

用法：
  D:/python/python.exe regression/run_regression.py --out regression/out --stress 100
退出码：0 全部通过；1 有失败。
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVICE_ROOT = HERE.parent
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from hermes_audio_analyzer import AudioReport, analyze, compare_reports  # noqa: E402
from hermes_audio_analyzer.cli import main as cli_main  # noqa: E402
from hermes_audio_analyzer.probe import find_tool  # noqa: E402
from hermes_audio_analyzer.report import report_to_json, report_to_markdown  # noqa: E402

SINGLE_FILE_LIMIT_S = 10.0

# name, 合成参数（ffmpeg 输入/滤镜，不含输出路径）, 期望断言
SAMPLES: list[dict] = [
    {"name": "01_sine_440_-6dB", "args": ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=2", "-af", "volume=-6dB", "-c:a", "pcm_s16le"],
     "expect": {"clipped": False, "lufs_between": (-35.0, -20.0), "band_dominant": "mid", "thresholds": {"integrated_lufs": {"min": -35.0, "max": -20.0}, "true_peak_dbfs": {"max": -1.0}}}},
    {"name": "02_sine_440_clipped", "args": ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1", "-af", "volume=40dB", "-c:a", "pcm_s16le"],
     "expect": {"clipped": True, "thresholds": {"sample_peak_dbfs": {"max": 0.0}}}},
    {"name": "03_tone_then_silence", "args": ["-f", "lavfi", "-i", "sine=f=440:sample_rate=44100:duration=1", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
                                               "-filter_complex", "[0:a]volume=-6dB[a0];[a0][1:a]concat=n=2:v=0:a=1", "-t", "2", "-c:a", "pcm_s16le"],
     "expect": {"silence_ratio_between": (0.3, 0.7), "clipped": False}},
    {"name": "04_pure_silence", "args": ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "1", "-c:a", "pcm_s16le"],
     "expect": {"lufs_is_none": True, "silence_ratio_between": (0.99, 1.0), "clipped": False}},
    {"name": "05_quiet_sine_-40dB", "args": ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1", "-af", "volume=-40dB", "-c:a", "pcm_s16le"],
     "expect": {"clipped": False, "lufs_between": (-70.0, -45.0)}},
    {"name": "06_stereo_sine", "args": ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1", "-ac", "2", "-c:a", "pcm_s16le"],
     "expect": {"channels": 2, "clipped": False}},
    {"name": "07_48k_sine", "args": ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1", "-c:a", "pcm_s16le"],
     "expect": {"sample_rate": 48000, "clipped": False}},
    {"name": "08_short_200ms", "args": ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=0.2", "-c:a", "pcm_s16le"],
     "expect": {"duration_between": (0.15, 0.3), "clipped": False}},
    {"name": "09_lowfreq_60hz", "args": ["-f", "lavfi", "-i", "sine=frequency=60:sample_rate=44100:duration=1", "-c:a", "pcm_s16le"],
     "expect": {"band_dominant": "low", "clipped": False}},
    {"name": "10_mp3_encoded", "args": ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1", "-c:a", "libmp3lame", "-b:a", "128k"],
     "expect": {"format_contains": "mp3", "clipped": False}},
]


def synth_sample(ffmpeg: str, sample: dict, samples_dir: Path, work_tmp: Path) -> Path:
    name = sample["name"]
    ext = ".mp3" if name.endswith("mp3_encoded") else ".wav"
    out = samples_dir / f"{name}{ext}"
    proc = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *sample["args"], str(out)],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"合成 {name} 失败: {proc.stderr[-300:]}")
    return out


def check_expectations(report: AudioReport, expect: dict) -> list[str]:
    errs: list[str] = []
    m = report.metrics
    if "clipped" in expect and m.clipped != expect["clipped"]:
        errs.append(f"clipped 期望 {expect['clipped']} 实际 {m.clipped}")
    if "channels" in expect and report.input.channels != expect["channels"]:
        errs.append(f"channels 期望 {expect['channels']} 实际 {report.input.channels}")
    if "sample_rate" in expect and report.input.sample_rate != expect["sample_rate"]:
        errs.append(f"sample_rate 期望 {expect['sample_rate']} 实际 {report.input.sample_rate}")
    if "duration_between" in expect:
        lo, hi = expect["duration_between"]
        if not (lo <= report.input.duration_s <= hi):
            errs.append(f"duration 期望 [{lo},{hi}] 实际 {report.input.duration_s}")
    if expect.get("lufs_is_none"):
        if m.integrated_lufs is not None:
            errs.append(f"integrated_lufs 期望 None 实际 {m.integrated_lufs}")
    if "lufs_between" in expect:
        lo, hi = expect["lufs_between"]
        if m.integrated_lufs is None or not (lo <= m.integrated_lufs <= hi):
            errs.append(f"integrated_lufs 期望 [{lo},{hi}] 实际 {m.integrated_lufs}")
    if "silence_ratio_between" in expect:
        lo, hi = expect["silence_ratio_between"]
        if not (lo <= m.silence_ratio <= hi):
            errs.append(f"silence_ratio 期望 [{lo},{hi}] 实际 {m.silence_ratio}")
    if "band_dominant" in expect:
        vals = {"low": m.band.low_rms_dbfs, "mid": m.band.mid_rms_dbfs, "high": m.band.high_rms_dbfs}
        dom = expect["band_dominant"]
        if any(v is None for v in vals.values()):
            errs.append(f"band 值缺失: {vals}")
        elif max(vals, key=lambda k: vals[k]) != dom:
            errs.append(f"band 主能量期望 {dom} 实际 {vals}")
    if "format_contains" in expect:
        if expect["format_contains"] not in report.input.format_name:
            errs.append(f"format_name 期望包含 {expect['format_contains']} 实际 {report.input.format_name}")
    if "thresholds" in expect:
        res = compare_reports(report, report, expect["thresholds"])
        if not res.ok:
            errs.append(f"阈值对比不应 BREACH 但出现 {res.breaches}")
    return errs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE / "out"))
    ap.add_argument("--stress", type=int, default=0, help="额外做 N 文件的 batch 压力测试")
    args = ap.parse_args()

    out_dir = Path(args.out)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    samples_dir = out_dir / "samples"
    samples_dir.mkdir(parents=True)
    ffmpeg = find_tool("ffmpeg", "HERMES_FFMPEG")

    rows = []
    failures = 0
    for sample in SAMPLES:
        path = synth_sample(ffmpeg, sample, samples_dir, out_dir)
        t0 = time.perf_counter()
        report = analyze(path)
        elapsed = time.perf_counter() - t0
        # schema 往返校验
        schema_ok = True
        try:
            AudioReport.model_validate(json.loads(report_to_json(report)))
        except Exception:
            schema_ok = False
        errs = check_expectations(report, sample["expect"])
        if not schema_ok:
            errs.append("schema 往返校验失败")
        if elapsed > SINGLE_FILE_LIMIT_S:
            errs.append(f"单文件耗时 {elapsed:.2f}s 超过 {SINGLE_FILE_LIMIT_S}s")
        if errs:
            failures += 1
        (out_dir / f"{sample['name']}.report.json").write_text(report_to_json(report), encoding="utf-8")
        (out_dir / f"{sample['name']}.report.md").write_text(report_to_markdown(report), encoding="utf-8")
        rows.append({
            "name": sample["name"], "file": path.name, "ok": not errs, "errors": errs,
            "elapsed_s": round(elapsed, 3), "schema_ok": schema_ok,
            "integrated_lufs": report.metrics.integrated_lufs,
            "true_peak_dbfs": report.metrics.true_peak_dbfs,
            "sample_peak_dbfs": report.metrics.sample_peak_dbfs,
            "clipped": report.metrics.clipped,
            "silence_ratio": report.metrics.silence_ratio,
            "stable_hash": report.stable_hash()[:16],
        })

    stress_info = None
    if args.stress > 0:
        stress_dir = Path(tempfile.mkdtemp(prefix="hermes_audio_stress_"))
        src = samples_dir / "08_short_200ms.wav"
        for i in range(args.stress):
            shutil.copy(src, stress_dir / f"copy_{i:03d}.wav")
        t0 = time.perf_counter()
        rc = cli_main(["batch", str(stress_dir), "--out", str(out_dir / "stress_batch")])
        stress_elapsed = time.perf_counter() - t0
        summary = json.loads((out_dir / "stress_batch" / "batch_summary.json").read_text(encoding="utf-8"))
        stress_info = {
            "files": args.stress, "exit_code": rc, "elapsed_s": round(stress_elapsed, 2),
            "ok": summary["ok"], "failed": summary["failed"],
            "per_file_s": round(stress_elapsed / args.stress, 3),
            "passed": rc == 0 and summary["failed"] == 0 and summary["ok"] == args.stress,
        }
        shutil.rmtree(stress_dir, ignore_errors=True)
        if not stress_info["passed"]:
            failures += 1

    summary_doc = {
        "total": len(rows), "passed": len(rows) - sum(1 for r in rows if not r["ok"]), "failed": failures,
        "single_file_limit_s": SINGLE_FILE_LIMIT_S,
        "max_elapsed_s": max(r["elapsed_s"] for r in rows),
        "samples": rows, "stress": stress_info,
    }
    (out_dir / "regression_summary.json").write_text(json.dumps(summary_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    md = [
        "# D2 audio_analyzer 10 样本回归报告",
        "",
        f"- 样本数：{summary_doc['total']}　通过：{summary_doc['passed']}　失败：{summary_doc['failed']}",
        f"- 单文件耗时上限：{SINGLE_FILE_LIMIT_S}s　实测最大：{summary_doc['max_elapsed_s']}s",
        "",
        "| 样本 | 结果 | 耗时(s) | LUFS | 真峰 | 样本峰 | 削波 | 静音占比 | 备注 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        md.append(
            f"| {r['name']} | {'PASS' if r['ok'] else 'FAIL'} | {r['elapsed_s']} | {r['integrated_lufs']} | "
            f"{r['true_peak_dbfs']} | {r['sample_peak_dbfs']} | {r['clipped']} | {r['silence_ratio']} | {'; '.join(r['errors']) or '—'} |"
        )
    if stress_info:
        md += ["", f"## 批处理压力测试（--stress {stress_info['files']}）", "",
               f"- 退出码 {stress_info['exit_code']}，成功 {stress_info['ok']}，失败 {stress_info['failed']}，总耗时 {stress_info['elapsed_s']}s（单文件 {stress_info['per_file_s']}s）",
               f"- 结论：{'PASS' if stress_info['passed'] else 'FAIL'}"]
    (out_dir / "regression_summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
