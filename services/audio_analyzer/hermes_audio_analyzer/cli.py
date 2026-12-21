"""audio-analyzer CLI。

退出码（DES-05 契约）：
  0 成功；2 参数/输入文件错误；3 分析失败（ffmpeg/ffprobe 错误或非音频）；
  4 compare 有超阈值项（BREACH）；5 batch 部分文件失败。

用法：
  python -m hermes_audio_analyzer analyze song.wav --out reports
  python -m hermes_audio_analyzer compare --baseline a.report.json --current b.report.json --thresholds th.json
  python -m hermes_audio_analyzer batch ./samples --out reports
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .analyzer import analyze
from .compare import DEFAULT_THRESHOLDS, compare_reports
from .probe import AudioAnalysisError
from .report import batch_to_markdown, compare_to_markdown, report_to_json, report_to_markdown
from .schema import ANALYZER_VERSION, SCHEMA_VERSION

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_ANALYSIS_FAILED = 3
EXIT_THRESHOLD_BREACH = 4
EXIT_PARTIAL_FAILURE = 5

AUDIO_EXTENSIONS = {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac", ".aiff", ".aif", ".opus"}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="hermes-audio-analyzer",
        description="D2 音频特征分析 CLI：音频文件 → 客观指标 JSON + Markdown（不输出主观调音建议）",
    )
    p.add_argument("--version", action="store_true", help="打印版本并退出")
    sub = p.add_subparsers(dest="cmd")

    pa = sub.add_parser("analyze", help="分析单个文件，输出 <stem>.report.json / .md")
    pa.add_argument("file")
    pa.add_argument("--out", default=".", help="输出目录（默认当前目录）")
    pa.add_argument("--stdout", action="store_true", help="把 JSON 打到 stdout（不写文件）")
    pa.add_argument("--timeout", type=float, default=120.0, help="单次 ffmpeg 调用的超时秒数")

    pc = sub.add_parser("compare", help="baseline 与 current 报告做阈值对比（有 BREACH 退出码 4）")
    pc.add_argument("--baseline", required=True)
    pc.add_argument("--current", required=True)
    pc.add_argument("--thresholds", default=None, help="阈值 JSON；缺省用内置默认阈值")
    pc.add_argument("--delta-tolerance", type=float, default=0.0)
    pc.add_argument("--out", default=None, help="可选输出目录（写 compare.json / compare.md）")

    pb = sub.add_parser("batch", help="目录批处理（失败隔离，有失败退出码 5）")
    pb.add_argument("directory")
    pb.add_argument("--out", default=None, help="输出目录（默认与被分析目录相同）")
    pb.add_argument("--timeout", type=float, default=120.0)

    return p


def _load_json(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def cmd_analyze(args) -> int:
    try:
        report = analyze(args.file, timeout=args.timeout)
    except FileNotFoundError:
        print(f"[error] 文件不存在: {args.file}", file=sys.stderr)
        return EXIT_USAGE
    except AudioAnalysisError as exc:
        print(f"[error] 分析失败: {exc}", file=sys.stderr)
        return EXIT_ANALYSIS_FAILED
    if args.stdout:
        print(report_to_json(report), end="")
        return EXIT_OK
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(args.file).stem
    json_path = out_dir / f"{stem}.report.json"
    md_path = out_dir / f"{stem}.report.md"
    json_path.write_text(report_to_json(report), encoding="utf-8")
    md_path.write_text(report_to_markdown(report), encoding="utf-8")
    print(f"[ok] {args.file} → {json_path} , {md_path}")
    return EXIT_OK


def cmd_compare(args) -> int:
    try:
        baseline = _load_json(args.baseline)
        current = _load_json(args.current)
        thresholds = _load_json(args.thresholds) if args.thresholds else DEFAULT_THRESHOLDS
    except FileNotFoundError as exc:
        print(f"[error] 文件不存在: {exc.filename or exc}", file=sys.stderr)
        return EXIT_USAGE
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"[error] JSON 无法解析: {exc}", file=sys.stderr)
        return EXIT_USAGE
    try:
        result = compare_reports(baseline, current, thresholds, delta_tolerance=args.delta_tolerance)
    except Exception as exc:  # schema 不匹配等
        print(f"[error] 报告不符合 schema: {exc}", file=sys.stderr)
        return EXIT_USAGE
    md = compare_to_markdown(result)
    if args.out:
        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "compare.json").write_text(
            json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (out_dir / "compare.md").write_text(md, encoding="utf-8")
    print(md)
    return EXIT_OK if result.ok else EXIT_THRESHOLD_BREACH


def cmd_batch(args) -> int:
    directory = Path(args.directory)
    if not directory.is_dir():
        print(f"[error] 目录不存在: {directory}", file=sys.stderr)
        return EXIT_USAGE
    out_dir = Path(args.out) if args.out else directory
    out_dir.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS)
    summary: dict = {"directory": str(directory), "total": len(files), "ok": 0, "failed": 0, "files": [], "failures": []}
    for f in files:
        try:
            report = analyze(f, timeout=args.timeout)
        except (AudioAnalysisError, FileNotFoundError) as exc:
            summary["failed"] += 1
            summary["failures"].append({"file": f.name, "error": str(exc)})
            summary["files"].append({"file": f.name, "ok": False})
            continue
        summary["ok"] += 1
        (out_dir / f"{f.stem}.report.json").write_text(report_to_json(report), encoding="utf-8")
        (out_dir / f"{f.stem}.report.md").write_text(report_to_markdown(report), encoding="utf-8")
        summary["files"].append({
            "file": f.name,
            "ok": True,
            "report": f"{f.stem}.report.json",
            "warnings": report.warnings,
            "metrics": {
                "integrated_lufs": report.metrics.integrated_lufs,
                "true_peak_dbfs": report.metrics.true_peak_dbfs,
                "sample_peak_dbfs": report.metrics.sample_peak_dbfs,
                "clipped": report.metrics.clipped,
                "silence_ratio": report.metrics.silence_ratio,
            },
        })
    (out_dir / "batch_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "batch_summary.md").write_text(batch_to_markdown(summary), encoding="utf-8")
    print(f"[batch] total={summary['total']} ok={summary['ok']} failed={summary['failed']} → {out_dir}")
    return EXIT_OK if summary["failed"] == 0 else EXIT_PARTIAL_FAILURE


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.version:
        print(f"{ANALYZER_VERSION} (schema {SCHEMA_VERSION})")
        return EXIT_OK
    if args.cmd == "analyze":
        return cmd_analyze(args)
    if args.cmd == "compare":
        return cmd_compare(args)
    if args.cmd == "batch":
        return cmd_batch(args)
    parser.print_help()
    return EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())
