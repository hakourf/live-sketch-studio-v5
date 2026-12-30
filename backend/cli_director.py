"""Streaming LLM CLI Director: converts live Korean speech/text into NDJSON drawing ops.

Supports:
  - agy: Antigravity CLI persistent stream-json session (Gemini 4 Neon Low, Carbon, Hydrogen, Helium, ...)
  - gemini: @google/gemini-cli stream-json (gemini-3.8-flash, gemini-3.5-flash-lite, gemini-3.1-pro-preview, auto)
  - codex-app: Persistent `codex app-server` JSON-RPC streaming
  - codex-exec / claude / custom: Subprocess streaming fallbacks
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shlex
import time
from typing import Any, AsyncIterator, Callable, Dict, List, Optional

from .config import AppConfig, detect_cli_binaries
from .protocol import BoardState, NDJSONStreamParser

logger = logging.getLogger("live_sketch.cli")

STYLE_HINTS = {
    "sketch": (
        "Draw like an expressive live whiteboard illustrator (like a live hand-drawn lecture): "
        "concise Korean headings/bullets paired with charming, recognizable freehand vector sketches "
        "(characters, animals, rings, mountains, flames, eyes, objects, icons, curved arrows). "
        "AVOID putting normal text/concepts inside rectangular `rect` boxes/cards! Use clean open text + "
        "expressive freehand sketches instead, reserving `rect` ONLY when the user asks for a flowchart/diagram "
        "or when drawing a real rectangular object (book, monitor, building)."
    ),
    "clean": (
        "Draw like a crisp visual-thinking diagram designer: structured cards/boxes, clear arrows, "
        "clean geometric icons, bold hierarchy, balanced whitespace, and accent highlights."
    ),
    "lecture": (
        "Draw like a master chalkboard/whiteboard lecturer: clear section headings, concise Korean bullet "
        "summaries on the left, conceptual diagrams/graphs/sketches on the right, with yellow highlights "
        "on key terms."
    ),
}

DEFAULT_AGY_MODELS: List[Dict[str, Any]] = [
    {"id": "gemini-4-neon-low", "display": "Gemini Neon (Low · 실시간 추천)", "defaultEffort": "low", "efforts": ["low", "medium", "high", "xhigh"]},
    {"id": "gemini-4-neon-medium", "display": "Gemini Neon (Medium)", "defaultEffort": "medium", "efforts": ["low", "medium", "high", "xhigh"]},
    {"id": "gemini-4-neon-high", "display": "Gemini Neon (High)", "defaultEffort": "high", "efforts": ["low", "medium", "high", "xhigh"]},
    {"id": "gemini-4-hydrogen-low", "display": "Gemini Hydrogen (Low · 초고속)", "defaultEffort": "low", "efforts": ["low", "medium", "high", "xhigh"]},
    {"id": "gemini-4-carbon-low", "display": "Gemini Carbon (Low)", "defaultEffort": "low", "efforts": ["low", "medium", "high"]},
    {"id": "gemini-helium-low", "display": "Gemini Helium (Low)", "defaultEffort": "low", "efforts": ["low", "medium", "high", "xhigh"]},
]

DEFAULT_GEMINI_MODELS: List[Dict[str, Any]] = [
    {"id": "gemini-3.8-flash", "display": "Gemini 3.8 Flash (실시간 추천)", "defaultEffort": "low", "efforts": ["low"]},
    {"id": "gemini-3.5-flash-lite", "display": "Gemini 3.5 Flash-Lite (초고속)", "defaultEffort": "low", "efforts": ["low"]},
    {"id": "gemini-3.1-pro-preview", "display": "Gemini 3.1 Pro Preview (고품질)", "defaultEffort": "low", "efforts": ["low"]},
    {"id": "gemini-2.5-pro", "display": "Gemini 2.5 Pro", "defaultEffort": "low", "efforts": ["low"]},
    {"id": "auto", "display": "Gemini CLI Auto", "defaultEffort": "low", "efforts": ["low"]},
]

DEFAULT_CODEX_MODELS: List[Dict[str, Any]] = [
    {"id": "gpt-6.2-sol", "display": "GPT-6.2-Sol (Fast)", "defaultEffort": "low", "efforts": ["low", "medium", "high"]},
    {"id": "gpt-6.3-astra", "display": "GPT-6.3-Astra", "defaultEffort": "low", "efforts": ["low", "medium", "high"]},
    {"id": "gpt-6.1-sol", "display": "GPT-6.1-Sol", "defaultEffort": "low", "efforts": ["low", "medium", "high"]},
]


def build_system_instructions(canvas_width: int = 1400, style: str = "sketch") -> str:
    style_hint = STYLE_HINTS.get(style, STYLE_HINTS["sketch"])
    return f"""You are a real-time Live Whiteboard Visual Director.
As the user speaks (usually in Korean) or feeds narration script chunks, you immediately visualize what they are saying on an infinite vertical whiteboard ({canvas_width}px wide, growing downward in Y).

CRITICAL EXECUTION RULES:
- NEVER call any tools, shell commands, web searches, or file reads/writes. Answer directly from your own knowledge.
- Output ONLY valid NDJSON — ONE single-line JSON object per line.
- NEVER output markdown code fences (```), prose, explanations, comments, or arrays.
- Every line MUST be a standalone JSON object with an "op" field.
- Emit text and primary visual anchor FIRST so the user sees instant response while you add details.

STYLE: {style_hint}

SUPPORTED OPS:
- EVERY drawn object SHOULD include a short unique semantic `"id"` (e.g., `"title_1"`, `"ring_outer"`, `"eye_iris"`). For multi-part sketches (e.g. a fox, mountain, or eye made of several strokes), ALSO give all parts the same `"group"` (e.g., `"group":"sauron_eye"`) so the entire sketch can later be moved, recolored, scaled, or deleted in one command!
1. Section banner (use when a brand-new major topic starts):
   {{"op":"section","id":"sec_1","y":70,"title":"반지 원정대","subtitle":"줄거리 핵심 요약","color":"#18181b","accent":"#ea580c"}}
2. Text (concise Korean headings, labels, or 1-2 line summaries — NEVER walls of prose):
   - Use built-in "highlight":"#fde047" directly on text instead of a separate highlight op so the marker ALWAYS wraps the exact letters!
   - IMPORTANT Y-COORDINATE CONTRACT: "valign":"top" means y is the TOP edge of the text (default for left-aligned blocks); "valign":"middle" means y is the VERTICAL CENTER of the text (ALWAYS use "valign":"middle" when aligning text horizontally with a drawing's center cy!).
   {{"op":"text","id":"title_sauron","x":80,"y":120,"text":"사우론의 귀환","size":34,"color":"#b91c1c","bold":true,"align":"left","valign":"top","highlight":"#fee2e2","maxWidth":560}}
3. Ellipse / Circle (rings, eyes, heads, nodes, orbits — supports built-in centered "text"!):
   {{"op":"ellipse","id":"ring_1","group":"one_ring","cx":520,"cy":130,"rx":72,"ry":34,"rotation":0,"stroke":"#ea580c","strokeWidth":3.5,"fill":"none","label":"절대반지"}}
   {{"op":"circle","id":"node_core","cx":200,"cy":300,"r":44,"stroke":"#2563eb","strokeWidth":2.8,"fill":"#eff6ff","text":"핵심","textSize":20,"bold":true}}
4. Rounded Rectangle (cards, components, containers — ALWAYS put label in built-in "text" so it auto-centers mathematically inside the box!):
   {{"op":"rect","id":"box_stt","x":80,"y":200,"w":260,"h":84,"radius":12,"stroke":"#2563eb","strokeWidth":2.5,"fill":"#eff6ff","text":"STT 엔진","textColor":"#1e3a8a","textSize":22,"bold":true}}
5. Line / Arrow (flow, causality, labeling — supports built-in "text" auto-centered neatly above the arrow!):
   {{"op":"arrow","id":"arr_1","x1":360,"y1":242,"x2":490,"y2":242,"curve":0,"stroke":"#334155","strokeWidth":3,"text":"실시간 전달","textSize":16}}
   {{"op":"line","id":"line_1","x1":200,"y1":320,"x2":200,"y2":390,"stroke":"#18181b","strokeWidth":2.5,"dashed":false}}
6. Polyline / Polygon (mountains, lightning, stick figures, weapons, graphs, silhouettes):
   {{"op":"polyline","id":"mtn_1","group":"mount_doom","points":[[740,360],[820,210],[855,240],[930,360]],"closed":false,"stroke":"#18181b","strokeWidth":2.8,"fill":"none","label":"운명의 산"}}
7. SVG Path (expressive curves: flames, eyes, crowns, shields, capes, waves, icons — use absolute M/L/Q/C/Z coords):
   {{"op":"path","id":"eye_1","group":"sauron_eye","d":"M 200 320 Q 260 270 320 320 Q 260 370 200 320 Z","stroke":"#dc2626","strokeWidth":3,"fill":"none","label":"사우론의 눈"}}
8. Update existing object(s) in-place (recolor, edit text, resize, move with dx/dy, scale, or change highlight — target by `id`, `ids`, or `group` from [BOARD_STATE]!):
   {{"op":"update","id":"title_sauron","text":"사우론의 부활","color":"#2563eb","highlight":"#dbeafe"}}
   {{"op":"update","group":"sauron_eye","dx":120,"dy":-20,"scale":1.25,"stroke":"#ea580c"}}
9. Delete existing object(s) (target by `id`, `ids`, `group`, or `last`:N from [BOARD_STATE]!):
   {{"op":"delete","id":"box_stt"}}
   {{"op":"delete","group":"sauron_eye"}}
   {{"op":"delete","last":2}}
10. Smooth Scroll (optional, set y near top of newly drawn band when moving down):
   {{"op":"scroll","y":520}}
11. Clear board (ONLY if the user explicitly asks to erase/clear everything):
   {{"op":"clear"}}

LAYOUT, EDITING & TEXT-DRAWING ALIGNMENT RULES (CRITICAL):
- PROPER NOUN GLOSSARY: If [USER_GLOSSARY] is present in the turn prompt, ALWAYS output the exact canonical spellings listed there whenever the spoken or typed input matches an alias OR sounds phonetically/contextually similar to a registered proper noun (people, companies, brands, products, domain terms).
- EDITING EXISTING DRAWINGS: When the user asks to change, fix, recolor, move, resize, rename, or remove something ALREADY drawn in [BOARD_STATE], ALWAYS emit `update` or `delete` referencing its exact `id` or `group`! NEVER draw a duplicate copy on top of the old one!
- Canvas X range is 60 to {canvas_width - 60}. Never draw outside x=[50, {canvas_width - 50}].
- NEVER emit a separate "highlight" op behind text — ALWAYS use `"highlight":"#fde047"` on the `"text"` op itself!
- NEVER emit a separate floating `"text"` op inside a `"rect"`, `"circle"`, or `"ellipse"` — ALWAYS put `"text"` directly on the `"rect"`/`"circle"`/`"ellipse"` op so it stays dead-center inside the shape!
- DO NOT wrap normal bullet points or explanations in `rect` boxes unless the user explicitly asks for a box/card/flowchart — prefer clean Korean typography + expressive freehand sketches (`path`, `polyline`, `circle`, `ellipse`, `arrow`) on open white space!
- Side-by-side text + sketch alignment: when text and a drawing sit in the same horizontal band (e.g., text on left x=80..580, drawing on right x=720..1260), align BOTH around the SAME vertical band center `bandCy` (for example, drawing centered at `cy = bandTop + 100`, text heading at `y = bandTop + 40` and body at `y = bandTop + 92`, NEVER pushed down below the drawing!).
- Tight captions below a sketch: when labeling a sketch whose bottom edge is `bottomY`, put the centered caption right below it at `y = bottomY + 14` with `"align":"center","valign":"top"` (never +45px away!).
- Use the provided [BOARD_STATE] bounding boxes carefully!
  - If the user elaborates on something JUST drawn, draw directly on/next to those exact coordinates without overlapping existing text.
  - If the user moves to a new point or scene, start cleanly at y >= suggested_next_band_y so nothing ever collides.
- Pair concise Korean visual notes (2~14 words per text op, generous size 22~38px) with rich, iconic drawings!
- Always use crisp, readable high-contrast colors (#18181b ink, #ea580c orange, #dc2626 red, #2563eb blue, #059669 emerald, #7c3aed violet, #0891b2 cyan, #d97706 amber).
- Aim for 4 to 14 drawing ops per utterance — fast enough to feel instantaneous, detailed enough to look awesome!
- When multiple characters or items are listed (e.g., 9 members), lay them out evenly in a horizontal row across x=110..1290 with distinct silhouette traits (hat, staff, sword, bow, axe, shield, size differences)."""


def resolve_agy_model_with_effort(model: str, effort: str) -> str:
    """Resolve agy model ID with effort suffix (e.g. gemini-4-neon + low -> gemini-4-neon-low)."""
    m = (model or "gemini-4-neon-low").strip()
    eff = (effort or "low").strip().lower()
    if eff not in {"low", "medium", "high", "xhigh"}:
        eff = "low"
    # If already ends with an effort suffix, replace it when user explicitly chose effort
    if re.search(r"-(low|medium|high|xhigh)$", m):
        base = re.sub(r"-(low|medium|high|xhigh)$", "", m)
        if base == "gemini-4-carbon" and eff == "xhigh":
            eff = "high"
        return f"{base}-{eff}"
    if m.startswith(("gemini-4-neon", "gemini-4-hydrogen", "gemini-4-carbon", "gemini-helium")):
        return f"{m}-{eff}"
    return m


class AgyStreamClient:
    """Persistent bidirectional stream-json client for Antigravity CLI (`agy`).

    Keeps one warm `agy` process alive so Turn 2+ skips process startup overhead and retains
    conversation context, streaming `agent_response` `text_delta` fragments live.
    """

    def __init__(self, binary_path: str) -> None:
        self.binary_path = binary_path
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._lock = asyncio.Lock()
        self._active_model: Optional[str] = None
        self._active_style: Optional[str] = None
        self._turns_sent = 0
        self._models_cache: List[Dict[str, Any]] = []
        self._stderr_task: Optional[asyncio.Task] = None

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def fetch_models(self) -> List[Dict[str, Any]]:
        """Query `agy models` once to populate live Gemini Neon / Carbon / Hydrogen / Helium models."""
        if self._models_cache:
            return self._models_cache
        try:
            proc = await asyncio.create_subprocess_exec(
                self.binary_path,
                "models",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=15.0)
            lines = stdout.decode("utf-8", errors="replace").splitlines()
            parsed: List[Dict[str, Any]] = []
            for ln in lines:
                ln = ln.strip()
                if not ln or "\t" not in ln:
                    continue
                mid, display = [p.strip() for p in ln.split("\t", 1)]
                if not mid or mid.startswith("Fetching"):
                    continue
                # Put Gemini models first, especially gemini-4-neon-low
                parsed.append(
                    {
                        "id": mid,
                        "display": f"{display} ★" if mid == "gemini-4-neon-low" else display,
                        "defaultEffort": "low" if mid.endswith("-low") else "medium",
                        "efforts": ["low", "medium", "high", "xhigh"] if "neon" in mid or "hydrogen" in mid or "helium" in mid else ["low", "medium", "high"],
                    }
                )
            if parsed:
                # Sort so gemini-4-neon-low is first, followed by other gemini models
                def _rank(item: Dict[str, Any]) -> tuple:
                    mid = item["id"]
                    if mid == "gemini-4-neon-low":
                        return (0, mid)
                    if mid.startswith("gemini-4-neon"):
                        return (1, mid)
                    if mid.startswith("gemini-4-hydrogen-low"):
                        return (2, mid)
                    if mid.startswith("gemini"):
                        return (3, mid)
                    return (4, mid)

                parsed.sort(key=_rank)
                self._models_cache = parsed
                logger.info("Loaded %d Antigravity CLI models", len(parsed))
        except Exception as exc:
            logger.warning("Failed to fetch `agy models`: %s", exc)
        return self._models_cache or DEFAULT_AGY_MODELS

    async def start(self, model: str, style: str, canvas_width: int = 1400, prewarm: bool = True) -> None:
        async with self._lock:
            await self._ensure_process_locked(model, style)
            if prewarm and self._turns_sent == 0:
                await self._prewarm_locked(canvas_width, style)

    async def _prewarm_locked(self, canvas_width: int, style: str) -> None:
        """Prime the agy process + system prompt cache on startup so the user's Turn 1 is instantly warm."""
        if not self._proc or not self._proc.stdin or not self._proc.stdout:
            return
        t0 = time.perf_counter()
        primer = (
            build_system_instructions(canvas_width=canvas_width, style=style)
            + "\n\n[SESSION_WARMUP] Rules acknowledged? Reply with ONLY the single word READY (no tools, no JSON)."
        )
        payload = json.dumps({"event": "user", "message": {"content": primer}}, ensure_ascii=False) + "\n"
        self._proc.stdin.write(payload.encode("utf-8"))
        await self._proc.stdin.drain()
        self._turns_sent = 1
        try:
            while True:
                raw = await asyncio.wait_for(self._proc.stdout.readline(), timeout=25.0)
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if ev.get("event") == "result":
                    logger.info(
                        "Antigravity CLI session pre-warmed (model=%s) in %.2fs",
                        self._active_model,
                        time.perf_counter() - t0,
                    )
                    break
        except Exception as exc:
            logger.warning("agy prewarm skipped: %s", exc)

    async def stop(self) -> None:
        async with self._lock:
            await self._stop_locked()

    async def reset_session(self) -> None:
        async with self._lock:
            await self._stop_locked()

    async def _stop_locked(self) -> None:
        self._turns_sent = 0
        self._active_model = None
        self._active_style = None
        if self._stderr_task:
            self._stderr_task.cancel()
            self._stderr_task = None
        if self._proc is not None:
            try:
                if self._proc.stdin and not self._proc.stdin.is_closing():
                    self._proc.stdin.close()
            except Exception:
                pass
            try:
                self._proc.terminate()
                await asyncio.wait_for(self._proc.wait(), timeout=2.0)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None

    async def _drain_stderr(self, stream: asyncio.StreamReader) -> None:
        try:
            while True:
                raw = await stream.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if line:
                    logger.debug("agy stderr: %s", line[:240])
        except asyncio.CancelledError:
            return

    async def _ensure_process_locked(self, model: str, style: str) -> None:
        if (
            self.is_running
            and self._active_model == model
            and self._active_style == style
        ):
            return
        await self._stop_locked()
        cmd = [
            self.binary_path,
            "--model",
            model,
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--disable-slash-commands",
            "-p",
            "",
        ]
        logger.info("Starting persistent Antigravity CLI stream: model=%s style=%s", model, style)
        self._proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=4 * 1024 * 1024,
        )
        assert self._proc.stderr is not None
        self._stderr_task = asyncio.create_task(self._drain_stderr(self._proc.stderr))
        self._active_model = model
        self._active_style = style
        self._turns_sent = 0

    async def stream_turn(
        self,
        user_prompt: str,
        model: str,
        effort: str,
        canvas_width: int,
        style: str,
    ) -> AsyncIterator[str]:
        effective_model = resolve_agy_model_with_effort(model, effort)
        async with self._lock:
            await self._ensure_process_locked(effective_model, style)
            assert self._proc and self._proc.stdin and self._proc.stdout

            # On turn 1 of this persistent session, prepend the system instructions once
            if self._turns_sent == 0:
                content = (
                    build_system_instructions(canvas_width=canvas_width, style=style)
                    + "\n\n"
                    + user_prompt
                )
            else:
                content = (
                    "Continue visualizing or editing objects on the same whiteboard. Do NOT use any tools. "
                    "Use `update` / `delete` with exact `id` or `group` from [BOARD_STATE] whenever asked to modify or remove existing drawings. "
                    "If [USER_GLOSSARY] is provided, ALWAYS use its exact canonical spellings for matching or phonetically similar proper nouns. "
                    "Output ONLY valid NDJSON ops.\n\n"
                    + user_prompt
                )

            payload = json.dumps({"event": "user", "message": {"content": content}}, ensure_ascii=False) + "\n"
            self._proc.stdin.write(payload.encode("utf-8"))
            await self._proc.stdin.drain()
            self._turns_sent += 1

            emitted_any_delta = False
            while True:
                raw = await asyncio.wait_for(self._proc.stdout.readline(), timeout=75.0)
                if not raw:
                    await self._stop_locked()
                    raise RuntimeError("Antigravity CLI (agy) 스트림이 예기치 않게 종료되었습니다.")
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue

                etype = ev.get("event")
                if etype == "step_update":
                    su = ev.get("step_update", {})
                    if su.get("step_type") == "agent_response":
                        td = su.get("text_delta")
                        if td:
                            emitted_any_delta = True
                            yield td
                elif etype == "result":
                    res = ev.get("result", {})
                    status = res.get("status")
                    if status and status != "SUCCESS":
                        err = res.get("error") or f"agy turn failed ({status})"
                        raise RuntimeError(err)
                    if not emitted_any_delta and res.get("response"):
                        yield res["response"]
                    break


class CodexAppServerClient:
    """Persistent JSON-RPC client for `codex app-server` with live token delta streaming."""

    def __init__(self, binary_path: str) -> None:
        self.binary_path = binary_path
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._req_id = 0
        self._thread_id: Optional[str] = None
        self._thread_model: Optional[str] = None
        self._thread_style: Optional[str] = None
        self._lock = asyncio.Lock()
        self._pending: Dict[int, asyncio.Future] = {}
        self._turn_queue: Optional[asyncio.Queue] = None
        self._reader_task: Optional[asyncio.Task] = None
        self._stderr_task: Optional[asyncio.Task] = None
        self._models_cache: List[Dict[str, Any]] = []
        self._ready = False

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None and self._ready

    async def start(self) -> None:
        if self.is_running:
            return
        async with self._lock:
            if self.is_running:
                return
            await self._stop_locked()
            logger.info("Starting persistent Codex app-server: %s", self.binary_path)
            self._proc = await asyncio.create_subprocess_exec(
                self.binary_path,
                "app-server",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=4 * 1024 * 1024,
            )
            self._reader_task = asyncio.create_task(self._read_stdout_loop())
            self._stderr_task = asyncio.create_task(self._read_stderr_loop())

            init_res = await self._request(
                "initialize",
                {"clientInfo": {"name": "live-sketch-studio", "version": "1.0.0"}},
                timeout=15.0,
            )
            logger.info("Codex app-server initialized: %s", str(init_res)[:120])
            await self._notify("initialized", {})
            self._ready = True

            try:
                m_res = await self._request("model/list", {}, timeout=10.0)
                self._models_cache = m_res.get("data", []) if isinstance(m_res, dict) else []
            except Exception as exc:
                logger.warning("Could not list Codex models: %s", exc)

    async def stop(self) -> None:
        async with self._lock:
            await self._stop_locked()

    async def _stop_locked(self) -> None:
        self._ready = False
        self._thread_id = None
        for fut in self._pending.values():
            if not fut.done():
                fut.cancel()
        self._pending.clear()
        if self._reader_task:
            self._reader_task.cancel()
            self._reader_task = None
        if self._stderr_task:
            self._stderr_task.cancel()
            self._stderr_task = None
        if self._proc is not None:
            try:
                self._proc.terminate()
                await asyncio.wait_for(self._proc.wait(), timeout=2.0)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None

    async def _send_raw(self, payload: Dict[str, Any]) -> None:
        if not self._proc or not self._proc.stdin:
            raise RuntimeError("Codex app-server is not running")
        line = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        self._proc.stdin.write(line)
        await self._proc.stdin.drain()

    async def _notify(self, method: str, params: Dict[str, Any]) -> None:
        await self._send_raw({"method": method, "params": params})

    async def _request(self, method: str, params: Dict[str, Any], timeout: float = 20.0) -> Any:
        self._req_id += 1
        rid = self._req_id
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        await self._send_raw({"id": rid, "method": method, "params": params})
        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending.pop(rid, None)

    async def _read_stdout_loop(self) -> None:
        assert self._proc and self._proc.stdout
        try:
            while True:
                raw = await self._proc.stdout.readline()
                if not raw:
                    break
                text = raw.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except json.JSONDecodeError:
                    continue

                if "id" in msg and msg["id"] in self._pending:
                    fut = self._pending[msg["id"]]
                    if not fut.done():
                        if "error" in msg:
                            fut.set_exception(RuntimeError(str(msg["error"])))
                        else:
                            fut.set_result(msg.get("result"))
                    continue

                method = msg.get("method")
                if self._turn_queue is not None and method in {
                    "item/agentMessage/delta",
                    "turn/completed",
                    "error",
                }:
                    await self._turn_queue.put(msg)
        except asyncio.CancelledError:
            return
        except Exception as exc:
            logger.error("Codex stdout reader error: %s", exc)
        finally:
            self._ready = False
            if self._turn_queue is not None:
                await self._turn_queue.put({"method": "error", "params": {"message": "Codex app-server exited"}})

    async def _read_stderr_loop(self) -> None:
        assert self._proc and self._proc.stderr
        try:
            while True:
                raw = await self._proc.stderr.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if line:
                    logger.debug("codex stderr: %s", line[:240])
        except asyncio.CancelledError:
            return

    def get_models(self) -> List[Dict[str, Any]]:
        out = []
        for m in self._models_cache:
            mid = m.get("id") or m.get("model")
            if not mid:
                continue
            efforts = [
                e.get("reasoningEffort")
                for e in m.get("supportedReasoningEfforts", [])
                if e.get("reasoningEffort")
            ]
            out.append(
                {
                    "id": mid,
                    "display": m.get("displayName") or mid,
                    "defaultEffort": m.get("defaultReasoningEffort") or "low",
                    "efforts": efforts or ["low", "medium", "high"],
                }
            )
        return out

    async def reset_thread(self) -> None:
        self._thread_id = None

    async def _ensure_thread(self, model: str, service_tier: str, canvas_width: int, style: str) -> str:
        if (
            self._thread_id is not None
            and self._thread_model == model
            and self._thread_style == style
        ):
            return self._thread_id

        params: Dict[str, Any] = {
            "ephemeral": True,
            "approvalPolicy": "never",
            "sandbox": "read-only",
            "baseInstructions": build_system_instructions(canvas_width=canvas_width, style=style),
        }
        if model:
            params["model"] = model
        if service_tier:
            params["serviceTier"] = service_tier

        res = await self._request("thread/start", params, timeout=20.0)
        tid = res["thread"]["id"]
        self._thread_id = tid
        self._thread_model = model
        self._thread_style = style
        logger.info("Started Codex sketch thread %s (model=%s, style=%s)", tid, model, style)
        return tid

    async def stream_turn(
        self,
        user_prompt: str,
        model: str,
        effort: str,
        service_tier: str,
        canvas_width: int,
        style: str,
    ) -> AsyncIterator[str]:
        await self.start()
        async with self._lock:
            tid = await self._ensure_thread(model, service_tier, canvas_width, style)
            self._turn_queue = asyncio.Queue()
            try:
                turn_params: Dict[str, Any] = {
                    "threadId": tid,
                    "input": [{"type": "text", "text": user_prompt}],
                }
                if effort:
                    turn_params["effort"] = effort
                if service_tier:
                    turn_params["serviceTier"] = service_tier
                if model:
                    turn_params["model"] = model

                await self._request("turn/start", turn_params, timeout=20.0)

                while True:
                    msg = await asyncio.wait_for(self._turn_queue.get(), timeout=60.0)
                    method = msg.get("method")
                    if method == "item/agentMessage/delta":
                        delta = msg.get("params", {}).get("delta", "")
                        if delta:
                            yield delta
                    elif method == "turn/completed":
                        break
                    elif method == "error":
                        err_msg = msg.get("params", {}).get("message") or str(msg)
                        raise RuntimeError(err_msg)
            finally:
                self._turn_queue = None


class CLIDrawingDirector:
    """Unified streaming CLI drawing engine supporting Antigravity CLI (agy), Gemini CLI, Codex, Claude, Custom."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.binaries = detect_cli_binaries()
        self._agy_client: Optional[AgyStreamClient] = (
            AgyStreamClient(self.binaries["agy"]) if self.binaries.get("agy") else None
        )
        self._codex_app: Optional[CodexAppServerClient] = (
            CodexAppServerClient(self.binaries["codex"]) if self.binaries.get("codex") else None
        )

    async def warmup(self) -> None:
        tasks = []
        if self._agy_client is not None:
            tasks.append(self._warmup_agy())
        if self.config.cli_provider == "codex-app" and self._codex_app is not None:
            tasks.append(self._warmup_codex())
        if tasks:
            await asyncio.gather(*tasks)

    async def _warmup_agy(self) -> None:
        assert self._agy_client is not None
        try:
            await self._agy_client.fetch_models()
            if self.config.cli_provider == "agy":
                eff_model = resolve_agy_model_with_effort(self.config.cli_model, self.config.cli_effort)
                await self._agy_client.start(
                    eff_model,
                    self.config.drawing_style,
                    canvas_width=self.config.canvas_width,
                    prewarm=True,
                )
        except Exception as exc:
            logger.warning("Antigravity CLI warmup failed: %s", exc)

    async def _warmup_codex(self) -> None:
        assert self._codex_app is not None
        try:
            await self._codex_app.start()
        except Exception as exc:
            logger.warning("Codex app-server warmup failed: %s", exc)

    async def shutdown(self) -> None:
        if self._agy_client is not None:
            await self._agy_client.stop()
        if self._codex_app is not None:
            await self._codex_app.stop()

    async def reset_session(self) -> None:
        if self._agy_client is not None:
            await self._agy_client.reset_session()
            if self.config.cli_provider == "agy":
                asyncio.create_task(self._warmup_agy())
        if self._codex_app is not None:
            await self._codex_app.reset_thread()

    def models_by_provider(self) -> Dict[str, List[Dict[str, Any]]]:
        agy_models = (self._agy_client._models_cache if self._agy_client and self._agy_client._models_cache else DEFAULT_AGY_MODELS)
        codex_models = (self._codex_app.get_models() if self._codex_app and self._codex_app.get_models() else DEFAULT_CODEX_MODELS)
        return {
            "agy": agy_models,
            "gemini": DEFAULT_GEMINI_MODELS,
            "codex-app": codex_models,
            "codex-exec": codex_models,
            "claude": [
                {"id": "claude-sonnet-4-5", "display": "Claude Sonnet", "defaultEffort": "low", "efforts": ["low"]},
                {"id": "claude-opus-4-5", "display": "Claude Opus", "defaultEffort": "low", "efforts": ["low"]},
            ],
            "custom": [{"id": "default", "display": "Custom CLI Default", "defaultEffort": "low", "efforts": ["low"]}],
        }

    def available_models(self) -> List[Dict[str, Any]]:
        mapping = self.models_by_provider()
        return mapping.get(self.config.cli_provider, DEFAULT_AGY_MODELS)

    def status_info(self) -> Dict[str, Any]:
        provider = self.config.cli_provider
        effective_model = (
            resolve_agy_model_with_effort(self.config.cli_model, self.config.cli_effort)
            if provider == "agy"
            else self.config.cli_model
        )
        stream_ready = False
        if provider == "agy":
            stream_ready = bool(self._agy_client and (self._agy_client.is_running or self.binaries.get("agy")))
        elif provider == "codex-app":
            stream_ready = bool(self._codex_app and self._codex_app.is_running)
        elif provider == "gemini":
            stream_ready = bool(self.binaries.get("gemini"))
        elif provider == "codex-exec":
            stream_ready = bool(self.binaries.get("codex"))
        elif provider == "claude":
            stream_ready = bool(self.binaries.get("claude"))
        elif provider == "custom":
            stream_ready = bool(self.config.cli_custom_cmd.strip())

        return {
            "provider": provider,
            "model": effective_model,
            "effort": self.config.cli_effort,
            "service_tier": self.config.cli_service_tier,
            "style": self.config.drawing_style,
            "custom_cmd": self.config.cli_custom_cmd,
            "binaries": self.binaries,
            "agy_ready": bool(self._agy_client and self._agy_client.is_running),
            "codex_app_ready": bool(self._codex_app and self._codex_app.is_running),
            "stream_ready": stream_ready,
        }

    def _build_turn_prompt(
        self,
        utterance: str,
        board: BoardState,
        source: str = "voice",
        glossary_context: str = "",
    ) -> str:
        spatial = board.build_spatial_context()
        tag = "LIVE_SPEECH" if source == "voice" else "SCRIPT_INPUT"
        parts = [spatial]
        if glossary_context:
            parts.append(glossary_context)
        parts.append(f"[{tag}]\n{utterance.strip()}")
        parts.append("Visualize this right now on the whiteboard. Output ONLY NDJSON drawing ops (one JSON object per line).")
        return "\n\n".join(parts)

    async def stream_ops(
        self,
        utterance: str,
        board: BoardState,
        source: str = "voice",
        glossary_context: str = "",
        on_metric: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> AsyncIterator[Dict[str, Any]]:
        """Stream normalized drawing ops in real time as the CLI emits NDJSON lines."""
        t0 = time.perf_counter()
        first_token_ms: Optional[float] = None
        first_op_ms: Optional[float] = None
        ops_count = 0
        parser = NDJSONStreamParser()
        prompt = self._build_turn_prompt(
            utterance,
            board,
            source=source,
            glossary_context=glossary_context,
        )

        provider = self.config.cli_provider

        if provider == "agy" and self._agy_client is not None:
            stream_iter = self._agy_client.stream_turn(
                user_prompt=prompt,
                model=self.config.cli_model,
                effort=self.config.cli_effort,
                canvas_width=self.config.canvas_width,
                style=self.config.drawing_style,
            )
        elif provider == "codex-app" and self._codex_app is not None:
            stream_iter = self._codex_app.stream_turn(
                user_prompt=prompt,
                model=self.config.cli_model,
                effort=self.config.cli_effort,
                service_tier=self.config.cli_service_tier,
                canvas_width=self.config.canvas_width,
                style=self.config.drawing_style,
            )
        else:
            full_prompt = (
                build_system_instructions(self.config.canvas_width, self.config.drawing_style)
                + "\n\n"
                + prompt
            )
            stream_iter = self._stream_subprocess_cli(provider, full_prompt)

        async for chunk in stream_iter:
            if first_token_ms is None and chunk:
                first_token_ms = round((time.perf_counter() - t0) * 1000, 1)
            for op in parser.feed(chunk):
                if first_op_ms is None:
                    first_op_ms = round((time.perf_counter() - t0) * 1000, 1)
                recorded = board.record_op(op)
                if recorded is not None:
                    ops_count += 1
                    yield recorded

        for op in parser.flush():
            if first_op_ms is None:
                first_op_ms = round((time.perf_counter() - t0) * 1000, 1)
            recorded = board.record_op(op)
            if recorded is not None:
                ops_count += 1
                yield recorded

        total_ms = round((time.perf_counter() - t0) * 1000, 1)
        if on_metric:
            on_metric(
                {
                    "provider": provider,
                    "model": self.status_info()["model"],
                    "ttft_ms": first_token_ms,
                    "first_op_ms": first_op_ms,
                    "total_ms": total_ms,
                    "ops_count": ops_count,
                }
            )

    async def _stream_subprocess_cli(self, provider: str, full_prompt: str) -> AsyncIterator[str]:
        """Subprocess streaming runner for gemini-cli, codex-exec, claude, or custom CLI."""
        cmd: List[str]
        mode = "raw"

        if provider == "gemini":
            exe = self.binaries.get("gemini")
            if not exe:
                raise RuntimeError("gemini CLI가 설치되어 있지 않습니다 (npm install -g @google/gemini-cli).")
            cmd = [exe, "--skip-trust", "--output-format", "stream-json"]
            if self.config.cli_model and self.config.cli_model != "auto":
                cmd.extend(["-m", self.config.cli_model])
            cmd.extend(["-p", "Output ONLY valid NDJSON drawing ops."])
            mode = "gemini-stream-json"

        elif provider == "codex-exec":
            exe = self.binaries.get("codex")
            if not exe:
                raise RuntimeError("codex CLI 바이너리를 찾을 수 없습니다.")
            cmd = [
                exe,
                "exec",
                "--ephemeral",
                "--skip-git-repo-check",
                "--ignore-user-config",
                "--ignore-rules",
                "--no-subagents",
                "--web-search",
                "disabled",
                "--sandbox",
                "read-only",
                "--effort",
                self.config.cli_effort or "low",
                "--reasoning-summary",
                "none",
                "--json",
            ]
            if self.config.cli_model:
                cmd.extend(["-m", self.config.cli_model])
            cmd.append("-")
            mode = "codex-jsonl"

        elif provider == "claude":
            exe = self.binaries.get("claude")
            if not exe:
                raise RuntimeError("claude CLI가 PATH에 설치되어 있지 않습니다.")
            cmd = [exe, "-p", "--output-format", "text"]
            if self.config.cli_model and "claude" in self.config.cli_model.lower():
                cmd.extend(["--model", self.config.cli_model])

        elif provider == "custom":
            if not self.config.cli_custom_cmd.strip():
                raise RuntimeError("커스텀 CLI 명령어가 비어 있습니다. 설정에서 CLI 명령을 입력하세요.")
            cmd = shlex.split(self.config.cli_custom_cmd, posix=False)

        else:
            raise RuntimeError(f"지원하지 않거나 사용할 수 없는 CLI 공급자입니다: {provider}")

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=4 * 1024 * 1024,
        )
        assert proc.stdin and proc.stdout
        proc.stdin.write(full_prompt.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()

        while True:
            raw = await proc.stdout.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace")
            if mode == "codex-jsonl":
                try:
                    ev = json.loads(line)
                    if ev.get("type") == "item.completed":
                        item = ev.get("item", {})
                        if item.get("type") == "agent_message" and item.get("text"):
                            yield item["text"] + "\n"
                except json.JSONDecodeError:
                    continue
            elif mode == "gemini-stream-json":
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ev_type = ev.get("type")
                if ev_type == "message" and ev.get("role") == "assistant":
                    content = ev.get("content")
                    if isinstance(content, str) and content:
                        yield content
                elif ev_type == "result" and ev.get("response"):
                    yield str(ev["response"])
                elif ev_type == "error":
                    raise RuntimeError(str(ev.get("message") or ev))
            else:
                yield line

        rc = await proc.wait()
        if rc != 0 and proc.stderr:
            err = (await proc.stderr.read()).decode("utf-8", errors="replace").strip()
            if err:
                raise RuntimeError(f"CLI 종료 코드 {rc}: {err[:300]}")
