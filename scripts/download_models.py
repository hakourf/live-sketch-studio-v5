"""Download NVIDIA Nemotron 3.5 Streaming ASR ONNX (INT8) models for sherpa-onnx."""

from __future__ import annotations

import argparse
from pathlib import Path
from huggingface_hub import snapshot_download

REPOS = {
    560: (
        "csukuangfj2/sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-560ms-int8-2026-06-11",
        "nemotron-3.5-asr-streaming-0.6b-560ms-int8",
    ),
    160: (
        "csukuangfj2/sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-160ms-int8-2026-06-11",
        "nemotron-3.5-asr-streaming-0.6b-160ms-int8",
    ),
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Download Nemotron 3.5 ONNX streaming ASR models")
    parser.add_argument("--chunk", type=int, choices=[160, 560], default=560, help="Chunk latency model (default: 560ms)")
    parser.add_argument("--all", action="store_true", help="Download both 560ms and 160ms models")
    args = parser.parse_args()

    models_dir = Path(__file__).resolve().parent.parent / "models"
    targets = [560, 160] if args.all else [args.chunk]

    for ms in targets:
        repo_id, folder = REPOS[ms]
        dst = models_dir / folder
        print(f"Downloading {repo_id} -> {dst} ...")
        snapshot_download(
            repo_id=repo_id,
            local_dir=str(dst),
            allow_patterns=["*.onnx", "tokens.txt", "README.md", "test_wavs/ko.wav"],
        )
        print(f"Done: {dst}")


if __name__ == "__main__":
    main()
