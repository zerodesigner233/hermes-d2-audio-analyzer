"""audio_analyzer  Web 控制台 E2E（Playwright，真实浏览器）。

流程：临时样本目录 → 起 uvicorn → 打开控制台 → 选样本分析 / 阈值对比 / 内置自检 / 坏文件报错 → 截图存证。

运行（本机）：
  cd D:/xiangmu/hermes/services/audio_analyzer
  D:/python/python.exe -m unittest discover -s e2e -p "test_*.py" -t . -v
浏览器：优先 Playwright 自带 chromium，失败则用本机 Edge（channel="msedge"）。
"""
from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

SERVICE_ROOT = Path(__file__).resolve().parent.parent
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

import uvicorn  # noqa: E402
from hermes_audio_analyzer.probe import find_tool  # noqa: E402
from hermes_audio_analyzer.web.app import create_app  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

EVIDENCE_DIR = SERVICE_ROOT.parent.parent / "docs" / "evidence" / "e2e"
TIMEOUT_MS = 20000


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _synth(ffmpeg: str, out: Path, args: list[str]) -> None:
    proc = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *args, str(out)],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg 合成失败: {proc.stderr[-300:]}")


class AudioConsoleE2ETest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ff = find_tool("ffmpeg", "HERMES_FFMPEG")
        cls.samples_dir = Path(tempfile.mkdtemp(prefix="hermes_audio_e2e_"))
        _synth(ff, cls.samples_dir / "sine.wav", [
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=2", "-af", "volume=-6dB", "-c:a", "pcm_s16le",
        ])
        _synth(ff, cls.samples_dir / "clip.wav", [
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1", "-af", "volume=40dB", "-c:a", "pcm_s16le",
        ])
        _synth(ff, cls.samples_dir / "tone_silence.wav", [
            "-f", "lavfi", "-i", "sine=f=440:sample_rate=44100:duration=1",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
            "-filter_complex", "[0:a]volume=-6dB[a0];[a0][1:a]concat=n=2:v=0:a=1",
            "-t", "2", "-c:a", "pcm_s16le",
        ])
        (cls.samples_dir / "bad.wav").write_bytes(b"this is not audio, just text bytes\n")

        cls.port = _free_port()
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        app = create_app(cls.samples_dir)
        config = uvicorn.Config(app, host="127.0.0.1", port=cls.port, log_level="error")
        cls.server = uvicorn.Server(config)
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(cls.base_url + "/healthz", timeout=2) as resp:
                    if json.loads(resp.read().decode())["status"] == "ok":
                        break
            except Exception:
                time.sleep(0.2)
        else:
            raise RuntimeError("uvicorn 未在 20s 内就绪")

        cls.pw = sync_playwright().start()
        cls.browser = None
        for kwargs in ({}, {"channel": "msedge"}):
            try:
                cls.browser = cls.pw.chromium.launch(headless=True, **kwargs)
                break
            except Exception:
                continue
        if cls.browser is None:
            cls.pw.stop()
            raise unittest.SkipTest("没有可用浏览器（Playwright chromium 与 Edge 都启不来）")
        EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        try:
            if cls.browser:
                cls.browser.close()
            cls.pw.stop()
            cls.server.should_exit = True
            cls.thread.join(timeout=5)
        finally:
            shutil.rmtree(cls.samples_dir, ignore_errors=True)

    def setUp(self):
        self.page = self.browser.new_page(viewport={"width": 1400, "height": 900})
        self.page.set_default_timeout(TIMEOUT_MS)
        self.page.goto(self.base_url + "/")
        self.page.wait_for_selector("#samples option", state="attached")

    def tearDown(self):
        self.page.close()

    # ---------- helpers ----------
    def _analyze(self, name: str):
        self.page.select_option("#samples", name)
        self.page.click("#btn-analyze")
        self.page.wait_for_function(
            "() => document.getElementById('status').classList.contains('ok')"
            " || document.getElementById('status').classList.contains('error')"
        )
        return self.page

    # ---------- tests ----------
    def test_title_healthz_and_samples(self):
        self.assertEqual(self.page.title(), "hermes audio console")
        self.assertIn("hermes audio console", self.page.inner_text("h1"))
        with urllib.request.urlopen(self.base_url + "/healthz", timeout=5) as resp:
            data = json.loads(resp.read().decode())
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["sample_count"], 4)
        options = self.page.eval_on_selector_all("#samples option", "els => els.map(e => e.value)")
        self.assertEqual(sorted(options), ["bad.wav", "clip.wav", "sine.wav", "tone_silence.wav"])

    def test_analyze_sine_renders_report(self):
        self._analyze("sine.wav")
        status = self.page.locator("#status")
        self.assertIn("ok", status.get_attribute("class") or "")
        self.assertIn("分析完成", status.inner_text())
        self.assertAlmostEqual(
            float(self.page.locator('tr[data-metric="integrated_lufs"] td').nth(1).inner_text().split()[0]), -27.75, delta=0.6
        )
        self.assertIn("-24.1", self.page.locator('tr[data-metric="sample_peak_dbfs"] td').nth(1).inner_text())
        self.assertEqual(self.page.locator('tr[data-metric="clipped"] td').nth(1).inner_text().strip(), "否")
        meta = self.page.locator("#report-meta").inner_text()
        self.assertIn("sine.wav", meta)
        self.assertIn("sha256", meta)
        self.page.screenshot(path=str(EVIDENCE_DIR / "console-analyze.png"), full_page=True)

    def test_analyze_clipped_flags(self):
        self._analyze("clip.wav")
        row = self.page.locator('tr[data-metric="clipped"]')
        self.assertEqual(row.locator("td").nth(1).inner_text().strip(), "是")
        self.assertIn("bad", row.get_attribute("class") or "")

    def test_analyze_bad_file_shows_error(self):
        self._analyze("bad.wav")
        status = self.page.locator("#status")
        self.assertIn("error", status.get_attribute("class") or "")
        self.assertIn("分析失败", status.inner_text())
        self.assertEqual(self.page.locator("#report-rows tr").count(), 0)

    def test_compare_breach_then_pass(self):
        self.page.select_option("#baseline", "sine.wav")
        self.page.select_option("#current", "clip.wav")
        # 严格阈值 → BREACH
        self.page.fill("#thresholds", '{"sample_peak_dbfs": {"max": -30}}')
        self.page.click("#btn-compare")
        self.page.wait_for_function(
            "() => { const c = document.getElementById('compare-status').className; return c === 'breach' || c === 'ok' || c === 'error'; }"
        )
        cs = self.page.locator("#compare-status")
        self.assertEqual(cs.get_attribute("class"), "breach")
        self.assertIn("超阈值", cs.inner_text())
        cell = self.page.locator('#compare-rows tr[data-metric="sample_peak_dbfs"] td.status-BREACH')
        self.assertEqual(cell.inner_text().strip(), "BREACH")
        self.page.screenshot(path=str(EVIDENCE_DIR / "console-compare-breach.png"), full_page=True)

        # 宽松阈值 → 通过
        self.page.fill("#thresholds", '{"sample_peak_dbfs": {"max": 0}}')
        self.page.click("#btn-compare")
        self.page.wait_for_function("() => document.getElementById('compare-status').className === 'ok'")
        self.assertIn("通过", self.page.locator("#compare-status").inner_text())
        self.assertEqual(self.page.locator('#compare-rows tr[data-metric="sample_peak_dbfs"] td.status-OK').inner_text().strip(), "OK")

    def test_selftest_button_all_pass(self):
        self.page.click("#btn-selftest")
        self.page.wait_for_function("() => document.querySelectorAll('#selftest-list li[data-check]').length >= 5")
        fails = self.page.locator("#selftest-list li.FAIL").count()
        self.assertEqual(fails, 0)
        text = self.page.locator("#selftest-list").inner_text()
        for check in ("analyze", "schema_version", "stable_hash", "breach_detection"):
            self.assertIn(check, text)


if __name__ == "__main__":
    unittest.main()
