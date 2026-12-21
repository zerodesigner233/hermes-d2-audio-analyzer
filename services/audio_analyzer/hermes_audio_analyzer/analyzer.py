"""analyze()：把一个音频文件变成 AudioReport（确定性，可复现）。"""
from __future__ import annotations

from pathlib import Path

from .features import (
    BAND_HIGH_EDGE_HZ,
    BAND_LOW_EDGE_HZ,
    SILENCE_MIN_DURATION_S,
    SILENCE_NOISE_DB,
    detect_silence,
    measure_bands,
    measure_loudness,
    measure_volume,
)
from .probe import AudioAnalysisError, find_tool, probe_audio, sha256_file, tool_version
from .schema import (
    CLIP_THRESHOLD_DBFS,
    AudioReport,
    BandEnergy,
    InputInfo,
    Metrics,
    SilenceSegment,
    ToolVersions,
)


def _round(v: float | None, ndigits: int = 2) -> float | None:
    return None if v is None else round(v, ndigits)


def analyze(path: str | Path, *, ffmpeg: str | None = None, ffprobe: str | None = None, timeout: float = 120.0) -> AudioReport:
    p = Path(path)
    if not p.exists() or not p.is_file():
        raise FileNotFoundError(str(p))
    ffmpeg = ffmpeg or find_tool("ffmpeg", "HERMES_FFMPEG")
    ffprobe = ffprobe or find_tool("ffprobe", "HERMES_FFPROBE")

    info = probe_audio(p, ffprobe)
    duration = info["duration_s"]
    if duration <= 0:
        raise AudioAnalysisError("无法确定时长（duration <= 0），不是有效音频文件")

    loud = measure_loudness(ffmpeg, p, timeout=timeout)
    vol = measure_volume(ffmpeg, p, timeout=timeout)
    sil = detect_silence(ffmpeg, p, duration, noise_db=SILENCE_NOISE_DB, min_duration_s=SILENCE_MIN_DURATION_S, timeout=timeout)
    bands = measure_bands(ffmpeg, p, timeout=timeout)

    segments = [SilenceSegment(**s) for s in sil.segments]
    silence_ratio = min(1.0, sum(s.duration_s for s in segments) / duration) if duration > 0 else 0.0
    sample_peak = _round(vol.max_peak_dbfs)
    clipped = sample_peak is not None and sample_peak >= CLIP_THRESHOLD_DBFS

    warnings: list[str] = []
    if loud.integrated_lufs is None:
        warnings.append("integrated loudness unavailable (silent or too short input)")
    if sample_peak is None:
        warnings.append("sample peak unavailable")
    if clipped:
        warnings.append(f"clipping detected: sample_peak={sample_peak} dBFS >= {CLIP_THRESHOLD_DBFS} dBFS")

    report = AudioReport(
        input=InputInfo(
            path=p.name,
            sha256=sha256_file(p),
            size_bytes=p.stat().st_size,
            format_name=info["format_name"],
            codec=info["codec"],
            sample_rate=info["sample_rate"],
            channels=info["channels"],
            duration_s=round(duration, 3),
            bit_rate=info["bit_rate"],
        ),
        metrics=Metrics(
            integrated_lufs=_round(loud.integrated_lufs),
            true_peak_dbfs=_round(loud.true_peak_dbfs),
            true_peak_is_approx=True,
            sample_peak_dbfs=sample_peak,
            rms_dbfs=_round(vol.mean_rms_dbfs),
            clipped=clipped,
            silence_ratio=round(silence_ratio, 4),
            silence_segments=segments,
            silence_threshold_db=SILENCE_NOISE_DB,
            silence_min_duration_s=SILENCE_MIN_DURATION_S,
            band=BandEnergy(
                low_rms_dbfs=_round(bands["low_rms_dbfs"]),
                mid_rms_dbfs=_round(bands["mid_rms_dbfs"]),
                high_rms_dbfs=_round(bands["high_rms_dbfs"]),
                band_edges_hz=(BAND_LOW_EDGE_HZ, BAND_HIGH_EDGE_HZ),
            ),
        ),
        tool_versions=ToolVersions(ffmpeg=tool_version(ffmpeg), ffprobe=tool_version(ffprobe)),
        warnings=warnings,
    )
    return report
