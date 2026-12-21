"""audio_analyzer 冒烟测试（ST-01，unittest，不依赖 pytest）。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SERVICE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = SERVICE_ROOT.parents[1]

for _p in (REPO_ROOT / "platform", SERVICE_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


def _py_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(REPO_ROOT / "platform"), str(SERVICE_ROOT)])
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    return env


class TestAudioAnalyzerSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from hermes_audio_analyzer.probe import find_tool

        cls._tmp = tempfile.TemporaryDirectory(prefix="hermes_audio_smoke_")
        cls.tmp_dir = Path(cls._tmp.name)
        cls.wav_path = cls.tmp_dir / "tone_1s.wav"
        cls.bad_path = cls.tmp_dir / "not_audio.wav"
        cls.bad_path.write_bytes(b"plain text, definitely not a wav file\n")

        ffmpeg = find_tool("ffmpeg", "HERMES_FFMPEG")
        proc = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:sample_rate=44100:duration=1",
                "-af",
                "volume=-6dB",
                "-c:a",
                "pcm_s16le",
                str(cls.wav_path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg 合成测试样本失败: {proc.stderr}")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_import(self) -> None:
        import hermes_audio_analyzer

        self.assertTrue(hasattr(hermes_audio_analyzer, "analyze"))

    def test_cli_help(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "hermes_audio_analyzer", "--help"],
            cwd=str(SERVICE_ROOT),
            env=_py_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for sub in ("analyze", "compare", "batch"):
            self.assertIn(sub, proc.stdout)

    def test_web_cli_help(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "hermes_audio_analyzer.web", "--help"],
            cwd=str(SERVICE_ROOT),
            env=_py_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--samples", proc.stdout)

    def test_web_healthz(self) -> None:
        from fastapi.testclient import TestClient
        from hermes_audio_analyzer.web.app import create_app

        client = TestClient(create_app(self.tmp_dir))
        resp = client.get("/healthz")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json().get("status"), "ok")

    def test_cli_analyze_synthetic_sample(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "hermes_audio_analyzer", "analyze", str(self.wav_path), "--stdout"],
            cwd=str(SERVICE_ROOT),
            env=_py_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report.get("schema_version"), "1.0")
        self.assertGreater(report["input"]["duration_s"], 0.9)
        self.assertIsNotNone(report["metrics"]["integrated_lufs"])
        self.assertIsNotNone(report["metrics"]["sample_peak_dbfs"])

    def test_negative_missing_file(self) -> None:
        missing = self.tmp_dir / "does_not_exist.wav"
        proc = subprocess.run(
            [sys.executable, "-m", "hermes_audio_analyzer", "analyze", str(missing), "--stdout"],
            cwd=str(SERVICE_ROOT),
            env=_py_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        self.assertEqual(proc.returncode, 2)

    def test_negative_corrupt_audio(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "hermes_audio_analyzer", "analyze", str(self.bad_path), "--stdout"],
            cwd=str(SERVICE_ROOT),
            env=_py_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        self.assertEqual(proc.returncode, 3)


if __name__ == "__main__":
    unittest.main()
