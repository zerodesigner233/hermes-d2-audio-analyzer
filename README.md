# audio-feature-analyzer

[![ci](https://github.com/zerodesigner233/audio-feature-analyzer/actions/workflows/ci.yml/badge.svg)](https://github.com/zerodesigner233/audio-feature-analyzer/actions/workflows/ci.yml)

**D2 · 音频特征分析 CLI + Web 控制台（hermes_audio_analyzer）**

ffmpeg/ffprobe 驱动的客观指标 CLI：响度（LUFS）、峰值、削波、静音段、三频段能量；基线阈值对比（BREACH/OK/NO_VALUE）、批处理失败隔离、Pydantic 报告 schema、内置 Web 控制台与自检。

---

- 来源：由 `hermes` 单仓库按项目拆分导出（commit `924da74`，2026-12-21）；共享内核 `platform/hermes_platform`、`requirements/`（SDLC W8 需求）、`design/`（SDLC W9 设计）、`docs/adr/` 已随仓库打包。
- 许可：MIT（根 `LICENSE`）。

## 快速开始

```bash
# 本仓库单测（scripts/run_tests.py，缺省目录自动跳过；Windows 用 D:/python/python.exe，Linux/mac 用 python3）
python scripts/run_tests.py

# CLI 版本 / analyze / compare / batch
cd services/audio_analyzer && python -m hermes_audio_analyzer --version

# 10 样本回归
cd services/audio_analyzer && python regression/run_regression.py --out regression/out

# 浏览器控制台 http://127.0.0.1:8765/
cd services/audio_analyzer && python -m hermes_audio_analyzer.web --samples regression/out/samples --port 8765

# Playwright E2E（6 条；缺浏览器时回退系统 Edge）
cd services/audio_analyzer && python -m unittest discover -s e2e -t . -p "test_*.py"
```

## 本仓库要点

契约 `services/audio_analyzer/contracts/report.schema.json`；指标口径 `docs/adr/0009-audio-metrics.md`。

## 目录

| 路径 | 说明 |
|---|---|
| `platform/hermes_platform/` | 共享内核（config / errors / rbac / audit / logging / metrics / retry / idempotency） |
| `services/` 或 `audio/` `contrib/` | 本项目代码（见上） |
| `requirements/` | SDLC W8 需求分析：价值评估/优先级/画像/合规矩阵/风险登记册/MVP 边界/需求规格 |
| `design/` | SDLC W9 系统设计：基础设施/各项目子系统/OpenAPI/ER+迁移/可观测性 |
| `docs/adr/` | 架构决策 0001–0009 |
| `docs/00-整合总览.md` `docs/01-功能综合对照表.md` `docs/06-全生命周期覆盖与缺口.md` | 架构、原项目落点映射、生命周期核对 |
| `docs/qa/` `docs/case-studies/` | 质量报告、案例 |

## 与其他项目仓库的关系

hermes 为单仓库（1 共享内核 + 6 服务 + 1 Rust workspace）。为单独展示/部署拆成 8 个仓库：`recruitment-data-copilot`、`recruitment-announcement-qa`、`recruitment-data-platform`、`audio-plugin-knowledge-base`、`digital-goods-storefront`、`recruitment-insights-dashboard`、`deepgliss-audio-toolkit`、`audio-feature-analyzer`。A1/A2 共用 `services/copilot`，C1/C2 共用 `services/portal`，因此对应仓库含同一服务的完整副本；`platform/hermes_platform` 在各仓库是同一份副本，改动以主仓库为准再重新导出（`scripts/split_repos.py`）。
