"""外部工具定位 + ffprobe 元信息 + sha256 + 版本号。"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path


class AudioAnalysisError(RuntimeError):
    """ffmpeg / ffprobe 分析失败（无法解码、非音频文件、超时等）。"""


def find_tool(name: str, env_var: str) -> str:
    """定位 ffmpeg/ffprobe。

    顺序：环境变量指定 → HERMES_FFMPEG_DIR（默认 D:/Hermes/tools/ffmpeg/bin，D 盘副本）→ PATH。
    为什么先看 D 盘目录：Windows 上 Hermes 自带的 ffmpeg 在 Program Files\\WindowsApps 包目录里，
    原生 Python subprocess 调它会 WinError 5 拒绝访问（MSYS bash 能跑，Python 不能），所以放一份副本在 D 盘。
    """
    override = os.environ.get(env_var)
    if override and Path(override).exists():
        return override
    fallback_dir = Path(os.environ.get("HERMES_FFMPEG_DIR", "D:/Hermes/tools/ffmpeg/bin"))
    for cand in (fallback_dir / name, fallback_dir / f"{name}.exe"):
        if cand.is_file():
            return str(cand)
    found = shutil.which(name)
    if not found:
        raise AudioAnalysisError(
            f"找不到 {name}（可安装 ffmpeg，或用环境变量 {env_var} 指定可执行文件，或设置 HERMES_FFMPEG_DIR）"
        )
    return found


def run_capture(cmd: list[str], timeout: float = 120.0) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise AudioAnalysisError(f"命令超时（>{timeout}s）: {cmd[0]}") from exc


@lru_cache(maxsize=8)
def tool_version(exe: str) -> str:
    proc = run_capture([exe, "-version"], timeout=30)
    first = (proc.stdout or proc.stderr or "").splitlines()
    return first[0].strip() if first else ""


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(chunk_size), b""):
            h.update(chunk)
    return h.hexdigest()


def probe_audio(path: Path, ffprobe: str) -> dict:
    """返回 {format_name, codec, sample_rate, channels, duration_s, bit_rate}。失败抛 AudioAnalysisError。"""
    proc = run_capture(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    )
    if proc.returncode != 0:
        raise AudioAnalysisError(f"ffprobe 失败: {(proc.stderr or '').strip()[:200] or '未知错误'}")
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise AudioAnalysisError("ffprobe 输出不是 JSON") from exc
    streams = [s for s in data.get("streams", []) if s.get("codec_type") == "audio"]
    if not streams:
        raise AudioAnalysisError("输入不含音频流")
    st = streams[0]
    fmt = data.get("format", {})

    def _float(v, default=0.0):
        try:
            return float(v)
        except (TypeError, ValueError):
            return default

    duration = _float(fmt.get("duration"), 0.0) or _float(st.get("duration"), 0.0)
    bit_rate_raw = fmt.get("bit_rate") or st.get("bit_rate")
    return {
        "format_name": str(fmt.get("format_name", "")),
        "codec": str(st.get("codec_name", "")),
        "sample_rate": int(_float(st.get("sample_rate"), 0.0)),
        "channels": int(_float(st.get("channels"), 0.0)),
        "duration_s": round(duration, 6),
        "bit_rate": int(bit_rate_raw) if bit_rate_raw not in (None, "") else None,
    }
