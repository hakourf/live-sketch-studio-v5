"""Drawing command DSL normalization, NDJSON stream parsing, and live mutable canvas object state."""

from __future__ import annotations

import copy
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

DRAW_OPS = {
    "text",
    "highlight",
    "ellipse",
    "circle",
    "rect",
    "line",
    "arrow",
    "polyline",
    "polygon",
    "path",
    "section",
}

VALID_OPS = DRAW_OPS | {"scroll", "clear", "update", "delete"}

_OP_ALIASES = {
    "modify": "update",
    "edit": "update",
    "patch": "update",
    "move": "update",
    "remove": "delete",
    "erase": "delete",
}

_PATH_TOKEN_RE = re.compile(r"[A-Za-z]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_ID_SAFE_RE = re.compile(r"[^a-zA-Z0-9_\-가-힣]")


def _to_float(val: Any, default: float = 0.0) -> float:
    try:
        v = float(val)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _to_bool(val: Any, default: bool = False) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.strip().lower() in {"true", "1", "yes", "bold"}
    if isinstance(val, (int, float)):
        return bool(val)
    return default


def _normalize_id(raw_id: Any) -> Optional[str]:
    if raw_id is None:
        return None
    s = str(raw_id).strip()
    if not s:
        return None
    if s.startswith("#"):
        s = s[1:].strip()
    s = _ID_SAFE_RE.sub("_", s)[:48]
    return s or None


def _normalize_id_list(raw: Any) -> List[str]:
    out: List[str] = []
    if isinstance(raw, (list, tuple)):
        for item in raw:
            nid = _normalize_id(item)
            if nid:
                out.append(nid)
    elif raw is not None:
        nid = _normalize_id(raw)
        if nid:
            out.append(nid)
    return out


def _normalize_points(raw: Any) -> List[List[float]]:
    pts: List[List[float]] = []
    if not isinstance(raw, list):
        return pts
    for p in raw:
        if isinstance(p, (list, tuple)) and len(p) >= 2:
            pts.append([_to_float(p[0]), _to_float(p[1])])
        elif isinstance(p, dict) and "x" in p and "y" in p:
            pts.append([_to_float(p["x"]), _to_float(p["y"])])
    return pts


def _estimate_path_bbox(d: str) -> Optional[Tuple[float, float, float, float]]:
    """Approximate bounding box from numeric coordinates in an SVG path string."""
    tokens = _PATH_TOKEN_RE.findall(d or "")
    xs: List[float] = []
    ys: List[float] = []
    cmd = ""
    cx, cy = 0.0, 0.0
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.isalpha():
            cmd = tok
            i += 1
            if cmd in ("Z", "z"):
                continue
            continue
        if cmd in ("M", "L", "T"):
            if i + 1 < len(tokens):
                cx, cy = _to_float(tokens[i]), _to_float(tokens[i + 1])
                xs.append(cx)
                ys.append(cy)
                i += 2
            else:
                break
        elif cmd in ("m", "l", "t"):
            if i + 1 < len(tokens):
                cx += _to_float(tokens[i])
                cy += _to_float(tokens[i + 1])
                xs.append(cx)
                ys.append(cy)
                i += 2
            else:
                break
        elif cmd == "H":
            cx = _to_float(tokens[i])
            xs.append(cx)
            ys.append(cy)
            i += 1
        elif cmd == "h":
            cx += _to_float(tokens[i])
            xs.append(cx)
            ys.append(cy)
            i += 1
        elif cmd == "V":
            cy = _to_float(tokens[i])
            xs.append(cx)
            ys.append(cy)
            i += 1
        elif cmd == "v":
            cy += _to_float(tokens[i])
            xs.append(cx)
            ys.append(cy)
            i += 1
        elif cmd in ("Q", "S"):
            if i + 3 < len(tokens):
                x1, y1 = _to_float(tokens[i]), _to_float(tokens[i + 1])
                cx, cy = _to_float(tokens[i + 2]), _to_float(tokens[i + 3])
                xs.extend([x1, cx])
                ys.extend([y1, cy])
                i += 4
            else:
                break
        elif cmd in ("q", "s"):
            if i + 3 < len(tokens):
                x1, y1 = cx + _to_float(tokens[i]), cy + _to_float(tokens[i + 1])
                cx += _to_float(tokens[i + 2])
                cy += _to_float(tokens[i + 3])
                xs.extend([x1, cx])
                ys.extend([y1, cy])
                i += 4
            else:
                break
        elif cmd == "C":
            if i + 5 < len(tokens):
                xs.extend([_to_float(tokens[i]), _to_float(tokens[i + 2]), _to_float(tokens[i + 4])])
                ys.extend([_to_float(tokens[i + 1]), _to_float(tokens[i + 3]), _to_float(tokens[i + 5])])
                cx, cy = _to_float(tokens[i + 4]), _to_float(tokens[i + 5])
                i += 6
            else:
                break
        elif cmd == "c":
            if i + 5 < len(tokens):
                x1, y1 = cx + _to_float(tokens[i]), cy + _to_float(tokens[i + 1])
                x2, y2 = cx + _to_float(tokens[i + 2]), cy + _to_float(tokens[i + 3])
                cx += _to_float(tokens[i + 4])
                cy += _to_float(tokens[i + 5])
                xs.extend([x1, x2, cx])
                ys.extend([y1, y2, cy])
                i += 6
            else:
                break
        elif cmd == "A":
            if i + 6 < len(tokens):
                cx, cy = _to_float(tokens[i + 5]), _to_float(tokens[i + 6])
                xs.append(cx)
                ys.append(cy)
                i += 7
            else:
                break
        elif cmd == "a":
            if i + 6 < len(tokens):
                cx += _to_float(tokens[i + 5])
                cy += _to_float(tokens[i + 6])
                xs.append(cx)
                ys.append(cy)
                i += 7
            else:
                break
        else:
            i += 1
    if not xs or not ys:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _transform_path_d(
    d: str,
    dx: float = 0.0,
    dy: float = 0.0,
    scale: float = 1.0,
    ox: float = 0.0,
    oy: float = 0.0,
) -> str:
    """Translate and/or scale an SVG path string around (ox, oy)."""
    if dx == 0.0 and dy == 0.0 and scale == 1.0:
        return d

    def tx(x: float) -> str:
        return f"{ox + (x - ox) * scale + dx:.1f}"

    def ty(y: float) -> str:
        return f"{oy + (y - oy) * scale + dy:.1f}"

    def ts(v: float) -> str:
        return f"{v * scale:.1f}"

    tokens = _PATH_TOKEN_RE.findall(d or "")
    out: List[str] = []
    cmd = ""
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.isalpha():
            cmd = tok
            out.append(cmd)
            i += 1
            continue
        if cmd in ("M", "L", "T") and i + 1 < len(tokens):
            out.extend([tx(_to_float(tokens[i])), ty(_to_float(tokens[i + 1]))])
            i += 2
        elif cmd in ("m", "l", "t") and i + 1 < len(tokens):
            out.extend([ts(_to_float(tokens[i])), ts(_to_float(tokens[i + 1]))])
            i += 2
        elif cmd == "H":
            out.append(tx(_to_float(tokens[i])))
            i += 1
        elif cmd == "h":
            out.append(ts(_to_float(tokens[i])))
            i += 1
        elif cmd == "V":
            out.append(ty(_to_float(tokens[i])))
            i += 1
        elif cmd == "v":
            out.append(ts(_to_float(tokens[i])))
            i += 1
        elif cmd in ("Q", "S") and i + 3 < len(tokens):
            out.extend(
                [
                    tx(_to_float(tokens[i])),
                    ty(_to_float(tokens[i + 1])),
                    tx(_to_float(tokens[i + 2])),
                    ty(_to_float(tokens[i + 3])),
                ]
            )
            i += 4
        elif cmd in ("q", "s") and i + 3 < len(tokens):
            out.extend([ts(_to_float(tokens[i + k])) for k in range(4)])
            i += 4
        elif cmd == "C" and i + 5 < len(tokens):
            out.extend(
                [
                    tx(_to_float(tokens[i])),
                    ty(_to_float(tokens[i + 1])),
                    tx(_to_float(tokens[i + 2])),
                    ty(_to_float(tokens[i + 3])),
                    tx(_to_float(tokens[i + 4])),
                    ty(_to_float(tokens[i + 5])),
                ]
            )
            i += 6
        elif cmd == "c" and i + 5 < len(tokens):
            out.extend([ts(_to_float(tokens[i + k])) for k in range(6)])
            i += 6
        elif cmd == "A" and i + 6 < len(tokens):
            out.extend(
                [
                    ts(_to_float(tokens[i])),
                    ts(_to_float(tokens[i + 1])),
                    tokens[i + 2],
                    tokens[i + 3],
                    tokens[i + 4],
                    tx(_to_float(tokens[i + 5])),
                    ty(_to_float(tokens[i + 6])),
                ]
            )
            i += 7
        elif cmd == "a" and i + 6 < len(tokens):
            out.extend(
                [
                    ts(_to_float(tokens[i])),
                    ts(_to_float(tokens[i + 1])),
                    tokens[i + 2],
                    tokens[i + 3],
                    tokens[i + 4],
                    ts(_to_float(tokens[i + 5])),
                    ts(_to_float(tokens[i + 6])),
                ]
            )
            i += 7
        else:
            out.append(tok)
            i += 1
    return " ".join(out)


def _attach_meta(result: Dict[str, Any], raw: Dict[str, Any]) -> Dict[str, Any]:
    oid = _normalize_id(raw.get("id"))
    if oid:
        result["id"] = oid
    grp = _normalize_id(raw.get("group") or raw.get("groupId"))
    if grp:
        result["group"] = grp
    return result


def normalize_op(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Normalize a raw LLM drawing op dict into a canonical drawing command."""
    if not isinstance(raw, dict):
        return None
    op = str(raw.get("op") or raw.get("type") or "").strip().lower()
    op = _OP_ALIASES.get(op, op)
    if op not in VALID_OPS:
        return None

    if op == "clear":
        return {"op": "clear"}

    if op == "scroll":
        return {"op": "scroll", "y": max(0.0, _to_float(raw.get("y", 0.0)))}

    if op == "delete":
        ids = _normalize_id_list(
            raw.get("ids") or raw.get("targets") or raw.get("id") or raw.get("target") or raw.get("targetId")
        )
        group = _normalize_id(raw.get("group") or raw.get("groupId"))
        last_n = int(max(0, _to_float(raw.get("last", 0), 0)))
        if not ids and not group and last_n <= 0:
            return None
        res: Dict[str, Any] = {"op": "delete"}
        if ids:
            res["ids"] = ids
            if len(ids) == 1:
                res["id"] = ids[0]
        if group:
            res["group"] = group
        if last_n > 0:
            res["last"] = last_n
        return res

    if op == "update":
        ids = _normalize_id_list(
            raw.get("ids") or raw.get("targets") or raw.get("id") or raw.get("target") or raw.get("targetId")
        )
        group = _normalize_id(raw.get("group") or raw.get("groupId"))
        if not ids and not group:
            return None
        # Accept either nested `patch` / `changes` / `props` or flat keys on the op itself
        patch: Dict[str, Any] = {}
        nested = raw.get("patch") or raw.get("changes") or raw.get("props")
        if isinstance(nested, dict):
            patch.update(nested)
        meta_keys = {"op", "type", "id", "ids", "target", "targets", "targetId", "group", "groupId", "patch", "changes", "props"}
        for k, v in raw.items():
            if k not in meta_keys and v is not None:
                patch[k] = v
        if not patch:
            return None
        res = {"op": "update", "patch": patch}
        if ids:
            res["ids"] = ids
            if len(ids) == 1:
                res["id"] = ids[0]
        if group:
            res["group"] = group
        return res

    stroke = raw.get("stroke") or raw.get("strokeColor") or raw.get("color") or "#18181b"
    stroke_width = _to_float(
        raw.get("strokeWidth", raw.get("width", raw.get("lineWidth", 2.8))), 2.8
    )
    fill = raw.get("fill") or raw.get("fillColor") or "none"
    opacity = max(0.05, min(1.0, _to_float(raw.get("opacity", 1.0), 1.0)))
    duration = _to_float(raw.get("duration", 0.0), 0.0)
    label = str(raw.get("label") or "").strip()

    if op == "section":
        return _attach_meta(
            {
                "op": "section",
                "y": _to_float(raw.get("y", 80.0)),
                "title": str(raw.get("title") or raw.get("text") or "").strip(),
                "subtitle": str(raw.get("subtitle") or "").strip(),
                "color": str(raw.get("color") or raw.get("stroke") or "#18181b"),
                "accent": str(raw.get("accent") or "#2563eb"),
            },
            raw,
        )

    if op == "text":
        text = str(raw.get("text") or "").strip()
        if not text:
            return None
        size = max(12.0, min(96.0, _to_float(raw.get("size", raw.get("fontSize", 26.0)), 26.0)))
        bold = _to_bool(raw.get("bold"), False) or str(raw.get("fontWeight", "")).lower() in {
            "bold",
            "700",
            "800",
            "900",
        }
        align = str(raw.get("align") or raw.get("textAlign") or "left").lower()
        if align not in {"left", "center", "right"}:
            align = "left"
        valign = str(raw.get("valign") or raw.get("verticalAlign") or raw.get("baseline") or "").lower()
        if valign not in {"top", "middle", "baseline", "bottom"}:
            valign = ""
        res = {
            "op": "text",
            "x": _to_float(raw.get("x", 80.0)),
            "y": _to_float(raw.get("y", 80.0)),
            "text": text,
            "size": size,
            "color": str(raw.get("color") or raw.get("fill") or "#18181b"),
            "bold": bold,
            "align": align,
            "opacity": opacity,
        }
        if valign:
            res["valign"] = valign
        if raw.get("highlight"):
            res["highlight"] = str(raw.get("highlight"))
            res["highlightOpacity"] = max(0.15, min(0.75, _to_float(raw.get("highlightOpacity", 0.42), 0.42)))
        if raw.get("maxWidth") is not None:
            res["maxWidth"] = max(80.0, _to_float(raw.get("maxWidth"), 620.0))
        if duration > 0:
            res["duration"] = duration
        return _attach_meta(res, raw)

    if op == "highlight":
        w = max(10.0, _to_float(raw.get("w", raw.get("width", 180.0)), 180.0))
        h = max(8.0, _to_float(raw.get("h", raw.get("height", 34.0)), 34.0))
        return _attach_meta(
            {
                "op": "highlight",
                "x": _to_float(raw.get("x", 80.0)),
                "y": _to_float(raw.get("y", 80.0)),
                "w": w,
                "h": h,
                "color": str(raw.get("color") or raw.get("fill") or "#fde047"),
                "opacity": max(0.15, min(0.7, _to_float(raw.get("opacity", 0.38), 0.38))),
            },
            raw,
        )

    inline_text = str(raw.get("text") or "").strip()
    inline_text_props: Dict[str, Any] = {}
    if inline_text:
        inline_text_props["text"] = inline_text
        if raw.get("textColor"):
            inline_text_props["textColor"] = str(raw.get("textColor"))
        if raw.get("textSize") is not None:
            inline_text_props["textSize"] = max(12.0, min(64.0, _to_float(raw.get("textSize"), 20.0)))
        if raw.get("bold") is not None:
            inline_text_props["bold"] = _to_bool(raw.get("bold"), False)

    if op == "ellipse":
        return _attach_meta(
            {
                "op": "ellipse",
                "cx": _to_float(raw.get("cx", raw.get("x", 400.0))),
                "cy": _to_float(raw.get("cy", raw.get("y", 200.0))),
                "rx": max(2.0, _to_float(raw.get("rx", raw.get("r", 50.0)), 50.0)),
                "ry": max(2.0, _to_float(raw.get("ry", raw.get("r", 35.0)), 35.0)),
                "rotation": _to_float(raw.get("rotation", 0.0)),
                "stroke": str(stroke),
                "strokeWidth": stroke_width,
                "fill": str(fill),
                "opacity": opacity,
                "label": label or inline_text,
                **inline_text_props,
                **({"duration": duration} if duration > 0 else {}),
            },
            raw,
        )

    if op == "circle":
        r = max(2.0, _to_float(raw.get("r", raw.get("radius", 40.0)), 40.0))
        return _attach_meta(
            {
                "op": "circle",
                "cx": _to_float(raw.get("cx", raw.get("x", 400.0))),
                "cy": _to_float(raw.get("cy", raw.get("y", 200.0))),
                "r": r,
                "stroke": str(stroke),
                "strokeWidth": stroke_width,
                "fill": str(fill),
                "opacity": opacity,
                "label": label or inline_text,
                **inline_text_props,
                **({"duration": duration} if duration > 0 else {}),
            },
            raw,
        )

    if op == "rect":
        w = max(4.0, _to_float(raw.get("w", raw.get("width", 160.0)), 160.0))
        h = max(4.0, _to_float(raw.get("h", raw.get("height", 90.0)), 90.0))
        return _attach_meta(
            {
                "op": "rect",
                "x": _to_float(raw.get("x", 100.0)),
                "y": _to_float(raw.get("y", 100.0)),
                "w": w,
                "h": h,
                "radius": max(0.0, _to_float(raw.get("radius", raw.get("rx", 8.0)), 8.0)),
                "stroke": str(stroke),
                "strokeWidth": stroke_width,
                "fill": str(fill),
                "opacity": opacity,
                "dashed": _to_bool(raw.get("dashed"), False),
                "label": label or inline_text,
                **inline_text_props,
                **({"duration": duration} if duration > 0 else {}),
            },
            raw,
        )

    if op in ("line", "arrow"):
        cp_props: Dict[str, Any] = {}
        if raw.get("cpx") is not None and raw.get("cpy") is not None:
            cp_props["cpx"] = _to_float(raw.get("cpx"))
            cp_props["cpy"] = _to_float(raw.get("cpy"))
        return _attach_meta(
            {
                "op": op,
                "x1": _to_float(raw.get("x1", 100.0)),
                "y1": _to_float(raw.get("y1", 100.0)),
                "x2": _to_float(raw.get("x2", 260.0)),
                "y2": _to_float(raw.get("y2", 100.0)),
                "curve": _to_float(raw.get("curve", 0.0)),
                "stroke": str(stroke),
                "strokeWidth": stroke_width,
                "dashed": _to_bool(raw.get("dashed"), False),
                "opacity": opacity,
                "label": label or inline_text,
                **cp_props,
                **inline_text_props,
                **({"duration": duration} if duration > 0 else {}),
            },
            raw,
        )

    if op in ("polyline", "polygon"):
        pts = _normalize_points(raw.get("points"))
        if len(pts) < 2:
            return None
        return _attach_meta(
            {
                "op": "polyline",
                "points": pts,
                "closed": op == "polygon" or _to_bool(raw.get("closed"), False),
                "stroke": str(stroke),
                "strokeWidth": stroke_width,
                "fill": str(fill),
                "opacity": opacity,
                "label": label,
                **({"freehand": True} if _to_bool(raw.get("freehand"), False) else {}),
                **({"duration": duration} if duration > 0 else {}),
            },
            raw,
        )

    if op == "path":
        d = str(raw.get("d") or "").strip()
        if not d:
            return None
        return _attach_meta(
            {
                "op": "path",
                "d": d,
                "stroke": str(stroke),
                "strokeWidth": stroke_width,
                "fill": str(fill),
                "opacity": opacity,
                "label": label,
                **({"freehand": True} if _to_bool(raw.get("freehand"), False) else {}),
                **({"duration": duration} if duration > 0 else {}),
            },
            raw,
        )

    return None


def compute_op_bbox(op: Dict[str, Any]) -> Optional[Tuple[float, float, float, float]]:
    """Return (min_x, min_y, max_x, max_y) for an already-normalized op."""
    kind = op.get("op")
    if kind == "text":
        x, y, size = op["x"], op["y"], op["size"]
        max_w = op.get("maxWidth") or 720.0
        lines = op["text"].split("\n")
        est_w = min(max_w, max((len(line) * size * 0.85 for line in lines), default=size * 2))
        est_lines = sum(max(1, math.ceil((len(line) * size * 0.85) / max_w)) for line in lines)
        est_h = est_lines * size * 1.38
        valign = op.get("valign") or "top"
        if valign == "middle":
            y1 = y - est_h / 2
        elif valign == "baseline":
            y1 = y - size * 0.88
        elif valign == "bottom":
            y1 = y - est_h
        else:
            y1 = y
        if op.get("align") == "center":
            return (x - est_w / 2, y1, x + est_w / 2, y1 + est_h)
        if op.get("align") == "right":
            return (x - est_w, y1, x, y1 + est_h)
        return (x, y1, x + est_w, y1 + est_h)
    if kind == "section":
        y = op["y"]
        return (60.0, y, 1340.0, y + (82.0 if op.get("subtitle") else 54.0))
    if kind in ("highlight", "rect"):
        return (op["x"], op["y"], op["x"] + op["w"], op["y"] + op["h"])
    if kind == "ellipse":
        return (op["cx"] - op["rx"], op["cy"] - op["ry"], op["cx"] + op["rx"], op["cy"] + op["ry"])
    if kind == "circle":
        return (op["cx"] - op["r"], op["cy"] - op["r"], op["cx"] + op["r"], op["cy"] + op["r"])
    if kind in ("line", "arrow"):
        x1, y1, x2, y2 = op["x1"], op["y1"], op["x2"], op["y2"]
        xs = [x1, x2]
        ys = [y1, y2]
        if op.get("cpx") is not None and op.get("cpy") is not None:
            cpx, cpy = op["cpx"], op["cpy"]
            xs.append(0.25 * x1 + 0.5 * cpx + 0.25 * x2)
            ys.append(0.25 * y1 + 0.5 * cpy + 0.25 * y2)
        elif op.get("curve"):
            dx, dy = x2 - x1, y2 - y1
            dist = math.hypot(dx, dy) or 1.0
            cpx = (x1 + x2) / 2.0 + (-dy / dist) * op["curve"]
            cpy = (y1 + y2) / 2.0 + (dx / dist) * op["curve"]
            xs.append(0.25 * x1 + 0.5 * cpx + 0.25 * x2)
            ys.append(0.25 * y1 + 0.5 * cpy + 0.25 * y2)
        return (min(xs), min(ys), max(xs), max(ys))
    if kind == "polyline":
        xs = [p[0] for p in op["points"]]
        ys = [p[1] for p in op["points"]]
        return (min(xs), min(ys), max(xs), max(ys))
    if kind == "path":
        return _estimate_path_bbox(op["d"])
    return None


def apply_patch_to_op(
    existing: Dict[str, Any],
    patch: Dict[str, Any],
    group_origin: Optional[Tuple[float, float]] = None,
) -> Dict[str, Any]:
    """Return a mutated copy of an existing drawable op after applying property patches and dx/dy/scale."""
    updated = copy.deepcopy(existing)
    kind = updated["op"]

    # 1. Direct property updates (with common alias tolerance)
    if "color" in patch:
        col = str(patch["color"])
        if kind in ("text", "section", "highlight"):
            updated["color"] = col
        else:
            updated["stroke"] = col
    if "stroke" in patch or "strokeColor" in patch:
        val = str(patch.get("stroke", patch.get("strokeColor")))
        if kind == "text":
            updated["color"] = val
        else:
            updated["stroke"] = val
    if "fill" in patch or "fillColor" in patch:
        updated["fill"] = str(patch.get("fill", patch.get("fillColor")))
    if "strokeWidth" in patch or "lineWidth" in patch:
        updated["strokeWidth"] = max(0.5, _to_float(patch.get("strokeWidth", patch.get("lineWidth")), 2.8))
    if "opacity" in patch:
        updated["opacity"] = max(0.05, min(1.0, _to_float(patch["opacity"], 1.0)))
    if "dashed" in patch:
        updated["dashed"] = _to_bool(patch["dashed"], False)
    if "accent" in patch and kind == "section":
        updated["accent"] = str(patch["accent"])
    if "title" in patch and kind == "section":
        updated["title"] = str(patch["title"]).strip()
    if "subtitle" in patch and kind == "section":
        updated["subtitle"] = str(patch["subtitle"]).strip()
    if "text" in patch:
        txt = str(patch["text"]).strip()
        if kind == "section":
            updated["title"] = txt
        else:
            updated["text"] = txt
            if kind in ("rect", "circle", "ellipse", "arrow", "line"):
                updated["label"] = txt
    if "label" in patch:
        updated["label"] = str(patch["label"]).strip()
    if "textColor" in patch:
        updated["textColor"] = str(patch["textColor"])
    if "textSize" in patch:
        updated["textSize"] = max(12.0, min(64.0, _to_float(patch["textSize"], 20.0)))
    if "size" in patch or "fontSize" in patch:
        sz = max(12.0, min(96.0, _to_float(patch.get("size", patch.get("fontSize")), 26.0)))
        if kind == "text":
            updated["size"] = sz
        else:
            updated["textSize"] = sz
    if "bold" in patch:
        updated["bold"] = _to_bool(patch["bold"], False)
    if "align" in patch and str(patch["align"]).lower() in {"left", "center", "right"}:
        updated["align"] = str(patch["align"]).lower()
    if "valign" in patch and str(patch["valign"]).lower() in {"top", "middle", "baseline", "bottom"}:
        updated["valign"] = str(patch["valign"]).lower()
    if "highlight" in patch:
        if patch["highlight"] in (None, "", "none", False):
            updated.pop("highlight", None)
        else:
            updated["highlight"] = str(patch["highlight"])
    if "highlightOpacity" in patch:
        updated["highlightOpacity"] = max(0.15, min(0.75, _to_float(patch["highlightOpacity"], 0.42)))
    if "maxWidth" in patch:
        updated["maxWidth"] = max(80.0, _to_float(patch["maxWidth"], 620.0))
    if "radius" in patch and kind == "rect":
        updated["radius"] = max(0.0, _to_float(patch["radius"], 8.0))
    if "rotation" in patch and kind == "ellipse":
        updated["rotation"] = _to_float(patch["rotation"], 0.0)
    if "curve" in patch and kind in ("line", "arrow"):
        updated["curve"] = _to_float(patch["curve"], 0.0)
    if kind in ("line", "arrow"):
        if "op" in patch and str(patch["op"]).lower() in ("line", "arrow"):
            updated["op"] = str(patch["op"]).lower()
            kind = updated["op"]
        if patch.get("straighten"):
            updated.pop("cpx", None)
            updated.pop("cpy", None)
            updated["curve"] = 0.0
        elif "cpx" in patch or "cpy" in patch:
            if patch.get("cpx") is None or patch.get("cpy") is None:
                updated.pop("cpx", None)
                updated.pop("cpy", None)
            else:
                updated["cpx"] = round(_to_float(patch["cpx"]), 1)
                updated["cpy"] = round(_to_float(patch["cpy"]), 1)
                updated["curve"] = 0.0
    if "d" in patch and kind == "path":
        updated["d"] = str(patch["d"]).strip()
    if "points" in patch and kind == "polyline":
        pts = _normalize_points(patch["points"])
        if len(pts) >= 2:
            updated["points"] = pts

    # Absolute geometry overrides
    for k in ("x", "y", "cx", "cy", "rx", "ry", "r", "w", "h", "x1", "y1", "x2", "y2"):
        if k in patch:
            val = _to_float(patch[k])
            if k in ("rx", "ry", "r"):
                val = max(2.0, val)
            elif k in ("w", "h"):
                val = max(4.0, val)
            if k == "x" and kind in ("circle", "ellipse") and "cx" not in patch:
                updated["cx"] = val
            elif k == "y" and kind in ("circle", "ellipse") and "cy" not in patch:
                updated["cy"] = val
            else:
                updated[k] = val

    # 2. Relative transforms (dx, dy, scale)
    dx = _to_float(patch.get("dx", 0.0), 0.0)
    dy = _to_float(patch.get("dy", 0.0), 0.0)
    scale = _to_float(patch.get("scale", 1.0), 1.0)
    if scale <= 0.05 or scale > 10.0:
        scale = 1.0

    if dx != 0.0 or dy != 0.0 or scale != 1.0:
        bbox = compute_op_bbox(updated)
        if "ox" in patch and "oy" in patch:
            ox, oy = _to_float(patch["ox"]), _to_float(patch["oy"])
        elif group_origin is not None:
            ox, oy = group_origin
        elif bbox is not None:
            ox, oy = (bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0
        else:
            ox, oy = 0.0, 0.0

        if kind == "section":
            updated["y"] = updated["y"] + dy
        elif kind == "text":
            updated["x"] = ox + (updated["x"] - ox) * scale + dx
            updated["y"] = oy + (updated["y"] - oy) * scale + dy
            if scale != 1.0:
                updated["size"] = max(12.0, min(96.0, round(updated["size"] * scale, 1)))
        elif kind in ("highlight", "rect"):
            cx = updated["x"] + updated["w"] / 2.0
            cy = updated["y"] + updated["h"] / 2.0
            ncx = ox + (cx - ox) * scale + dx
            ncy = oy + (cy - oy) * scale + dy
            nw = max(8.0, updated["w"] * scale)
            nh = max(8.0, updated["h"] * scale)
            updated["x"] = round(ncx - nw / 2.0, 1)
            updated["y"] = round(ncy - nh / 2.0, 1)
            updated["w"] = round(nw, 1)
            updated["h"] = round(nh, 1)
        elif kind == "circle":
            updated["cx"] = round(ox + (updated["cx"] - ox) * scale + dx, 1)
            updated["cy"] = round(oy + (updated["cy"] - oy) * scale + dy, 1)
            updated["r"] = max(2.0, round(updated["r"] * scale, 1))
        elif kind == "ellipse":
            updated["cx"] = round(ox + (updated["cx"] - ox) * scale + dx, 1)
            updated["cy"] = round(oy + (updated["cy"] - oy) * scale + dy, 1)
            updated["rx"] = max(2.0, round(updated["rx"] * scale, 1))
            updated["ry"] = max(2.0, round(updated["ry"] * scale, 1))
        elif kind in ("line", "arrow"):
            updated["x1"] = round(ox + (updated["x1"] - ox) * scale + dx, 1)
            updated["y1"] = round(oy + (updated["y1"] - oy) * scale + dy, 1)
            updated["x2"] = round(ox + (updated["x2"] - ox) * scale + dx, 1)
            updated["y2"] = round(oy + (updated["y2"] - oy) * scale + dy, 1)
            if updated.get("cpx") is not None and updated.get("cpy") is not None:
                updated["cpx"] = round(ox + (updated["cpx"] - ox) * scale + dx, 1)
                updated["cpy"] = round(oy + (updated["cpy"] - oy) * scale + dy, 1)
            if scale != 1.0 and updated.get("curve"):
                updated["curve"] = round(updated["curve"] * scale, 1)
        elif kind == "polyline":
            updated["points"] = [
                [round(ox + (px - ox) * scale + dx, 1), round(oy + (py - oy) * scale + dy, 1)]
                for px, py in updated["points"]
            ]
        elif kind == "path":
            updated["d"] = _transform_path_d(updated["d"], dx=dx, dy=dy, scale=scale, ox=ox, oy=oy)

    return updated


class NDJSONStreamParser:
    """Incrementally extracts complete JSON objects from streamed LLM text chunks."""

    def __init__(self) -> None:
        self._buf = ""

    def feed(self, chunk: str) -> List[Dict[str, Any]]:
        self._buf += chunk
        results: List[Dict[str, Any]] = []
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            parsed = self._try_parse_line(line)
            if parsed is not None:
                results.append(parsed)
        return results

    def flush(self) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        if self._buf.strip():
            for piece in self._buf.splitlines():
                parsed = self._try_parse_line(piece)
                if parsed is not None:
                    results.append(parsed)
        self._buf = ""
        return results

    @staticmethod
    def _try_parse_line(line: str) -> Optional[Dict[str, Any]]:
        s = line.strip()
        if not s or s.startswith("```"):
            return None
        if s.startswith("- "):
            s = s[2:].strip()
        if s.endswith(","):
            s = s[:-1].strip()
        if not s.startswith("{"):
            idx = s.find("{")
            if idx == -1:
                return None
            s = s[idx:]
        end_idx = s.rfind("}")
        if end_idx == -1:
            return None
        s = s[: end_idx + 1]
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            return None
        return normalize_op(obj)


@dataclass
class BoardElementSummary:
    id: str
    op: str
    desc: str
    bbox: Tuple[float, float, float, float]
    group: str = ""


def _describe_op(op: Dict[str, Any]) -> str:
    kind = op.get("op", "")
    if kind == "text":
        return str(op.get("text", ""))[:48]
    if kind == "section":
        return f"SECTION: {str(op.get('title', ''))[:40]}"
    if op.get("text"):
        return str(op["text"])[:44]
    if op.get("label"):
        return str(op["label"])[:44]
    return kind


@dataclass
class BoardState:
    """Live mutable whiteboard object ledger supporting stable IDs, groups, update, and delete."""

    canvas_width: int = 1400
    ops: List[Dict[str, Any]] = field(default_factory=list)
    summaries: List[BoardElementSummary] = field(default_factory=list)
    max_y: float = 40.0
    last_band_top: float = 60.0
    transcript_history: List[str] = field(default_factory=list)
    next_id: int = 1

    def reset(self) -> None:
        self.ops.clear()
        self.summaries.clear()
        self.max_y = 40.0
        self.last_band_top = 60.0
        self.transcript_history.clear()
        self.next_id = 1

    def _allocate_id(self, preferred: Optional[str] = None) -> str:
        if preferred:
            return preferred
        while True:
            cand = f"obj_{self.next_id}"
            self.next_id += 1
            if not any(o.get("id") == cand for o in self.ops):
                return cand

    def _find_matching_indices(
        self,
        ids: Optional[List[str]] = None,
        group: Optional[str] = None,
        last_n: int = 0,
    ) -> List[int]:
        if last_n > 0 and not ids and not group:
            start = max(0, len(self.ops) - last_n)
            return list(range(start, len(self.ops)))

        id_set = set(ids or [])
        # Also allow numeric shorthand ("3" -> matches "obj_3" or "3")
        expanded_ids = set(id_set)
        for tid in id_set:
            if tid.isdigit():
                expanded_ids.add(f"obj_{tid}")

        matched: List[int] = []
        for idx, obj in enumerate(self.ops):
            oid = str(obj.get("id") or "")
            ogrp = str(obj.get("group") or "")
            if oid in expanded_ids:
                matched.append(idx)
            elif group and ogrp == group:
                matched.append(idx)
            elif not group and oid and ogrp and ogrp in expanded_ids:
                # Allow targeting a group name via `id` / `target` as well
                matched.append(idx)
        return matched

    def _rebuild_summaries_and_bounds(self) -> None:
        self.summaries.clear()
        self.max_y = 40.0
        for obj in self.ops:
            bbox = compute_op_bbox(obj)
            if bbox is None:
                continue
            x1, y1, x2, y2 = bbox
            if y2 > self.max_y:
                self.max_y = y2
            if obj.get("op") == "section":
                self.last_band_top = y1
            self.summaries.append(
                BoardElementSummary(
                    id=str(obj.get("id") or ""),
                    op=str(obj.get("op") or ""),
                    desc=_describe_op(obj),
                    bbox=(round(x1), round(y1), round(x2), round(y2)),
                    group=str(obj.get("group") or ""),
                )
            )

    def record_op(self, op: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Apply a create, update, delete, scroll, or clear op and return the broadcast event op."""
        kind = op.get("op")

        if kind == "clear":
            self.reset()
            return {"op": "clear"}

        if kind == "scroll":
            return op

        if kind == "delete":
            indices = self._find_matching_indices(
                ids=op.get("ids"),
                group=op.get("group"),
                last_n=int(op.get("last", 0) or 0),
            )
            if not indices:
                return None
            deleted_ids: List[str] = []
            for idx in sorted(indices, reverse=True):
                removed = self.ops.pop(idx)
                deleted_ids.append(str(removed.get("id") or ""))
            deleted_ids.reverse()
            self._rebuild_summaries_and_bounds()
            return {
                "op": "delete",
                "ids": deleted_ids,
                "deleted_ids": deleted_ids,
                **({"group": op["group"]} if op.get("group") else {}),
            }

        if kind == "update":
            indices = self._find_matching_indices(ids=op.get("ids"), group=op.get("group"))
            if not indices:
                return None
            patch = op.get("patch") or {}

            # Compute shared group centroid if scaling/moving multiple objects together
            group_origin: Optional[Tuple[float, float]] = None
            if len(indices) > 1 and (patch.get("scale") is not None):
                bxs, bys = [], []
                for idx in indices:
                    bb = compute_op_bbox(self.ops[idx])
                    if bb:
                        bxs.extend([bb[0], bb[2]])
                        bys.extend([bb[1], bb[3]])
                if bxs and bys:
                    group_origin = ((min(bxs) + max(bxs)) / 2.0, (min(bys) + max(bys)) / 2.0)

            resolved_ops: List[Dict[str, Any]] = []
            updated_ids: List[str] = []
            for idx in indices:
                mutated = apply_patch_to_op(self.ops[idx], patch, group_origin=group_origin)
                self.ops[idx] = mutated
                resolved_ops.append(mutated)
                updated_ids.append(str(mutated.get("id") or ""))

            self._rebuild_summaries_and_bounds()
            return {
                "op": "update",
                "ids": updated_ids,
                "patch": patch,
                "resolved_ops": resolved_ops,
                **({"group": op["group"]} if op.get("group") else {}),
            }

        # Create op (or in-place replace if exact same id already exists on board!)
        op_copy = copy.deepcopy(op)
        req_id = _normalize_id(op_copy.get("id"))
        if req_id:
            for idx, existing in enumerate(self.ops):
                if existing.get("id") == req_id:
                    op_copy["id"] = req_id
                    self.ops[idx] = op_copy
                    self._rebuild_summaries_and_bounds()
                    return {
                        "op": "update",
                        "ids": [req_id],
                        "patch": op_copy,
                        "resolved_ops": [op_copy],
                    }

        op_copy["id"] = self._allocate_id(req_id)
        self.ops.append(op_copy)
        self._rebuild_summaries_and_bounds()
        return op_copy

    def list_object_summaries(self) -> List[Dict[str, Any]]:
        """Structured object metadata for the UI Object Inspector."""
        out = []
        for s in self.summaries:
            out.append(
                {
                    "id": s.id,
                    "group": s.group,
                    "op": s.op,
                    "desc": s.desc,
                    "bbox": list(s.bbox),
                }
            )
        return out

    def build_spatial_context(self) -> str:
        """Compact state prompt exposing every active object's id, group, bbox, and description."""
        next_y = int(max(70, self.max_y + 56))
        recent = self.summaries[-40:]
        lines = [
            f"[BOARD_STATE width={self.canvas_width} max_y={int(self.max_y)} suggested_next_band_y={next_y} active_objects={len(self.ops)}]"
        ]
        if recent:
            lines.append("Active objects (use these exact `id` or `group` values for `update` / `delete`):")
            for item in recent:
                grp_tag = f" group={item.group}" if item.group else ""
                lines.append(
                    f"  id={item.id}{grp_tag} {item.op} [{item.bbox[0]},{item.bbox[1]},{item.bbox[2]},{item.bbox[3]}] {item.desc}"
                )
        else:
            lines.append("Board is currently empty. Start cleanly near y=70.")
        return "\n".join(lines)
