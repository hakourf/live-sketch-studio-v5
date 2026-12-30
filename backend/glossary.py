"""Persistent Proper-Noun Glossary & Automatic Correction Memory for Live Sketch Studio v5.

Provides two-layer correction so custom names, companies, and domain terms stick across turns:
  1. Instant deterministic STT post-correction (whitespace-tolerant matching for Korean spacing drift)
  2. Compact `[USER_GLOSSARY]` prompt injection so the LLM fixes even unseen phonetic near-misses contextually
  3. Automatic term-pair extraction when a user edits a misrecognized canvas text or transcript!
"""

from __future__ import annotations

import difflib
import json
import logging
import re
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("live_sketch.glossary")


@dataclass
class GlossaryEntry:
    id: str
    canonical: str  # Exact desired spelling (e.g. "라이엇 게임즈")
    aliases: List[str]  # Known misrecognitions (e.g. ["라이어 게임즈", "라이어게임즈"])
    note: str = ""
    updated_at: float = 0.0


def _strip_punct(s: str) -> str:
    return re.sub(r"^[\s.,!?\"'()\[\]•·\-:]+|[\s.,!?\"'()\[\]•·\-:]+$", "", s or "").strip()


_KO_PARTICLES = (
    "에서는", "에서도", "으로는", "으로도", "에게는", "에게도", "까지는", "부터는",
    "에서", "으로", "에게", "한테", "부터", "까지", "처럼", "보다", "하고", "이며", "이라",
    "은", "는", "이", "가", "을", "를", "의", "에", "와", "과", "로", "도", "만",
)

_PREFIX_DELIM_RE = re.compile(r"^(.{1,16}?[:\-·•—–]\s+)(.+)$")


def _strip_shared_ko_particle(a: str, b: str) -> Tuple[str, str]:
    """If both wrong/right spans end with the exact same Korean particle, strip it to isolate the stem."""
    for p in _KO_PARTICLES:
        if a.endswith(p) and b.endswith(p) and len(a) - len(p) >= 2 and len(b) - len(p) >= 2:
            return a[: -len(p)].strip(), b[: -len(p)].strip()
    return a, b


_KO_VERB_ENDINGS = ("요", "다", "니다", "까요", "세요", "했어", "한다", "된다", "있다", "없다")


def extract_correction_pairs(old_text: str, new_text: str) -> List[Tuple[str, str]]:
    """Extract meaningful (wrong -> right) word/phrase replacement pairs from a user text edit."""
    old_clean = (old_text or "").strip()
    new_clean = (new_text or "").strip()
    if not old_clean or not new_clean or old_clean == new_clean:
        return []

    # Strip identical label prefix like "개발사: ", "1. ", "• " when present on both sides
    m_old = _PREFIX_DELIM_RE.match(old_clean)
    m_new = _PREFIX_DELIM_RE.match(new_clean)
    if m_old and m_new and m_old.group(1) == m_new.group(1):
        old_clean = m_old.group(2).strip()
        new_clean = m_new.group(2).strip()
        if not old_clean or not new_clean or old_clean == new_clean:
            return []

    old_words = old_clean.split()
    new_words = new_clean.split()

    # Short proper-noun phrase (1-2 words, e.g. "라이어 게임즈" -> "라이엇 게임즈", "오픈 에이아이" -> "OpenAI")
    has_verb_ending = old_clean.endswith(_KO_VERB_ENDINGS) or new_clean.endswith(_KO_VERB_ENDINGS)
    if (
        len(old_words) <= 2
        and len(new_words) <= 2
        and len(old_clean) <= 24
        and len(new_clean) <= 24
        and not has_verb_ending
    ):
        a = _strip_punct(old_clean)
        b = _strip_punct(new_clean)
        a, b = _strip_shared_ko_particle(a, b)
        if a and b and a != b:
            return [(a, b)]

    # Multi-word sentence edit: use word-level SequenceMatcher to isolate only the changed spans
    pairs: List[Tuple[str, str]] = []
    sm = difflib.SequenceMatcher(None, old_words, new_words)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "replace":
            wrong_span = _strip_punct(" ".join(old_words[i1:i2]))
            right_span = _strip_punct(" ".join(new_words[j1:j2]))
            wrong_span, right_span = _strip_shared_ko_particle(wrong_span, right_span)
            if (
                wrong_span
                and right_span
                and wrong_span != right_span
                and len(wrong_span) <= 32
                and len(right_span) <= 32
            ):
                pairs.append((wrong_span, right_span))
    return pairs


class GlossaryStore:
    """Thread-safe persistent glossary storing canonical proper nouns and their misrecognized aliases."""

    def __init__(self, storage_path: Path) -> None:
        self.storage_path = Path(storage_path)
        self._lock = threading.Lock()
        self.entries: List[GlossaryEntry] = []
        self.auto_learn: bool = True
        self._load()

    def _load(self) -> None:
        if not self.storage_path.exists():
            return
        try:
            data = json.loads(self.storage_path.read_text(encoding="utf-8"))
            self.auto_learn = bool(data.get("auto_learn", True))
            loaded: List[GlossaryEntry] = []
            for raw in data.get("entries", []):
                canon = str(raw.get("canonical") or "").strip()
                if not canon:
                    continue
                aliases = [str(a).strip() for a in raw.get("aliases", []) if str(a).strip() and str(a).strip() != canon]
                loaded.append(
                    GlossaryEntry(
                        id=str(raw.get("id") or f"term_{len(loaded)+1}"),
                        canonical=canon,
                        aliases=list(dict.fromkeys(aliases)),
                        note=str(raw.get("note") or "").strip(),
                        updated_at=float(raw.get("updated_at") or time.time()),
                    )
                )
            self.entries = loaded
            logger.info("Loaded %d glossary entries from %s", len(self.entries), self.storage_path)
        except Exception as exc:
            logger.warning("Failed to load glossary from %s: %s", self.storage_path, exc)

    def _save_locked(self) -> None:
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "auto_learn": self.auto_learn,
                "entries": [asdict(e) for e in self.entries],
            }
            self.storage_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("Failed to save glossary: %s", exc)

    def to_dict(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "auto_learn": self.auto_learn,
                "entries": [asdict(e) for e in self.entries],
            }

    def set_auto_learn(self, enabled: bool) -> Dict[str, Any]:
        with self._lock:
            self.auto_learn = bool(enabled)
            self._save_locked()
            return self.to_dict_unlocked()

    def to_dict_unlocked(self) -> Dict[str, Any]:
        return {
            "auto_learn": self.auto_learn,
            "entries": [asdict(e) for e in self.entries],
        }

    def upsert_term(
        self,
        canonical: str,
        aliases: Optional[List[str]] = None,
        note: str = "",
    ) -> Optional[GlossaryEntry]:
        canon = _strip_punct(canonical)
        if not canon:
            return None
        clean_aliases = []
        for a in (aliases or []):
            ca = _strip_punct(a)
            if ca and ca != canon and ca not in clean_aliases:
                clean_aliases.append(ca)

        with self._lock:
            # Merge into existing entry with same canonical spelling (case-insensitive)
            existing = next((e for e in self.entries if e.canonical.lower() == canon.lower()), None)
            if existing is not None:
                existing.canonical = canon
                for a in clean_aliases:
                    if a not in existing.aliases and a != canon:
                        existing.aliases.append(a)
                if note:
                    existing.note = note.strip()
                existing.updated_at = time.time()
                # Also remove this canonical if it was previously an alias of another entry
                for other in self.entries:
                    if other is not existing and canon in other.aliases:
                        other.aliases = [x for x in other.aliases if x != canon]
                self._save_locked()
                return existing

            entry = GlossaryEntry(
                id=f"term_{int(time.time() * 1000) % 1000000}_{len(self.entries) + 1}",
                canonical=canon,
                aliases=clean_aliases,
                note=note.strip(),
                updated_at=time.time(),
            )
            self.entries.insert(0, entry)
            self._save_locked()
            return entry

    def learn_from_edit(self, old_text: str, new_text: str, force: bool = False) -> List[Tuple[str, str]]:
        """Auto-extract and persist (wrong -> canonical) pairs when user fixes a misrecognition."""
        if not force and not self.auto_learn:
            return []
        pairs = extract_correction_pairs(old_text, new_text)
        learned: List[Tuple[str, str]] = []
        for wrong, right in pairs:
            entry = self.upsert_term(canonical=right, aliases=[wrong])
            if entry is not None:
                learned.append((wrong, right))
        return learned

    def apply_single_pair(self, text: str, wrong: str, right: str) -> str:
        """Replace one (wrong -> right) pair in text with Korean spacing tolerance."""
        if not text or not wrong or not right or wrong == right:
            return text
        if wrong in text:
            return text.replace(wrong, right)
        compact_parts = [re.escape(ch) for ch in re.sub(r"\s+", "", wrong)]
        if len(compact_parts) >= 2:
            pat = re.compile(r"\s*".join(compact_parts), re.IGNORECASE)
            return pat.sub(right, text)
        return text

    def delete_term(self, term_id: str) -> bool:
        with self._lock:
            before = len(self.entries)
            self.entries = [e for e in self.entries if e.id != term_id]
            if len(self.entries) != before:
                self._save_locked()
                return True
            return False

    def clear(self) -> None:
        with self._lock:
            self.entries.clear()
            self._save_locked()

    def apply_to_text(self, text: str) -> Tuple[str, List[Tuple[str, str]]]:
        """Deterministically replace any known misrecognized aliases in STT text.

        Uses whitespace-tolerant matching so Korean spacing variations
        (e.g. "라이어게임즈" vs "라이어 게임즈") are both corrected reliably.
        """
        if not text:
            return text, []
        with self._lock:
            pairs: List[Tuple[str, str]] = []
            for entry in self.entries:
                for alias in entry.aliases:
                    if alias and alias != entry.canonical:
                        pairs.append((alias, entry.canonical))

        if not pairs:
            return text, []

        # Longest aliases first so multi-word names match before substrings
        pairs.sort(key=lambda p: len(p[0]), reverse=True)
        out = text
        applied: List[Tuple[str, str]] = []

        for wrong, right in pairs:
            if wrong in out:
                out = out.replace(wrong, right)
                applied.append((wrong, right))
                continue
            # Whitespace-flexible regex for Korean spacing variations
            compact_parts = [re.escape(ch) for ch in re.sub(r"\s+", "", wrong)]
            if len(compact_parts) >= 2:
                pat = re.compile(r"\s*".join(compact_parts), re.IGNORECASE)
                new_out, n = pat.subn(right, out)
                if n > 0:
                    out = new_out
                    applied.append((wrong, right))

        return out, applied

    def build_prompt_context(self) -> str:
        """Render a compact `[USER_GLOSSARY]` directive injected into every CLI drawing turn."""
        with self._lock:
            if not self.entries:
                return ""
            lines = [
                "[USER_GLOSSARY — CRITICAL PROPER NOUNS & USER CORRECTIONS]",
                "Whenever spoken input contains any of these misrecognitions OR phonetically/contextually similar Korean/English variants, ALWAYS write and visualize the exact canonical spelling below:",
            ]
            for e in self.entries[:50]:
                if e.aliases:
                    alias_str = ", ".join(f'"{a}"' for a in e.aliases[:6])
                    note_str = f" ({e.note})" if e.note else ""
                    lines.append(f'  - {alias_str} => "{e.canonical}"{note_str}')
                else:
                    note_str = f" ({e.note})" if e.note else ""
                    lines.append(f'  - Canonical term: "{e.canonical}"{note_str}')
            return "\n".join(lines)
