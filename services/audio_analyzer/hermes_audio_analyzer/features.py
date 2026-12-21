"""ffmpeg 测量：EBU R128 响度/真峰（loudnorm）、音量和峰值（volumedetect）、静音（silencedetect）、三频段能量。

所有解析函数都是纯函数（输入 ffmpeg 的 stderr 文本），便于单测与复现。
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from .probe import AudioAnalysisError, run_capture

_LOUDNORM_JSON_RE = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}", re.S)
_MEAN_RE = re.compile(r"mean_volume:\s*(-?[\d.]+|-?inf)\s*dB")
_MAX_RE = re.compile(r"max_volume:\s*(-?[\d.]+|-?inf)\s*dB")
_SIL_START_RE = re.compile(r"silence_start:\s*(-?[\d.]+)")
_SIL_END_RE = re.compile(r"silence_end:\s*([\d.]+)\s*\|\s*silence_duration:\s*([\d.]+)")

SILENCE_NOISE_DB = -50.0
SILENCE_MIN_DURATION_S = 0.5
BAND_LOW_EDGE_HZ = 250.0
BAND_HIGH_EDGE_HZ = 4000.0


def to_float(raw) -> float | None:
    """'-inf' / 'N/A' / nan → None；其余转 float。"""
    if raw is None:
        return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    if math.isnan(v) or math.isinf(v):
        return None
    return v


@dataclass
class LoudnessResult:
    integrated_lufs: float | None = None
    true_peak_dbfs: float | None = None
    lra_lu: float | None = None


@dataclass
class VolumeResult:
    mean_rms_dbfs: float | None = None
    max_peak_dbfs: float | None = None


@dataclass
class SilenceResult:
    segments: list[dict] = field(default_factory=list)


def parse_loudnorm(stderr: str) -> LoudnessResult:
    """解析 loudnorm=print_format=json 的 JSON 块（input_i / input_tp / input_lra）。"""
    matches = _LOUDNORM_JSON_RE.findall(stderr or "")
    if not matches:
        return LoudnessResult()
    try:
        data = json.loads(matches[-1])
    except json.JSONDecodeError:
        return LoudnessResult()
    return LoudnessResult(
        integrated_lufs=to_float(data.get("input_i")),
        true_peak_dbfs=to_float(data.get("input_tp")),
        lra_lu=to_float(data.get("input_lra")),
    )


def parse_volumedetect(stderr: str) -> VolumeResult:
    text = stderr or ""
    mean_m = _MEAN_RE.search(text)
    max_m = _MAX_RE.search(text)
    return VolumeResult(
        mean_rms_dbfs=to_float(mean_m.group(1)) if mean_m else None,
        max_peak_dbfs=to_float(max_m.group(1)) if max_m else None,
    )


def parse_silencedetect(stderr: str, total_duration_s: float) -> SilenceResult:
    """解析 silencedetect 的 start/end 行；结尾只有 start 没有 end 时按到文件末尾算。"""
    open_start: float | None = None
    segments: list[dict] = []
    for line in (stderr or "").splitlines():
        ms = _SIL_START_RE.search(line)
        if ms:
            open_start = float(ms.group(1))
            continue
        me = _SIL_END_RE.search(line)
        if me and open_start is not None:
            end = float(me.group(1))
            dur = float(me.group(2))
            segments.append({"start_s": round(max(0.0, open_start), 3), "end_s": round(end, 3), "duration_s": round(dur, 3)})
            open_start = None
    if open_start is not None and total_duration_s > open_start:
        end = total_duration_s
        segments.append({
            "start_s": round(max(0.0, open_start), 3),
            "end_s": round(end, 3),
            "duration_s": round(end - open_start, 3),
        })
    return SilenceResult(segments=segments)


def _run_filter(ffmpeg: str, path: Path, filter_str: str, timeout: float = 120.0) -> str:
    proc = run_capture(
        [ffmpeg, "-hide_banner", "-nostats", "-i", str(path), "-af", filter_str, "-f", "null", "-"],
        timeout=timeout,
    )
    err = proc.stderr or ""
    if proc.returncode != 0 and "Error" in err:
        raise AudioAnalysisError(f"ffmpeg 滤波失败（{filter_str}）: {err.strip().splitlines()[-1][:160] if err.strip() else ''}")
    return err


def measure_loudness(ffmpeg: str, path: Path, timeout: float = 120.0) -> LoudnessResult:
    err = _run_filter(ffmpeg, path, "loudnorm=print_format=json", timeout=timeout)
    return parse_loudnorm(err)


def measure_volume(ffmpeg: str, path: Path, filter_prefix: str = "", timeout: float = 120.0) -> VolumeResult:
    flt = f"{filter_prefix},volumedetect" if filter_prefix else "volumedetect"
    err = _run_filter(ffmpeg, path, flt, timeout=timeout)
    return parse_volumedetect(err)


def detect_silence(
    ffmpeg: str, path: Path, total_duration_s: float,
    noise_db: float = SILENCE_NOISE_DB, min_duration_s: float = SILENCE_MIN_DURATION_S, timeout: float = 120.0,
) -> SilenceResult:
    err = _run_filter(ffmpeg, path, f"silencedetect=noise={noise_db}dB:d={min_duration_s}", timeout=timeout)
    return parse_silencedetect(err, total_duration_s)


def measure_bands(ffmpeg: str, path: Path, timeout: float = 120.0) -> dict[str, float | None]:
    """三段能量：low < 250Hz，mid 250–4000Hz，high > 4000Hz。取各段 volumedetect mean_volume。"""
    low = measure_volume(ffmpeg, path, f"lowpass=f={int(BAND_LOW_EDGE_HZ)}", timeout=timeout)
    mid = measure_volume(
        ffmpeg, path, f"highpass=f={int(BAND_LOW_EDGE_HZ)},lowpass=f={int(BAND_HIGH_EDGE_HZ)}", timeout=timeout
    )
    high = measure_volume(ffmpeg, path, f"highpass=f={int(BAND_HIGH_EDGE_HZ)}", timeout=timeout)
    return {
        "low_rms_dbfs": low.mean_rms_dbfs,
        "mid_rms_dbfs": mid.mean_rms_dbfs,
        "high_rms_dbfs": high.mean_rms_dbfs,
    }
