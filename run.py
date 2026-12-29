"""CLI entry point to start Live Sketch Studio."""

from __future__ import annotations

import argparse
import threading
import time
import webbrowser

import uvicorn

from backend.config import AppConfig
from backend.server import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="Live Sketch Studio — Nemotron STT + CLI Whiteboard")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--model", default="gemini-4-neon-low", help="Default CLI model id")
    parser.add_argument("--provider", default="agy", help="agy | gemini | codex-app | codex-exec | claude | custom")
    parser.add_argument("--lang", default="ko", help="Nemotron STT language (ko | auto | en | ja)")
    parser.add_argument("--open", action="store_true", help="Open browser automatically")
    args = parser.parse_args()

    cfg = AppConfig(
        host=args.host,
        port=args.port,
        cli_model=args.model,
        cli_provider=args.provider,
        stt_language=args.lang,
    )
    app = create_app(cfg)

    if args.open:
        url = f"http://{args.host}:{args.port}"
        threading.Thread(target=lambda: (time.sleep(1.4), webbrowser.open(url)), daemon=True).start()

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
