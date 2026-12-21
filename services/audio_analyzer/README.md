# services/audio_analyzer —— D2 音频特征分析 CLI（已完成，AU-04 / DES-05 / TST-04）

职责：WAV/MP3 等音频 → ffprobe 元信息 + sha256 → 响度/峰值/静音/三频段 → Pydantic JSON + Markdown 报告
→ 基线阈值对比（标 BREACH）→ 目录批处理（失败隔离）。只出客观指标，**不给自动调音建议**。

## 跑法（不需要安装，直接在服务目录用 -m）

```bash
cd D:/xiangmu/hermes/services/audio_analyzer
D:/python/python.exe -m hermes_audio_analyzer --version
D:/python/python.exe -m hermes_audio_analyzer analyze D:/some/song.wav --out out
D:/python/python.exe -m hermes_audio_analyzer compare --baseline out/a.report.json --current out/b.report.json
D:/python/python.exe -m hermes_audio_analyzer batch D:/some/dir --out out
```

退出码：`0` 成功；`2` 参数/文件错误；`3` 分析失败；`4` compare 有超阈值项（BREACH）；`5` batch 部分失败。

## 代码结构

```
hermes_audio_analyzer/
  schema.py    Pydantic 报告模型（唯一真源，contracts/report.schema.json 由它生成）
  probe.py     find_tool（ffmpeg/ffprobe 定位）、ffprobe 解析、sha256、版本
  features.py  loudnorm / volumedetect / silencedetect 的调用与纯函数解析
  analyzer.py  analyze(path) -> AudioReport
  compare.py   compare_reports(baseline, current, thresholds) -> CompareResult（BREACH / NO_VALUE / changed）
  report.py    JSON / Markdown 渲染（报告 + 对比 + 批处理汇总）
  cli.py       argparse 子命令 analyze / compare / batch 与退出码
contracts/report.schema.json   DES-05 契约
regression/run_regression.py   10 样本回归 + --stress N 批处理压测（TST-04）
tests/test_audio_analyzer.py   37 条 unittest（解析/分析/确定性/对比/CLI）
```

## 指标口径（详见 docs/adr/0009-audio-metrics.md）

| 字段 | 来源 |
|---|---|
| `integrated_lufs` | `ffmpeg -af loudnorm=print_format=json` → `input_i`（静音/过短为 null） |
| `true_peak_dbfs` | loudnorm `input_tp`（近似值，`true_peak_is_approx=true`） |
| `sample_peak_dbfs` / `rms_dbfs` | `volumedetect` 的 `max_volume` / `mean_volume` |
| `clipped` | `sample_peak_dbfs >= -0.1 dBFS` |
| `silence_ratio` / `silence_segments` | `silencedetect=noise=-50dB:d=0.5` |
| `band.low/mid/high_rms_dbfs` | 低通/带通/高通（250Hz、4000Hz 边界）后 `volumedetect`，仅作相对比较 |

可复现：`stable_hash` 排除 `analyzed_at`；同输入两次运行必须一致；`input.path` 只记文件名。

## 截图

- `docs/evidence/e2e/console-analyze.png`：控制台分析页截图
- `docs/evidence/e2e/console-compare-breach.png`：对比 BREACH 页截图
- 对应 case study：`docs/case-studies/d2.md`

## 已知限制

- Windows ffmpeg 定位：已把 `ffmpeg.exe` / `ffprobe.exe` 复制到 `D:/Hermes/tools/ffmpeg/bin/`（D 盘），`find_tool()` 默认先看这个目录；可用 `HERMES_FFMPEG_DIR` 覆盖。
- `true_peak_dbfs` 是 loudnorm 的 `input_tp` 近似值（`true_peak_is_approx=true`），不是真峰值。
- `band.low/mid/high_rms_dbfs` 仅作相对比较，不可作绝对 dBFS。
- 静音/短音频 `integrated_lufs=None`（loudnorm 给 -inf，按 DES-05 契约记 null）。

## 截图

- `docs/evidence/e2e/console-analyze.png`：控制台分析页截图
- `docs/evidence/e2e/console-compare-breach.png`：对比 BREACH 页截图
- 对应 case study：`docs/case-studies/d2.md`

## 已知限制

- Windows ffmpeg 定位：已把 `ffmpeg.exe` / `ffprobe.exe` 复制到 `D:/Hermes/tools/ffmpeg/bin/`（D 盘），`find_tool()` 默认先看这个目录；可用 `HERMES_FFMPEG_DIR` 覆盖。
- `true_peak_dbfs` 是 loudnorm 的 `input_tp` 近似值（`true_peak_is_approx=true`），不是真峰值。
- `band.low/mid/high_rms_dbfs` 仅作相对比较，不可作绝对 dBFS。
- 静音/短音频 `integrated_lufs=None`（loudnorm 给 -inf，按 DES-05 契约记 null）。

## ffmpeg 定位注意（Windows）

Windows 上 Hermes 自带的 ffmpeg 位于 `Program Files\WindowsApps\...`，原生 Python subprocess 调它会
`WinError 5 拒绝访问`。已把 `ffmpeg.exe` / `ffprobe.exe` 复制到 `D:/Hermes/tools/ffmpeg/bin/`（D 盘），
`find_tool()` 默认先看这个目录；可用 `HERMES_FFMPEG` / `HERMES_FFPROBE` / `HERMES_FFMPEG_DIR` 覆盖。

## 回归与验收

```bash
D:/python/python.exe regression/run_regression.py --out regression/out            # 10 样本
D:/python/python.exe regression/run_regression.py --out regression/out --stress 100   # + 100 文件批处理压测
D:/python/python.exe -m unittest discover -s tests -p "test_*.py" -t .
```
