"""audio_analyzer 内置 Web 控制台（软件内直接测试）：FastAPI + 单页 HTML。

- GET  /                      控制台页面（选样本 → 分析 → 看报告；选两个样本 → 阈值对比；内置自检）
- GET  /healthz               健康检查
- GET  /api/samples           列出 samples_dir 里的音频文件
- POST /api/analyze           {"name": "sine.wav"} → AudioReport dict
- POST /api/compare           {"baseline": "a.wav", "current": "b.wav", "thresholds": {...}} → CompareResult dict
- POST /api/selftest          内置自检（analyze + schema + 阈值告警路径），返回 {"ok", "checks":[...]}

启动：python -m hermes_audio_analyzer.web --samples <dir> --port 8765
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from ..analyzer import analyze
from ..cli import AUDIO_EXTENSIONS
from ..compare import DEFAULT_THRESHOLDS, compare_reports
from ..probe import AudioAnalysisError
from ..schema import SCHEMA_VERSION, AudioReport

STATIC_DIR = Path(__file__).resolve().parent / "static"
_INDEX = STATIC_DIR / "index.html"


class AnalyzeRequest(BaseModel):
    name: str


class CompareRequest(BaseModel):
    baseline: str
    current: str
    thresholds: dict[str, dict[str, float]] | None = None


class _ReportCache:
    """按 (文件名, mtime, size) 缓存分析结果，避免同一文件反复调 ffmpeg。"""

    def __init__(self, samples_dir: Path):
        self.samples_dir = samples_dir
        self._cache: dict[tuple[str, float, int], AudioReport] = {}

    def list_samples(self) -> list[dict]:
        if not self.samples_dir.is_dir():
            return []
        out = []
        for p in sorted(self.samples_dir.iterdir()):
            if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS:
                st = p.stat()
                out.append({"name": p.name, "size_bytes": st.st_size})
        return out

    def resolve(self, name: str) -> Path | None:
        if not name or Path(name).name != name:
            return None
        p = self.samples_dir / name
        if not p.is_file() or p.suffix.lower() not in AUDIO_EXTENSIONS:
            return None
        return p

    def get(self, name: str) -> AudioReport:
        p = self.resolve(name)
        if p is None:
            raise FileNotFoundError(name)
        st = p.stat()
        key = (name, st.st_mtime, st.st_size)
        if key not in self._cache:
            self._cache[key] = analyze(p)
        return self._cache[key]


def create_app(samples_dir: str | Path) -> FastAPI:
    samples = Path(samples_dir)
    cache = _ReportCache(samples)
    app = FastAPI(title="hermes audio console", version=SCHEMA_VERSION)

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        return HTMLResponse(_INDEX.read_text(encoding="utf-8"))

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok", "samples_dir": str(samples), "sample_count": len(cache.list_samples())}

    @app.get("/api/samples")
    def api_samples() -> dict:
        return {"samples": cache.list_samples(), "default_thresholds": DEFAULT_THRESHOLDS}

    @app.post("/api/analyze")
    def api_analyze(req: AnalyzeRequest) -> Any:
        try:
            report = cache.get(req.name)
        except FileNotFoundError:
            return JSONResponse({"ok": False, "error": f"样本不存在或不是音频文件: {req.name}"}, status_code=400)
        except AudioAnalysisError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return {"ok": True, "report": report.model_dump(mode="json")}

    @app.post("/api/compare")
    def api_compare(req: CompareRequest) -> Any:
        thresholds = req.thresholds if req.thresholds is not None else DEFAULT_THRESHOLDS
        try:
            base = cache.get(req.baseline)
            cur = cache.get(req.current)
        except FileNotFoundError as exc:
            return JSONResponse({"ok": False, "error": f"样本不存在: {exc}"}, status_code=400)
        except AudioAnalysisError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        try:
            result = compare_reports(base, cur, thresholds)
        except Exception as exc:  # 阈值 JSON 形状不对
            return JSONResponse({"ok": False, "error": f"阈值格式错误: {exc}"}, status_code=400)
        return {"ok": True, "compare": result.to_dict()}

    @app.post("/api/selftest")
    def api_selftest() -> dict:
        checks: list[dict] = []
        samples_list = cache.list_samples()
        checks.append({"name": "samples_listed", "ok": len(samples_list) > 0, "detail": f"{len(samples_list)} 个样本"})
        if not samples_list:
            return {"ok": False, "checks": checks}
        # 选第一个能成功分析的样本（目录里可能有坏文件，如 bad.wav 排在最前）
        r = None
        chosen = None
        skipped: list[str] = []
        for item in samples_list:
            name = item["name"]
            try:
                r = cache.get(name)
                chosen = name
                break
            except (AudioAnalysisError, FileNotFoundError) as exc:
                skipped.append(f"{name}: {exc}")
        if r is None:
            checks.append({"name": "analyze", "ok": False, "detail": "; ".join(skipped)[:200]})
            return {"ok": False, "checks": checks}
        checks.append({"name": "analyze", "ok": True, "detail": f"{chosen}（跳过不可分析样本 {len(skipped)} 个）"})
        checks.append({"name": "schema_version", "ok": r.schema_version == SCHEMA_VERSION, "detail": r.schema_version})
        checks.append({
            "name": "stable_hash",
            "ok": r.stable_hash() == cache.get(name).stable_hash(),
            "detail": r.stable_hash()[:16],
        })
        strict = compare_reports(r, r, {"sample_peak_dbfs": {"max": -200.0}})
        checks.append({"name": "breach_detection", "ok": not strict.ok, "detail": str(strict.breaches)})
        loose = compare_reports(r, r, {"sample_peak_dbfs": {"max": 0.0}})
        checks.append({"name": "pass_when_within_threshold", "ok": loose.ok, "detail": "ok" if loose.ok else "unexpected"})
        return {"ok": all(c["ok"] for c in checks), "checks": checks}

    return app
