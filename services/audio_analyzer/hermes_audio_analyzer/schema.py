"""Pydantic 报告模型（DES-05 契约 v1.0）。所有字段与 docs/adr/0009-audio-metrics.md 对齐。"""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

from pydantic import BaseModel, Field

SCHEMA_VERSION = "1.0"
ANALYZER_VERSION = "hermes-audio-analyzer 0.1.0"

#: sample peak >= 该值（dBFS）视为削波（-0.1 dB 留一点量化容差）
CLIP_THRESHOLD_DBFS = -0.1


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class ToolVersions(BaseModel):
    ffmpeg: str = ""
    ffprobe: str = ""
    analyzer: str = ANALYZER_VERSION


class InputInfo(BaseModel):
    """输入文件信息。path 只记文件名（不记绝对路径，保证可复现 hash 与机器无关）。"""

    path: str
    sha256: str
    size_bytes: int
    format_name: str = ""
    codec: str = ""
    sample_rate: int = 0
    channels: int = 0
    duration_s: float = 0.0
    bit_rate: int | None = None


class SilenceSegment(BaseModel):
    start_s: float
    end_s: float
    duration_s: float


class BandEnergy(BaseModel):
    """三段能量（dBFS RMS 近似）：low < 250Hz；mid 250–4000Hz；high > 4000Hz。

    由二阶滤波器 + volumedetect 的 mean_volume 得到，不是砖墙分频，仅作相对比较。
    """

    low_rms_dbfs: float | None = None
    mid_rms_dbfs: float | None = None
    high_rms_dbfs: float | None = None
    band_edges_hz: tuple[float, float] = (250.0, 4000.0)


class Metrics(BaseModel):
    integrated_lufs: float | None = None        # loudnorm input_i（EBU R128 integrated）
    true_peak_dbfs: float | None = None         # loudnorm input_tp（over-sampled 峰值）
    true_peak_is_approx: bool = True               # 由 ffmpeg loudnorm 估算，非认证级仪表
    sample_peak_dbfs: float | None = None       # volumedetect max_volume
    rms_dbfs: float | None = None               # volumedetect mean_volume
    clipped: bool = False                          # sample_peak >= -0.1 dBFS
    silence_ratio: float = 0.0                     # 静音段总时长 / 总时长（0–1）
    silence_segments: list[SilenceSegment] = Field(default_factory=list)
    silence_threshold_db: float = -50.0            # silencedetect 判定阈值
    silence_min_duration_s: float = 0.5            # silencedetect 最短静音长度
    band: BandEnergy = Field(default_factory=BandEnergy)


class AudioReport(BaseModel):
    schema_version: str = SCHEMA_VERSION
    analyzed_at: str = Field(default_factory=now_iso)
    input: InputInfo
    metrics: Metrics
    tool_versions: ToolVersions = Field(default_factory=ToolVersions)
    warnings: list[str] = Field(default_factory=list)

    def stable_dict(self) -> dict:
        """去掉易变字段（analyzed_at）后的字典，用于跨次运行比较/hash。"""
        d = self.model_dump(mode="json")
        d.pop("analyzed_at", None)
        return d

    def stable_hash(self) -> str:
        payload = json.dumps(self.stable_dict(), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def numeric_metrics(self) -> dict[str, float | None]:
        """扁平化的可比较数值指标（compare 用）。"""
        m = self.metrics
        return {
            "integrated_lufs": m.integrated_lufs,
            "true_peak_dbfs": m.true_peak_dbfs,
            "sample_peak_dbfs": m.sample_peak_dbfs,
            "rms_dbfs": m.rms_dbfs,
            "silence_ratio": m.silence_ratio,
            "band.low_rms_dbfs": m.band.low_rms_dbfs,
            "band.mid_rms_dbfs": m.band.mid_rms_dbfs,
            "band.high_rms_dbfs": m.band.high_rms_dbfs,
            "duration_s": self.input.duration_s,
        }
