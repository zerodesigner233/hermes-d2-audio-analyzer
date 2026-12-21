"""python -m hermes_audio_analyzer.web --samples <dir> --port 8765"""
from __future__ import annotations

import argparse

import uvicorn

from .app import create_app


def main() -> int:
    ap = argparse.ArgumentParser(description="audio_analyzer 内置 Web 控制台")
    ap.add_argument("--samples", required=True, help="可分析的音频样本目录")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    uvicorn.run(create_app(args.samples), host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
