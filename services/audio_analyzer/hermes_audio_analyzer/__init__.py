"""hermes_audio_analyzer —— D2 音频特征分析 CLI（客观指标 + 可复现报告）。

对外接口：analyze(path) -> AudioReport；compare_reports(baseline, current, thresholds) -> CompareResult；
命令行：python -m hermes_audio_analyzer {analyze|compare|batch} ...
"""

__version__ = "0.1.0"

from .analyzer import analyze  # noqa: F401
from .compare import DEFAULT_THRESHOLDS, CompareResult, compare_reports  # noqa: F401
from .probe import AudioAnalysisError  # noqa: F401
from .schema import ANALYZER_VERSION, SCHEMA_VERSION, AudioReport, InputInfo, Metrics  # noqa: F401
