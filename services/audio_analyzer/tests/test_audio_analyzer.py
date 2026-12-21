"""D2 audio_analyzer 自测（unittest）：解析纯函数 / 合成样本分析 / 确定性 / 阈值对比 / CLI 与退出码。"""
from __future__ import annotations

import atexit
import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from hermes_audio_analyzer import AudioReport, analyze, compare_reports
from hermes_audio_analyzer.cli import (
    EXIT_ANALYSIS_FAILED,
    EXIT_OK,
    EXIT_PARTIAL_FAILURE,
    EXIT_THRESHOLD_BREACH,
    EXIT_USAGE,
    main,
)
from hermes_audio_analyzer.compare import STATUS_BREACH, STATUS_NO_VALUE, STATUS_OK
from hermes_audio_analyzer.features import parse_loudnorm, parse_silencedetect, parse_volumedetect, to_float
from hermes_audio_analyzer.probe import AudioAnalysisError, find_tool, sha256_file
from hermes_audio_analyzer.report import report_to_json, report_to_markdown
from hermes_audio_analyzer.schema import SCHEMA_VERSION

_FIX: dict | None = None


def _synth(ffmpeg: str, out: Path, args: list[str]) -> None:
    import subprocess

    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *args, str(out)],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg 合成失败: {proc.stderr}")


def fixtures() -> dict:
    """一次性合成 5 个测试样本（模块级缓存）。"""
    global _FIX
    if _FIX is not None:
        return _FIX
    ff = find_tool("ffmpeg", "HERMES_FFMPEG")
    d = Path(tempfile.mkdtemp(prefix="hermes_audio_test_"))
    _synth(ff, d / "sine.wav", [
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=2",
        "-af", "volume=-6dB", "-c:a", "pcm_s16le",
    ])
    _synth(ff, d / "clip.wav", [
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1",
        "-af", "volume=40dB", "-c:a", "pcm_s16le",
    ])
    _synth(ff, d / "tone_silence.wav", [
        "-f", "lavfi", "-i", "sine=f=440:sample_rate=44100:duration=1",
        "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
        "-filter_complex", "[0:a]volume=-6dB[a0];[a0][1:a]concat=n=2:v=0:a=1",
        "-t", "2", "-c:a", "pcm_s16le",
    ])
    _synth(ff, d / "silence.wav", [
        "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "1", "-c:a", "pcm_s16le",
    ])
    (d / "bad.wav").write_bytes(b"this is not an audio file, just text bytes\n")
    _FIX = {
        "dir": d,
        "sine": d / "sine.wav",
        "clip": d / "clip.wav",
        "tone_silence": d / "tone_silence.wav",
        "silence": d / "silence.wav",
        "bad": d / "bad.wav",
    }
    atexit.register(lambda: shutil.rmtree(d, ignore_errors=True))
    return _FIX


_REPORT_CACHE: dict[str, AudioReport] = {}


def cached_report(name: str) -> AudioReport:
    """按样本名缓存 analyze 结果（测试提速用；determinism / batch 测试仍直接调 analyze）。"""
    if name not in _REPORT_CACHE:
        _REPORT_CACHE[name] = analyze(fixtures()[name])
    return _REPORT_CACHE[name]


def run_main(argv: list[str]) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        rc = main(argv)
    return rc, buf.getvalue()


class ParseHelpersTest(unittest.TestCase):
    def test_to_float_handles_inf_and_garbage(self):
        self.assertIsNone(to_float("-inf"))
        self.assertIsNone(to_float("inf"))
        self.assertIsNone(to_float("N/A"))
        self.assertIsNone(to_float(None))
        self.assertEqual(to_float("-27.75"), -27.75)

    def test_parse_loudnorm_json(self):
        stderr = (
            "[Parsed_loudnorm_0 @ 000] \n{\n\t\"input_i\" : \"-27.75\",\n\t\"input_tp\" : \"-24.06\",\n"
            "\t\"input_lra\" : \"0.00\",\n\t\"input_thresh\" : \"-37.75\",\n\t\"output_i\" : \"-24.05\"\n}\n"
        )
        r = parse_loudnorm(stderr)
        self.assertEqual(r.integrated_lufs, -27.75)
        self.assertEqual(r.true_peak_dbfs, -24.06)
        self.assertEqual(r.lra_lu, 0.0)

    def test_parse_loudnorm_silent_input(self):
        r = parse_loudnorm('{\n "input_i" : "-inf",\n "input_tp" : "-inf"\n}')
        self.assertIsNone(r.integrated_lufs)
        self.assertIsNone(r.true_peak_dbfs)

    def test_parse_volumedetect(self):
        stderr = (
            "[Parsed_volumedetect_0 @ 0] mean_volume: -27.1 dB\n"
            "[Parsed_volumedetect_0 @ 0] max_volume: -24.1 dB\n"
            "[Parsed_volumedetect_0 @ 0] histogram_24db: 25600\n"
        )
        r = parse_volumedetect(stderr)
        self.assertEqual(r.mean_rms_dbfs, -27.1)
        self.assertEqual(r.max_peak_dbfs, -24.1)

    def test_parse_silencedetect_open_end_uses_total_duration(self):
        stderr = "[Parsed_silencedetect_0 @ 0] silence_start: 1\n"
        r = parse_silencedetect(stderr, total_duration_s=2.0)
        self.assertEqual(len(r.segments), 1)
        self.assertEqual(r.segments[0]["start_s"], 1.0)
        self.assertEqual(r.segments[0]["end_s"], 2.0)
        self.assertEqual(r.segments[0]["duration_s"], 1.0)

    def test_parse_silencedetect_pairs(self):
        stderr = (
            "[x] silence_start: 1\n"
            "[x] silence_end: 2 | silence_duration: 1\n"
            "[x] silence_start: 3.5\n"
            "[x] silence_end: 4 | silence_duration: 0.5\n"
        )
        r = parse_silencedetect(stderr, total_duration_s=10.0)
        self.assertEqual(len(r.segments), 2)
        self.assertEqual(r.segments[1]["duration_s"], 0.5)


class AnalyzeSineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fx = fixtures()
        cls.report = cached_report("sine")

    def test_input_metadata_and_hash(self):
        r = self.report
        self.assertEqual(r.schema_version, SCHEMA_VERSION)
        self.assertEqual(r.input.path, "sine.wav")
        self.assertEqual(r.input.sha256, sha256_file(self.fx["sine"]))
        self.assertEqual(r.input.sha256[:64], r.input.sha256)
        self.assertEqual(len(r.input.sha256), 64)
        self.assertEqual(r.input.codec, "pcm_s16le")
        self.assertEqual(r.input.sample_rate, 44100)
        self.assertEqual(r.input.channels, 1)
        self.assertAlmostEqual(r.input.duration_s, 2.0, delta=0.05)
        self.assertGreater(r.input.size_bytes, 1000)

    def test_loudness_and_peaks(self):
        m = self.report.metrics
        self.assertIsNotNone(m.integrated_lufs)
        self.assertTrue(-35.0 < m.integrated_lufs < -20.0, m.integrated_lufs)
        self.assertAlmostEqual(m.sample_peak_dbfs, -24.1, delta=0.4)
        self.assertIsNotNone(m.true_peak_dbfs)
        self.assertLessEqual(abs(m.true_peak_dbfs - m.sample_peak_dbfs), 1.0)
        self.assertAlmostEqual(m.rms_dbfs, -27.1, delta=0.5)
        self.assertTrue(m.true_peak_is_approx)

    def test_not_clipped_and_no_warnings(self):
        self.assertFalse(self.report.metrics.clipped)
        self.assertEqual(self.report.warnings, [])

    def test_silence_none_for_continuous_sine(self):
        self.assertEqual(self.report.metrics.silence_segments, [])
        self.assertEqual(self.report.metrics.silence_ratio, 0.0)

    def test_band_energy_mid_dominant_for_440hz(self):
        b = self.report.metrics.band
        self.assertEqual(b.band_edges_hz, (250.0, 4000.0))
        for v in (b.low_rms_dbfs, b.mid_rms_dbfs, b.high_rms_dbfs):
            self.assertIsNotNone(v)
        self.assertGreater(b.mid_rms_dbfs, b.low_rms_dbfs + 3.0)
        self.assertGreater(b.mid_rms_dbfs, b.high_rms_dbfs + 10.0)


class AnalyzeEdgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fx = fixtures()

    def test_clipped_file_is_flagged(self):
        r = cached_report("clip")
        self.assertTrue(r.metrics.clipped)
        self.assertGreaterEqual(r.metrics.sample_peak_dbfs, -0.1)
        self.assertTrue(any("clipping" in w for w in r.warnings), r.warnings)

    def test_tone_plus_silence_detected(self):
        r = cached_report("tone_silence")
        self.assertGreaterEqual(len(r.metrics.silence_segments), 1)
        self.assertTrue(0.3 <= r.metrics.silence_ratio <= 0.7, r.metrics.silence_ratio)
        seg = r.metrics.silence_segments[0]
        self.assertGreater(seg.start_s, 0.5)
        self.assertGreaterEqual(seg.duration_s, 0.5)

    def test_pure_silence_has_no_loudness_value(self):
        r = cached_report("silence")
        self.assertIsNone(r.metrics.integrated_lufs)
        self.assertIsNone(r.metrics.true_peak_dbfs)
        self.assertGreaterEqual(r.metrics.silence_ratio, 0.99)
        self.assertFalse(r.metrics.clipped)
        self.assertTrue(any("loudness unavailable" in w for w in r.warnings), r.warnings)

    def test_bad_file_raises_analysis_error(self):
        with self.assertRaises(AudioAnalysisError):
            analyze(self.fx["bad"])

    def test_missing_file_raises_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            analyze(self.fx["dir"] / "does_not_exist.wav")


class DeterminismAndReportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fx = fixtures()
        cls.r1 = analyze(cls.fx["sine"])
        cls.r2 = analyze(cls.fx["sine"])

    def test_stable_hash_identical_across_runs(self):
        self.assertEqual(self.r1.stable_hash(), self.r2.stable_hash())
        self.assertNotIn("analyzed_at", self.r1.stable_dict())

    def test_json_roundtrip(self):
        raw = report_to_json(self.r1)
        again = AudioReport.model_validate_json(raw)
        self.assertEqual(again.stable_hash(), self.r1.stable_hash())
        self.assertEqual(again.input.sha256, self.r1.input.sha256)

    def test_markdown_contains_required_sections(self):
        md = report_to_markdown(self.r1)
        for token in ("integrated_lufs", "LUFS", "true_peak_dbfs", "SHA-256", "## 静音段", "stable_hash", "schema_version"):
            self.assertIn(token, md, token)

    def test_report_json_excludes_absolute_path(self):
        raw = report_to_json(self.r1)
        self.assertIn('"path": "sine.wav"', raw)
        self.assertNotIn(str(self.fx["dir"]).replace("\\", "\\\\"), raw)


class CompareTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fx = fixtures()
        cls.sine = cached_report("sine")
        cls.clip = cached_report("clip")

    def test_identical_no_breach_and_no_change(self):
        loose = {"integrated_lufs": {"min": -40, "max": 0}, "true_peak_dbfs": {"max": 0}}
        res = compare_reports(self.sine, self.sine, loose)
        self.assertTrue(res.ok)
        self.assertEqual(res.breaches, [])
        self.assertEqual(res.changed, [])
        statuses = {r.metric: r.status for r in res.rows}
        self.assertEqual(statuses["integrated_lufs"], STATUS_OK)

    def test_threshold_breach(self):
        res = compare_reports(self.sine, self.sine, {"true_peak_dbfs": {"max": -30.0}})
        self.assertFalse(res.ok)
        self.assertIn("true_peak_dbfs", res.breaches)
        row = next(r for r in res.rows if r.metric == "true_peak_dbfs")
        self.assertEqual(row.status, STATUS_BREACH)
        self.assertIn("> max -30.0", row.note)

    def test_change_between_samples_detected(self):
        res = compare_reports(self.sine, self.clip, {"true_peak_dbfs": {"max": -1.0}})
        self.assertIn("sample_peak_dbfs", res.changed)
        self.assertIn("duration_s", res.changed)  # 2s vs 1s
        row = next(r for r in res.rows if r.metric == "sample_peak_dbfs")
        self.assertGreater(row.delta, 20.0)

    def test_default_thresholds_used_when_none(self):
        res = compare_reports(self.sine, self.sine)
        # 默认阈值 integrated_lufs min=-24，而 -6dB 正弦约 -27.75 → 应报 BREACH
        self.assertIn("integrated_lufs", res.breaches)

    def test_unknown_metric_no_value_not_breach(self):
        res = compare_reports(self.sine, self.sine, {"no_such_metric": {"min": 1}})
        row = next(r for r in res.rows if r.metric == "no_such_metric")
        self.assertEqual(row.status, STATUS_NO_VALUE)
        self.assertNotIn("no_such_metric", res.breaches)

    def test_accepts_dict_inputs(self):
        import json as _json

        b = _json.loads(report_to_json(self.sine))
        c = _json.loads(report_to_json(self.sine))
        res = compare_reports(b, c, {"silence_ratio": {"max": 0.5}})
        self.assertTrue(res.ok)


class CliTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fx = fixtures()

    def test_version_flag(self):
        rc, out = run_main(["--version"])
        self.assertEqual(rc, EXIT_OK)
        self.assertIn("hermes-audio-analyzer", out)

    def test_no_subcommand_prints_help_returns_usage(self):
        rc, out = run_main([])
        self.assertEqual(rc, EXIT_USAGE)
        self.assertIn("analyze", out)

    def test_analyze_writes_json_and_md(self):
        out_dir = self.fx["dir"] / "cli_out"
        rc, _ = run_main(["analyze", str(self.fx["sine"]), "--out", str(out_dir)])
        self.assertEqual(rc, EXIT_OK)
        j = out_dir / "sine.report.json"
        m = out_dir / "sine.report.md"
        self.assertTrue(j.exists() and m.exists())
        data = json.loads(j.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_version"], SCHEMA_VERSION)

    def test_analyze_stdout_prints_only_json(self):
        rc, out = run_main(["analyze", str(self.fx["sine"]), "--stdout"])
        self.assertEqual(rc, EXIT_OK)
        data = json.loads(out)
        self.assertEqual(data["input"]["path"], "sine.wav")

    def test_analyze_missing_file_returns_usage(self):
        rc, _ = run_main(["analyze", str(self.fx["dir"] / "nope.wav")])
        self.assertEqual(rc, EXIT_USAGE)

    def test_analyze_bad_audio_returns_analysis_failed(self):
        rc, _ = run_main(["analyze", str(self.fx["bad"])])
        self.assertEqual(rc, EXIT_ANALYSIS_FAILED)

    def test_compare_exit_codes_and_output(self):
        base = self.fx["dir"] / "base.json"
        base.write_text(report_to_json(cached_report("sine")), encoding="utf-8")
        cur = self.fx["dir"] / "cur.json"
        cur.write_text(report_to_json(cached_report("sine")), encoding="utf-8")
        strict = self.fx["dir"] / "strict.json"
        strict.write_text(json.dumps({"true_peak_dbfs": {"max": -30.0}}), encoding="utf-8")
        loose = self.fx["dir"] / "loose.json"
        loose.write_text(json.dumps({"true_peak_dbfs": {"max": 0.0}}), encoding="utf-8")

        out_dir = self.fx["dir"] / "cmp_out"
        rc, out = run_main(["compare", "--baseline", str(base), "--current", str(cur),
                            "--thresholds", str(strict), "--out", str(out_dir)])
        self.assertEqual(rc, EXIT_THRESHOLD_BREACH)
        self.assertIn("BREACH", out)
        self.assertTrue((out_dir / "compare.json").exists() and (out_dir / "compare.md").exists())

        rc2, out2 = run_main(["compare", "--baseline", str(base), "--current", str(cur),
                              "--thresholds", str(loose)])
        self.assertEqual(rc2, EXIT_OK)
        self.assertIn("通过", out2)

    def test_compare_missing_file_returns_usage(self):
        rc, _ = run_main(["compare", "--baseline", "nope.json", "--current", "nope2.json"])
        self.assertEqual(rc, EXIT_USAGE)

    def test_batch_ok(self):
        d = self.fx["dir"] / "batch_ok"
        d.mkdir(exist_ok=True)
        shutil.copy(self.fx["sine"], d / "sine.wav")
        shutil.copy(self.fx["tone_silence"], d / "tone_silence.wav")
        out = self.fx["dir"] / "batch_ok_out"
        rc, _ = run_main(["batch", str(d), "--out", str(out)])
        self.assertEqual(rc, EXIT_OK)
        summary = json.loads((out / "batch_summary.json").read_text(encoding="utf-8"))
        self.assertEqual((summary["total"], summary["ok"], summary["failed"]), (2, 2, 0))
        self.assertTrue((out / "batch_summary.md").exists())

    def test_batch_failure_isolated(self):
        d = self.fx["dir"] / "batch_mixed"
        d.mkdir(exist_ok=True)
        shutil.copy(self.fx["sine"], d / "sine.wav")
        shutil.copy(self.fx["bad"], d / "bad.wav")
        out = self.fx["dir"] / "batch_mixed_out"
        rc, _ = run_main(["batch", str(d), "--out", str(out)])
        self.assertEqual(rc, EXIT_PARTIAL_FAILURE)
        summary = json.loads((out / "batch_summary.json").read_text(encoding="utf-8"))
        self.assertEqual((summary["total"], summary["ok"], summary["failed"]), (2, 1, 1))
        self.assertEqual(summary["failures"][0]["file"], "bad.wav")
        self.assertTrue(summary["failures"][0]["error"])

    def test_batch_missing_dir_returns_usage(self):
        rc, _ = run_main(["batch", str(self.fx["dir"] / "no_such_dir")])
        self.assertEqual(rc, EXIT_USAGE)


if __name__ == "__main__":
    unittest.main()
