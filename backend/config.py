"""Configuration and runtime auto-detection for Live Sketch Studio."""

from __future__ import annotations

import glob
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
_LOCAL_MODELS_DIR = PROJECT_ROOT / "models"
_SHARED_MODELS_DIR = PROJECT_ROOT.parent / "live-sketch-studio" / "models"
MODELS_DIR = _LOCAL_MODELS_DIR if _LOCAL_MODELS_DIR.exists() else (_SHARED_MODELS_DIR if _SHARED_MODELS_DIR.exists() else _LOCAL_MODELS_DIR)
FRONTEND_DIR = PROJECT_ROOT / "frontend"

DEFAULT_NEMOTRON_DIR = MODELS_DIR / "nemotron-3.5-asr-streaming-0.6b-560ms-int8"
NEMOTRON_HF_REPO = "csukuangfj2/sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-560ms-int8-2026-06-11"

NEMOTRON_PROFILES: Dict[int, Path] = {
    160: MODELS_DIR / "nemotron-3.5-asr-streaming-0.6b-160ms-int8",
    560: MODELS_DIR / "nemotron-3.5-asr-streaming-0.6b-560ms-int8",
}


def _detect_codex_from_windows_appx() -> Optional[str]:
    """Locate codex.exe inside WindowsApps via Appx registry (avoids WindowsApps ACL glob failure)."""
    if os.name != "nt":
        return None
    try:
        import winreg

        found: list[str] = []
        reg_paths = [
            (
                winreg.HKEY_CURRENT_USER,
                r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages",
            ),
            (
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\Appx\AppxAllUserStore\Applications",
            ),
        ]
        for root, sub in reg_paths:
            try:
                with winreg.OpenKey(root, sub) as key:
                    idx = 0
                    while True:
                        try:
                            name = winreg.EnumKey(key, idx)
                            idx += 1
                        except OSError:
                            break
                        if not name.startswith("OpenAI.Codex_"):
                            continue
                        try:
                            with winreg.OpenKey(key, name) as pkg_key:
                                pkg_root, _ = winreg.QueryValueEx(pkg_key, "PackageRootFolder")
                                cand = os.path.join(pkg_root, "app", "resources", "codex.exe")
                                if os.path.exists(cand):
                                    found.append(cand)
                        except OSError:
                            continue
            except OSError:
                continue
        if found:
            found.sort(reverse=True)
            return found[0]
    except Exception:
        pass
    return None


def detect_agy_binary() -> Optional[str]:
    """Find Antigravity CLI (agy) binary."""
    env_bin = os.environ.get("AGY_BIN")
    if env_bin and Path(env_bin).exists():
        return env_bin

    found = shutil.which("agy")
    if found:
        return found

    candidates = [
        os.path.expandvars(r"%LOCALAPPDATA%\agy\bin\agy.exe"),
        os.path.expanduser("~/.local/bin/agy"),
    ]
    for cand in candidates:
        if cand and os.path.exists(cand):
            return cand
    return None


def detect_gemini_binary() -> Optional[str]:
    """Find @google/gemini-cli binary."""
    env_bin = os.environ.get("GEMINI_BIN")
    if env_bin and Path(env_bin).exists():
        return env_bin

    # Prefer .cmd on Windows so asyncio.create_subprocess_exec can launch directly
    if os.name == "nt":
        npm_cmd = os.path.expandvars(r"%APPDATA%\npm\gemini.cmd")
        if os.path.exists(npm_cmd):
            return npm_cmd
    return shutil.which("gemini")


def detect_codex_binary() -> Optional[str]:
    """Find codex CLI binary from env, PATH, or WindowsApps installation."""
    env_bin = os.environ.get("CODEX_BIN")
    if env_bin and Path(env_bin).exists():
        return env_bin

    found = shutil.which("codex")
    if found:
        return found

    appx_bin = _detect_codex_from_windows_appx()
    if appx_bin:
        return appx_bin

    patterns = [
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\*\codex.exe"),
        os.path.expandvars(r"%APPDATA%\npm\codex.cmd"),
    ]
    matches: list[str] = []
    for pat in patterns:
        matches.extend(glob.glob(pat))
    if matches:
        matches.sort(reverse=True)
        return matches[0]
    return None


def detect_cli_binaries() -> Dict[str, Optional[str]]:
    """Detect available LLM CLI executables."""
    return {
        "agy": detect_agy_binary(),
        "gemini": detect_gemini_binary(),
        "codex": detect_codex_binary(),
        "claude": os.environ.get("CLAUDE_BIN") or shutil.which("claude"),
    }


@dataclass
class AppConfig:
    host: str = "127.0.0.1"
    port: int = 8766
    nemotron_dir: Path = DEFAULT_NEMOTRON_DIR
    stt_chunk_ms: int = 560
    stt_language: str = "ko"
    stt_num_threads: int = 4
    stt_provider: str = "cpu"
    cli_provider: str = "agy"  # agy | gemini | codex-app | codex-exec | claude | custom
    cli_model: str = "gemini-4-neon-low"
    cli_effort: str = "low"
    cli_service_tier: str = "fast"
    cli_custom_cmd: str = ""
    canvas_width: int = 1400
    drawing_style: str = "sketch"  # sketch | clean | lecture
    binaries: Dict[str, Optional[str]] = field(default_factory=detect_cli_binaries)

    def nemotron_ready(self) -> bool:
        req = ["encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt"]
        return all((self.nemotron_dir / f).exists() for f in req)
