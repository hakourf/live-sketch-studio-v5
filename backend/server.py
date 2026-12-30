"""FastAPI + WebSocket hub uniting Nemotron 3.5 Streaming STT, CLI Director, and Live Whiteboard."""

from __future__ import annotations

import asyncio
import json
import logging
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from fastapi import FastAPI, File, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .cli_director import CLIDrawingDirector
from .config import AppConfig, FRONTEND_DIR, NEMOTRON_PROFILES, PROJECT_ROOT
from .demo_scripts import DEMO_SCRIPTS, INSTANT_SHOWCASE_NDJSON
from .glossary import GlossaryStore
from .protocol import BoardState, NDJSONStreamParser, normalize_op
from .stt_nemotron import (
    LocalMicCapture,
    NemotronStreamingEngine,
    NemotronStreamSession,
    STTEvent,
    list_local_audio_devices,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
FRONTEND_VERSION = "2026.12.31.7-v5"

logger = logging.getLogger("live_sketch.server")


class PromptRequest(BaseModel):
    text: str
    source: str = "script"


class DirectDrawRequest(BaseModel):
    ops: Optional[List[Dict[str, Any]]] = None
    ndjson: Optional[str] = None
    clear_first: bool = False


class ObjectUpdateRequest(BaseModel):
    patch: Dict[str, Any]
    is_group: bool = False
    learn_glossary: bool = True


class GlossaryAddRequest(BaseModel):
    canonical: str
    aliases: List[str] = []
    note: str = ""
    replace_on_board: bool = True


class GlossarySettingsRequest(BaseModel):
    auto_learn: bool = True


class TranscriptCorrectionRequest(BaseModel):
    old_text: str
    new_text: str
    update_board: bool = True


class ConfigPatch(BaseModel):
    cli_provider: Optional[str] = None
    cli_model: Optional[str] = None
    cli_effort: Optional[str] = None
    cli_service_tier: Optional[str] = None
    cli_custom_cmd: Optional[str] = None
    stt_language: Optional[str] = None
    stt_chunk_ms: Optional[int] = None
    drawing_style: Optional[str] = None


class SessionHub:
    """Shared whiteboard session state, WebSocket broadcast, STT pipeline, and coalesced CLI worker."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.board = BoardState(canvas_width=config.canvas_width)
        self.glossary = GlossaryStore(PROJECT_ROOT / "data" / "glossary.json")
        self.stt_engine = NemotronStreamingEngine(
            model_dir=config.nemotron_dir,
            language=config.stt_language,
            num_threads=config.stt_num_threads,
            provider=config.stt_provider,
            chunk_ms=config.stt_chunk_ms,
        )
        self.director = CLIDrawingDirector(config)
        self.clients: Set[WebSocket] = set()
        self._pending_utterances: List[Dict[str, str]] = []
        self._queue_event = asyncio.Event()
        self._worker_task: Optional[asyncio.Task] = None
        self._is_drawing = False
        self._local_mic: Optional[LocalMicCapture] = None
        self._local_stt_session: Optional[NemotronStreamSession] = None
        self._local_audio_queue: Optional[asyncio.Queue] = None
        self._local_stt_worker: Optional[asyncio.Task] = None

    async def startup(self) -> None:
        self._worker_task = asyncio.create_task(self._draw_worker_loop())
        # Pre-warm both Nemotron (in thread) and Codex app-server concurrently
        asyncio.create_task(self._warmup_all())

    async def _warmup_all(self) -> None:
        async def _load_stt() -> None:
            if not self.config.nemotron_ready():
                logger.warning("Nemotron model files not found at %s", self.config.nemotron_dir)
                return
            try:
                await asyncio.to_thread(self.stt_engine.ensure_loaded)
                await self.broadcast(
                    {
                        "type": "status",
                        "stt_loaded": True,
                        "stt_load_sec": self.stt_engine.load_time_sec,
                    }
                )
            except Exception as exc:
                logger.exception("Nemotron load error")
                await self.broadcast({"type": "error", "message": f"Nemotron 로드 실패: {exc}"})

        async def _load_cli() -> None:
            await self.director.warmup()
            await self.broadcast(
                {
                    "type": "status",
                    "cli": self.director.status_info(),
                    "models": self.director.available_models(),
                    "models_by_provider": self.director.models_by_provider(),
                }
            )

        await asyncio.gather(_load_stt(), _load_cli())

    async def shutdown(self) -> None:
        self.stop_local_mic()
        if self._worker_task:
            self._worker_task.cancel()
        await self.director.shutdown()

    async def broadcast(self, payload: Dict[str, Any]) -> None:
        if not self.clients:
            return
        data = json.dumps(payload, ensure_ascii=False)
        dead: List[WebSocket] = []
        for ws in list(self.clients):
            try:
                await ws.send_text(data)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)

    def enqueue_utterance(self, text: str, source: str = "voice") -> None:
        clean = text.strip()
        if not clean:
            return
        self._pending_utterances.append({"text": clean, "source": source})
        self._queue_event.set()
        asyncio.create_task(
            self.broadcast(
                {
                    "type": "queue_updated",
                    "queued_count": len(self._pending_utterances),
                    "queued_texts": [item["text"] for item in self._pending_utterances],
                    "is_drawing": self._is_drawing,
                }
            )
        )

    async def _draw_worker_loop(self) -> None:
        """Consumes speech/script utterances sequentially, coalescing bursts while busy."""
        try:
            while True:
                await self._queue_event.wait()
                self._queue_event.clear()

                while self._pending_utterances:
                    # Coalesce rapid consecutive voice chunks, keep script steps distinct
                    first = self._pending_utterances.pop(0)
                    merged_texts = [first["text"]]
                    src = first["source"]
                    if src == "voice":
                        while self._pending_utterances and self._pending_utterances[0]["source"] == "voice":
                            merged_texts.append(self._pending_utterances.pop(0)["text"])
                    utterance = " ".join(merged_texts).strip()
                    if not utterance:
                        continue
                    if src == "voice":
                        utterance, _ = self.glossary.apply_to_text(utterance)

                    self._is_drawing = True
                    self.board.transcript_history.append(utterance)
                    await self.broadcast(
                        {
                            "type": "director_start",
                            "utterance": utterance,
                            "source": src,
                            "provider": self.config.cli_provider,
                            "model": self.config.cli_model,
                            "queued_count": len(self._pending_utterances),
                        }
                    )

                    metrics_holder: Dict[str, Any] = {}
                    glossary_ctx = self.glossary.build_prompt_context()
                    try:
                        async for op in self.director.stream_ops(
                            utterance=utterance,
                            board=self.board,
                            source=src,
                            glossary_context=glossary_ctx,
                            on_metric=lambda m: metrics_holder.update(m),
                        ):
                            await self.broadcast({"type": "draw_op", "op": op})
                    except Exception as exc:
                        logger.exception("CLI director failed")
                        await self.broadcast(
                            {"type": "error", "message": f"CLI 드로잉 오류: {exc}"}
                        )
                    finally:
                        self._is_drawing = False
                        await self.broadcast(
                            {
                                "type": "director_done",
                                "utterance": utterance,
                                "metrics": metrics_holder,
                                "total_ops": len(self.board.ops),
                                "max_y": int(self.board.max_y),
                            }
                        )
        except asyncio.CancelledError:
            return

    async def run_direct_ops(
        self,
        ops: List[Dict[str, Any]],
        clear_first: bool = False,
        pacing_ms: int = 0,
    ) -> int:
        if clear_first:
            await self.clear_board()
        count = 0
        for raw in ops:
            norm = normalize_op(raw)
            if norm is None:
                continue
            recorded = self.board.record_op(norm)
            if recorded is None:
                continue
            await self.broadcast({"type": "draw_op", "op": recorded})
            count += 1
            if pacing_ms > 0:
                await asyncio.sleep(pacing_ms / 1000.0)
        return count

    async def add_manual_op(
        self,
        raw_op: Dict[str, Any],
        instant: bool = True,
        select: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """Record a user-drawn manual shape/curve/arrow/freehand op and broadcast immediately."""
        norm = normalize_op(raw_op)
        if norm is None:
            return None
        recorded = self.board.record_op(norm)
        if recorded is not None:
            await self.broadcast(
                {
                    "type": "draw_op",
                    "op": recorded,
                    "instant": instant,
                    "select": select,
                }
            )
        return recorded

    async def update_object(
        self,
        target: str,
        patch: Dict[str, Any],
        is_group: bool = False,
        learn_glossary: bool = True,
    ) -> Optional[Dict[str, Any]]:
        raw: Dict[str, Any] = {"op": "update", "patch": patch}
        if is_group:
            raw["group"] = target
        else:
            raw["id"] = target
        norm = normalize_op(raw)
        if norm is None:
            return None

        # Capture previous text before mutating so user typo/proper-noun edits auto-learn into glossary
        before_texts: List[Tuple[str, str]] = []
        if learn_glossary and isinstance(patch, dict) and ("text" in patch or "title" in patch):
            indices = self.board._find_matching_indices(ids=norm.get("ids"), group=norm.get("group"))
            for idx in indices:
                existing = self.board.ops[idx]
                kind = existing.get("op")
                old_val = str(existing.get("title") or "") if kind == "section" else str(existing.get("text") or "")
                new_val = str(patch.get("title") if kind == "section" and "title" in patch else patch.get("text", "")).strip()
                if old_val and new_val and old_val != new_val:
                    before_texts.append((old_val, new_val))

        recorded = self.board.record_op(norm)
        if recorded is not None:
            await self.broadcast({"type": "draw_op", "op": recorded})
            if before_texts:
                all_learned: List[Dict[str, str]] = []
                for old_val, new_val in before_texts:
                    for w, r in self.glossary.learn_from_edit(old_val, new_val):
                        all_learned.append({"wrong": w, "right": r})
                if all_learned:
                    await self.broadcast(
                        {
                            "type": "glossary_updated",
                            "glossary": self.glossary.to_dict(),
                            "learned": all_learned,
                        }
                    )
        return recorded

    async def apply_pairs_to_board(self, pairs: List[Tuple[str, str]]) -> int:
        """Retroactively update any existing whiteboard objects containing corrected aliases."""
        if not pairs:
            return 0
        updated_count = 0
        for obj in list(self.board.ops):
            oid = str(obj.get("id") or "")
            if not oid:
                continue
            kind = obj.get("op")
            field = "title" if kind == "section" else "text"
            cur = str(obj.get(field) or "")
            if not cur:
                continue
            nxt = cur
            for wrong, right in pairs:
                nxt = self.glossary.apply_single_pair(nxt, wrong, right)
            if nxt != cur:
                res = await self.update_object(oid, {field: nxt}, is_group=False, learn_glossary=False)
                if res is not None:
                    updated_count += 1
        return updated_count

    async def correct_transcript(
        self,
        old_text: str,
        new_text: str,
        update_board: bool = True,
    ) -> Dict[str, Any]:
        """Learn proper-noun correction from a transcript edit and optionally fix existing canvas objects."""
        old_clean = (old_text or "").strip()
        new_clean = (new_text or "").strip()
        learned_pairs = self.glossary.learn_from_edit(old_clean, new_clean, force=True)

        # Update matching history entry (latest first)
        for i in range(len(self.board.transcript_history) - 1, -1, -1):
            if self.board.transcript_history[i] == old_clean:
                self.board.transcript_history[i] = new_clean
                break

        board_updated = 0
        if update_board and learned_pairs:
            board_updated = await self.apply_pairs_to_board(learned_pairs)

        learned_payload = [{"wrong": w, "right": r} for w, r in learned_pairs]
        await self.broadcast(
            {
                "type": "glossary_updated",
                "glossary": self.glossary.to_dict(),
                "learned": learned_payload,
            }
        )
        return {
            "ok": True,
            "learned": learned_payload,
            "board_updated": board_updated,
            "glossary": self.glossary.to_dict(),
        }

    async def delete_object(self, target: str, is_group: bool = False) -> Optional[Dict[str, Any]]:
        raw: Dict[str, Any] = {"op": "delete"}
        if is_group:
            raw["group"] = target
        else:
            raw["id"] = target
        norm = normalize_op(raw)
        if norm is None:
            return None
        recorded = self.board.record_op(norm)
        if recorded is not None:
            await self.broadcast({"type": "draw_op", "op": recorded})
        return recorded

    async def clear_board(self) -> None:
        self._pending_utterances.clear()
        self.board.reset()
        await self.director.reset_session()
        await self.broadcast({"type": "draw_op", "op": {"op": "clear"}})

    def start_local_mic(self, device_id: Optional[int] = None) -> None:
        self.stop_local_mic()
        loop = asyncio.get_running_loop()
        self._local_stt_session = self.stt_engine.create_session(language=self.config.stt_language)
        self._local_audio_queue = asyncio.Queue(maxsize=250)

        def _on_audio(pcm_bytes: bytes) -> None:
            q = self._local_audio_queue
            if q is not None:
                try:
                    q.put_nowait(pcm_bytes)
                except asyncio.QueueFull:
                    pass

        self._local_stt_worker = asyncio.create_task(self._local_mic_worker_loop())
        self._local_mic = LocalMicCapture(loop=loop, on_audio=_on_audio, device_id=device_id)
        self._local_mic.start()

    async def _local_mic_worker_loop(self) -> None:
        """Dedicated non-blocking consumer for local mic PCM chunks, coalescing queued bursts."""
        q = self._local_audio_queue
        if q is None:
            return
        try:
            while True:
                first = await q.get()
                if first is None:
                    break
                chunks = [first]
                while not q.empty() and len(chunks) < 12:
                    nxt = q.get_nowait()
                    if nxt is None:
                        break
                    chunks.append(nxt)
                sess = self._local_stt_session
                if sess is None:
                    break
                merged = b"".join(chunks)
                events = await asyncio.to_thread(sess.accept_pcm16, merged, 16000)
                if events:
                    await self._dispatch_stt_events(events, auto_draw=True)
        except asyncio.CancelledError:
            return

    def stop_local_mic(self) -> None:
        if self._local_mic is not None:
            self._local_mic.stop()
            self._local_mic = None
        if self._local_stt_worker is not None:
            self._local_stt_worker.cancel()
            self._local_stt_worker = None
        self._local_audio_queue = None
        if self._local_stt_session is not None:
            ev = self._local_stt_session.flush()
            self._local_stt_session = None
            if ev and ev.text:
                fixed, _ = self.glossary.apply_to_text(ev.text)
                self.enqueue_utterance(fixed, source="voice")

    async def _dispatch_stt_events(self, events: List[STTEvent], auto_draw: bool = True) -> None:
        for ev in events:
            if ev.kind == "partial":
                fixed, _ = self.glossary.apply_to_text(ev.text)
                fixed_buf, _ = self.glossary.apply_to_text(ev.full_buffer)
                await self.broadcast(
                    {
                        "type": "stt_partial",
                        "text": fixed,
                        "full_buffer": fixed_buf,
                        "latency_ms": ev.latency_ms,
                    }
                )
            elif ev.kind == "final" and ev.text:
                fixed, applied = self.glossary.apply_to_text(ev.text)
                await self.broadcast(
                    {
                        "type": "stt_final",
                        "text": fixed,
                        "raw_text": ev.text,
                        "corrected": [{"wrong": w, "right": r} for w, r in applied],
                        "reason": ev.reason,
                    }
                )
                if auto_draw:
                    self.enqueue_utterance(fixed, source="voice")

    def full_status(self) -> Dict[str, Any]:
        avail_chunks = [ms for ms, p in NEMOTRON_PROFILES.items() if (p / "encoder.int8.onnx").exists()]
        return {
            "stt_loaded": self.stt_engine.is_loaded,
            "stt_ready_files": self.config.nemotron_ready(),
            "stt_load_sec": self.stt_engine.load_time_sec,
            "stt_language": self.config.stt_language,
            "stt_chunk_ms": self.config.stt_chunk_ms,
            "stt_available_chunks": sorted(avail_chunks),
            "stt_model_name": f"nvidia/nemotron-3.5-asr-streaming-0.6b ({self.config.stt_chunk_ms}ms INT8)",
            "local_mic_active": self._local_mic is not None,
            "is_drawing": self._is_drawing,
            "total_ops": len(self.board.ops),
            "max_y": int(self.board.max_y),
            "cli": self.director.status_info(),
            "models": self.director.available_models(),
            "models_by_provider": self.director.models_by_provider(),
        }


def create_app(config: Optional[AppConfig] = None) -> FastAPI:
    cfg = config or AppConfig()
    hub = SessionHub(cfg)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await hub.startup()
        yield
        await hub.shutdown()

    app = FastAPI(title="Live Sketch Studio", version="1.0.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def no_cache_static(request: Request, call_next):
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            response.headers["Pragma"] = "no-cache"
        return response

    @app.get("/api/status")
    async def api_status():
        return hub.full_status()

    @app.get("/api/audio-devices")
    async def api_audio_devices():
        return {"devices": list_local_audio_devices()}

    @app.get("/api/demos")
    async def api_demos():
        return {
            "scripts": DEMO_SCRIPTS,
            "instant_showcase_count": len(INSTANT_SHOWCASE_NDJSON),
        }

    @app.post("/api/demos/instant-showcase")
    async def api_instant_showcase(clear_first: bool = True, pacing_ms: int = 110):
        asyncio.create_task(
            hub.run_direct_ops(INSTANT_SHOWCASE_NDJSON, clear_first=clear_first, pacing_ms=pacing_ms)
        )
        return {"ok": True, "ops": len(INSTANT_SHOWCASE_NDJSON)}

    @app.post("/api/config")
    async def api_update_config(patch: ConfigPatch):
        cli_changed = False
        if patch.cli_provider is not None and patch.cli_provider != hub.config.cli_provider:
            hub.config.cli_provider = patch.cli_provider
            cli_changed = True
        if patch.cli_model is not None and patch.cli_model != hub.config.cli_model:
            hub.config.cli_model = patch.cli_model
            cli_changed = True
        if patch.cli_effort is not None and patch.cli_effort != hub.config.cli_effort:
            hub.config.cli_effort = patch.cli_effort
            cli_changed = True
        if patch.cli_service_tier is not None:
            hub.config.cli_service_tier = patch.cli_service_tier
        if patch.cli_custom_cmd is not None:
            hub.config.cli_custom_cmd = patch.cli_custom_cmd
        if patch.stt_language is not None:
            hub.config.stt_language = patch.stt_language
            hub.stt_engine.language = patch.stt_language
            if hub._local_stt_session is not None:
                hub._local_stt_session.set_language(patch.stt_language)
        if patch.stt_chunk_ms is not None and patch.stt_chunk_ms != hub.config.stt_chunk_ms:
            target_dir = NEMOTRON_PROFILES.get(patch.stt_chunk_ms)
            if target_dir is None or not (target_dir / "encoder.int8.onnx").exists():
                raise HTTPException(status_code=400, detail=f"Nemotron {patch.stt_chunk_ms}ms 모델이 설치되어 있지 않습니다.")
            hub.config.stt_chunk_ms = patch.stt_chunk_ms
            hub.config.nemotron_dir = target_dir
            await asyncio.to_thread(hub.stt_engine.switch_model, target_dir, patch.stt_chunk_ms)
            if hub._local_mic is not None:
                hub.stop_local_mic()
                hub.start_local_mic()
        if patch.drawing_style is not None and patch.drawing_style != hub.config.drawing_style:
            hub.config.drawing_style = patch.drawing_style
            cli_changed = True
        if cli_changed:
            await hub.director.reset_session()
            asyncio.create_task(hub.director.warmup())
        await hub.broadcast({"type": "status", **hub.full_status()})
        return hub.full_status()

    @app.post("/api/prompt")
    async def api_prompt(req: PromptRequest):
        if not req.text.strip():
            raise HTTPException(status_code=400, detail="Empty text")
        hub.enqueue_utterance(req.text, source=req.source)
        return {"ok": True, "queued": len(hub._pending_utterances)}

    @app.post("/api/draw")
    async def api_direct_draw(req: DirectDrawRequest):
        ops_list: List[Dict[str, Any]] = []
        if req.ops:
            ops_list.extend(req.ops)
        if req.ndjson:
            parser = NDJSONStreamParser()
            ops_list.extend(parser.feed(req.ndjson + "\n"))
            ops_list.extend(parser.flush())
        count = await hub.run_direct_ops(ops_list, clear_first=req.clear_first)
        return {"ok": True, "drawn": count, "total_ops": len(hub.board.ops)}

    @app.post("/api/clear")
    async def api_clear():
        await hub.clear_board()
        return {"ok": True}

    @app.get("/api/board")
    async def api_board():
        return {
            "ops": hub.board.ops,
            "objects": hub.board.list_object_summaries(),
            "max_y": hub.board.max_y,
            "transcripts": hub.board.transcript_history,
        }

    @app.get("/api/objects")
    async def api_objects():
        return {"objects": hub.board.list_object_summaries(), "total": len(hub.board.ops)}

    @app.patch("/api/objects/{obj_id}")
    async def api_update_object(obj_id: str, req: ObjectUpdateRequest):
        res = await hub.update_object(
            obj_id,
            req.patch,
            is_group=req.is_group,
            learn_glossary=req.learn_glossary,
        )
        if res is None:
            raise HTTPException(status_code=404, detail=f"Object not found: {obj_id}")
        return {"ok": True, "event": res, "total_ops": len(hub.board.ops)}

    @app.delete("/api/objects/{obj_id}")
    async def api_delete_object(obj_id: str, is_group: bool = False):
        res = await hub.delete_object(obj_id, is_group=is_group)
        if res is None:
            raise HTTPException(status_code=404, detail=f"Object not found: {obj_id}")
        return {"ok": True, "event": res, "total_ops": len(hub.board.ops)}

    @app.get("/api/glossary")
    async def api_get_glossary():
        return hub.glossary.to_dict()

    @app.post("/api/glossary")
    async def api_add_glossary(req: GlossaryAddRequest):
        entry = hub.glossary.upsert_term(req.canonical, aliases=req.aliases, note=req.note)
        if entry is None:
            raise HTTPException(status_code=400, detail="정확한 용어를 입력해 주세요.")
        board_updated = 0
        if req.replace_on_board and entry.aliases:
            board_updated = await hub.apply_pairs_to_board([(a, entry.canonical) for a in entry.aliases])
        payload = hub.glossary.to_dict()
        await hub.broadcast({"type": "glossary_updated", "glossary": payload, "learned": []})
        return {"ok": True, "entry": entry.__dict__, "board_updated": board_updated, "glossary": payload}

    @app.delete("/api/glossary/{term_id}")
    async def api_delete_glossary(term_id: str):
        deleted = hub.glossary.delete_term(term_id)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Glossary term not found: {term_id}")
        payload = hub.glossary.to_dict()
        await hub.broadcast({"type": "glossary_updated", "glossary": payload, "learned": []})
        return {"ok": True, "glossary": payload}

    @app.post("/api/glossary/settings")
    async def api_glossary_settings(req: GlossarySettingsRequest):
        payload = hub.glossary.set_auto_learn(req.auto_learn)
        await hub.broadcast({"type": "glossary_updated", "glossary": payload, "learned": []})
        return payload

    @app.post("/api/glossary/correct-transcript")
    async def api_correct_transcript(req: TranscriptCorrectionRequest):
        return await hub.correct_transcript(req.old_text, req.new_text, update_board=req.update_board)

    @app.post("/api/stt/test-ko")
    async def api_stt_test_ko(draw: bool = False):
        wav_path = hub.config.nemotron_dir / "test_wavs" / "ko.wav"
        if not wav_path.exists():
            raise HTTPException(status_code=404, detail="test_wavs/ko.wav not found")

        loop = asyncio.get_running_loop()

        def _on_partial(txt: str) -> None:
            asyncio.run_coroutine_threadsafe(
                hub.broadcast({"type": "stt_partial", "text": txt, "full_buffer": txt}),
                loop,
            )

        res = await asyncio.to_thread(
            hub.stt_engine.transcribe_file_streaming,
            wav_path,
            "ko",
            _on_partial,
        )
        if res["text"]:
            fixed, _ = hub.glossary.apply_to_text(res["text"])
            res["text"] = fixed
            await hub.broadcast({"type": "stt_final", "text": fixed, "reason": "test_wav"})
            if draw:
                hub.enqueue_utterance(fixed, source="voice")
        return res

    @app.post("/api/stt/upload")
    async def api_stt_upload(file: UploadFile = File(...), draw: bool = True):
        suffix = Path(file.filename or "audio.wav").suffix or ".wav"
        data = await file.read()
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp.write(data)
            tmp_path = Path(tmp.name)
        try:
            res = await asyncio.to_thread(
                hub.stt_engine.transcribe_file_streaming,
                tmp_path,
                hub.config.stt_language,
            )
            if res["text"]:
                fixed, _ = hub.glossary.apply_to_text(res["text"])
                res["text"] = fixed
                await hub.broadcast({"type": "stt_final", "text": fixed, "reason": "audio_file"})
                if draw:
                    hub.enqueue_utterance(fixed, source="voice")
            return res
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass

    @app.websocket("/ws/session")
    async def ws_session(ws: WebSocket):
        await ws.accept()
        hub.clients.add(ws)
        stt_session: Optional[NemotronStreamSession] = None
        stt_auto_draw = True
        audio_queue: asyncio.Queue = asyncio.Queue(maxsize=300)

        async def _ws_stt_worker() -> None:
            """Dedicated non-blocking STT worker for this WebSocket so ws.receive() never stalls."""
            nonlocal stt_session
            try:
                while True:
                    first = await audio_queue.get()
                    if first is None:
                        break
                    chunks = [first]
                    # Coalesce any buffered PCM chunks into a single Nemotron step so we never fall behind!
                    while not audio_queue.empty() and len(chunks) < 12:
                        nxt = audio_queue.get_nowait()
                        if nxt is None:
                            return
                        chunks.append(nxt)
                    if stt_session is None:
                        try:
                            stt_session = await asyncio.to_thread(
                                hub.stt_engine.create_session,
                                hub.config.stt_language,
                            )
                        except Exception as exc:
                            await ws.send_text(json.dumps({"type": "error", "message": f"Nemotron STT 오류: {exc}"}))
                            continue
                    merged = b"".join(chunks)
                    events = await asyncio.to_thread(stt_session.accept_pcm16, merged, 16000)
                    if events:
                        await hub._dispatch_stt_events(events, auto_draw=stt_auto_draw)
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.exception("WebSocket STT worker error: %s", exc)

        stt_worker_task = asyncio.create_task(_ws_stt_worker())

        # Send initial state snapshot
        await ws.send_text(
            json.dumps(
                {
                    "type": "init",
                    "client_version": FRONTEND_VERSION,
                    "status": hub.full_status(),
                    "ops": hub.board.ops,
                    "transcripts": hub.board.transcript_history,
                    "glossary": hub.glossary.to_dict(),
                },
                ensure_ascii=False,
            )
        )

        try:
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    break

                # Binary frames = 16kHz mono PCM16 audio chunks -> non-blocking push to STT queue!
                if msg.get("bytes") is not None:
                    pcm_bytes = msg["bytes"]
                    if pcm_bytes:
                        if audio_queue.full():
                            try:
                                audio_queue.get_nowait()
                            except asyncio.QueueEmpty:
                                pass
                        audio_queue.put_nowait(pcm_bytes)
                    continue

                if msg.get("text") is not None:
                    try:
                        data = json.loads(msg["text"])
                    except json.JSONDecodeError:
                        continue
                    kind = data.get("type")

                    if kind == "mic_start":
                        lang = data.get("language") or hub.config.stt_language
                        stt_auto_draw = bool(data.get("auto_draw", True))
                        while not audio_queue.empty():
                            try:
                                audio_queue.get_nowait()
                            except asyncio.QueueEmpty:
                                break
                        try:
                            stt_session = await asyncio.to_thread(hub.stt_engine.create_session, lang)
                            await ws.send_text(
                                json.dumps({"type": "mic_ready", "language": lang, "engine": f"nemotron-3.5-{hub.config.stt_chunk_ms}ms"})
                            )
                        except Exception as exc:
                            await ws.send_text(json.dumps({"type": "error", "message": f"Nemotron 시작 실패: {exc}"}))

                    elif kind == "mic_stop":
                        while not audio_queue.empty():
                            try:
                                audio_queue.get_nowait()
                            except asyncio.QueueEmpty:
                                break
                        if stt_session is not None:
                            ev = await asyncio.to_thread(stt_session.flush)
                            stt_session = None
                            if ev and ev.text:
                                await hub._dispatch_stt_events([ev], auto_draw=stt_auto_draw)
                        await ws.send_text(json.dumps({"type": "stt_partial", "text": "", "full_buffer": ""}))

                    elif kind == "mic_flush":
                        if stt_session is not None:
                            ev = await asyncio.to_thread(stt_session.flush)
                            if ev and ev.text:
                                await hub._dispatch_stt_events([ev], auto_draw=True)
                            await ws.send_text(json.dumps({"type": "stt_partial", "text": "", "full_buffer": ""}))

                    elif kind == "local_mic_start":
                        dev_id = data.get("device_id")
                        try:
                            await asyncio.to_thread(hub.stt_engine.ensure_loaded)
                            hub.start_local_mic(device_id=dev_id)
                            await hub.broadcast({"type": "status", **hub.full_status()})
                        except Exception as exc:
                            await ws.send_text(json.dumps({"type": "error", "message": f"로컬 마이크 실패: {exc}"}))

                    elif kind == "local_mic_stop":
                        hub.stop_local_mic()
                        await hub.broadcast({"type": "status", **hub.full_status()})

                    elif kind == "prompt":
                        txt = str(data.get("text") or "").strip()
                        if txt:
                            hub.enqueue_utterance(txt, source=str(data.get("source") or "script"))

                    elif kind == "run_ndjson":
                        ndjson = str(data.get("ndjson") or "")
                        clear_first = bool(data.get("clear_first", False))
                        pacing_ms = int(data.get("pacing_ms", 0))
                        parser = NDJSONStreamParser()
                        ops = parser.feed(ndjson + "\n") + parser.flush()
                        asyncio.create_task(hub.run_direct_ops(ops, clear_first=clear_first, pacing_ms=pacing_ms))

                    elif kind == "add_op":
                        raw_op = data.get("op")
                        if isinstance(raw_op, dict):
                            await hub.add_manual_op(
                                raw_op,
                                instant=bool(data.get("instant", True)),
                                select=bool(data.get("select", False)),
                            )

                    elif kind == "update_object":
                        target = str(data.get("id") or data.get("target") or "").strip()
                        patch = data.get("patch") if isinstance(data.get("patch"), dict) else {}
                        is_group = bool(data.get("is_group", False))
                        learn_glossary = bool(data.get("learn_glossary", True))
                        if target and patch:
                            await hub.update_object(target, patch, is_group=is_group, learn_glossary=learn_glossary)

                    elif kind == "delete_object":
                        target = str(data.get("id") or data.get("target") or "").strip()
                        is_group = bool(data.get("is_group", False))
                        if target:
                            await hub.delete_object(target, is_group=is_group)

                    elif kind == "glossary_correct_transcript":
                        old_t = str(data.get("old_text") or "").strip()
                        new_t = str(data.get("new_text") or "").strip()
                        if old_t and new_t and old_t != new_t:
                            await hub.correct_transcript(old_t, new_t, update_board=bool(data.get("update_board", True)))

                    elif kind == "clear":
                        await hub.clear_board()

        except WebSocketDisconnect:
            pass
        finally:
            stt_worker_task.cancel()
            hub.clients.discard(ws)

    # Serve static frontend
    if FRONTEND_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

        @app.get("/")
        async def serve_index():
            return FileResponse(str(FRONTEND_DIR / "index.html"))

    return app


app = create_app()
