/**
 * Real-time Infinite Whiteboard Stroke-by-Stroke Renderer
 * - Samples arbitrary SVG paths, ellipses, circles, rects, arrows, polylines into dense polylines
 * - Progressive animated drawing with organic hand-drawn jitter option and live pen nib cursor
 * - Smooth spring auto-scroll + manual pan/zoom + full infinite board PNG & SVG export
 */

(function () {
  const SVG_NS = "http://www.w3.org/2000/svg";
  const LOGICAL_WIDTH = 1400;

  function hashSeed(val) {
    const s = String(val ?? "1");
    let h = 2166136261 >>> 0;
    for (let i = 0; i < s.length; i++) {
      h ^= s.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return h >>> 0;
  }

  // Deterministic pseudo-random seeded per op so organic sketch jitter never flickers
  function mulberry32(seed) {
    let a = seed >>> 0;
    return function () {
      a |= 0;
      a = (a + 0x6d2b79f5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function sampleSvgPathD(d, step = 4.5) {
    const subpaths = [];
    try {
      const el = document.createElementNS(SVG_NS, "path");
      el.setAttribute("d", d);
      const total = el.getTotalLength();
      if (!isFinite(total) || total <= 0.1) return subpaths;

      // Split into subpaths on explicit M/m commands so disconnected strokes don't bridge
      const segments = d.match(/[Mm][^Mm]*/g) || [d];
      let offset = 0;
      for (const seg of segments) {
        const sub = document.createElementNS(SVG_NS, "path");
        sub.setAttribute("d", seg.trim());
        const len = sub.getTotalLength();
        if (!isFinite(len) || len <= 0.1) continue;
        const count = Math.max(4, Math.min(420, Math.ceil(len / step)));
        const pts = [];
        for (let i = 0; i <= count; i++) {
          const p = sub.getPointAtLength((len * i) / count);
          pts.push([p.x, p.y]);
        }
        subpaths.push(pts);
        offset += len;
      }
      if (subpaths.length === 0) {
        const count = Math.max(6, Math.min(480, Math.ceil(total / step)));
        const pts = [];
        for (let i = 0; i <= count; i++) {
          const p = el.getPointAtLength((total * i) / count);
          pts.push([p.x, p.y]);
        }
        subpaths.push(pts);
      }
    } catch {
      return [];
    }
    return subpaths;
  }

  function sampleEllipse(cx, cy, rx, ry, rotDeg = 0, segments = 68) {
    const rad = (rotDeg * Math.PI) / 180;
    const cosR = Math.cos(rad);
    const sinR = Math.sin(rad);
    const pts = [];
    for (let i = 0; i <= segments; i++) {
      const th = -Math.PI / 2 + (Math.PI * 2 * i) / segments;
      const lx = rx * Math.cos(th);
      const ly = ry * Math.sin(th);
      pts.push([cx + lx * cosR - ly * sinR, cy + lx * sinR + ly * cosR]);
    }
    return [pts];
  }

  function sampleRoundedRect(x, y, w, h, r = 8) {
    const rad = Math.min(r, w / 2, h / 2);
    const d = [
      `M ${x + rad} ${y}`,
      `L ${x + w - rad} ${y}`,
      rad > 0 ? `Q ${x + w} ${y} ${x + w} ${y + rad}` : "",
      `L ${x + w} ${y + h - rad}`,
      rad > 0 ? `Q ${x + w} ${y + h} ${x + w - rad} ${y + h}` : "",
      `L ${x + rad} ${y + h}`,
      rad > 0 ? `Q ${x} ${y + h} ${x} ${y + h - rad}` : "",
      `L ${x} ${y + rad}`,
      rad > 0 ? `Q ${x} ${y} ${x + rad} ${y}` : "",
      "Z",
    ]
      .filter(Boolean)
      .join(" ");
    return sampleSvgPathD(d, 5);
  }

  function getLineControlPoint(op) {
    const { x1, y1, x2, y2, curve = 0 } = op;
    if (typeof op.cpx === "number" && isFinite(op.cpx) && typeof op.cpy === "number" && isFinite(op.cpy)) {
      return [op.cpx, op.cpy];
    }
    const mx = (x1 + x2) / 2;
    const my = (y1 + y2) / 2;
    const dx = x2 - x1;
    const dy = y2 - y1;
    const dist = Math.hypot(dx, dy) || 1;
    const nx = -dy / dist;
    const ny = dx / dist;
    return [mx + nx * curve, my + ny * curve];
  }

  function getLineMidpointOnCurve(op) {
    const [cpx, cpy] = getLineControlPoint(op);
    return [
      0.25 * op.x1 + 0.5 * cpx + 0.25 * op.x2,
      0.25 * op.y1 + 0.5 * cpy + 0.25 * op.y2,
    ];
  }

  function isLineCurved(op) {
    if (!op || (op.op !== "line" && op.op !== "arrow")) return false;
    if (typeof op.cpx === "number" && isFinite(op.cpx) && typeof op.cpy === "number" && isFinite(op.cpy)) {
      const mx = (op.x1 + op.x2) / 2;
      const my = (op.y1 + op.y2) / 2;
      return Math.hypot(op.cpx - mx, op.cpy - my) > 3;
    }
    return Math.abs(op.curve || 0) > 3;
  }

  function simplifyPointsRDP(pts, eps = 2.0) {
    if (!pts || pts.length <= 2) return pts || [];
    const perpDist = (p, a, b) => {
      const dx = b[0] - a[0];
      const dy = b[1] - a[1];
      const lenSq = dx * dx + dy * dy;
      if (lenSq <= 0.0001) return Math.hypot(p[0] - a[0], p[1] - a[1]);
      const t = Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / lenSq));
      return Math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy));
    };
    const rdp = (arr, start, end, out) => {
      let maxD = 0;
      let maxIdx = start;
      for (let i = start + 1; i < end; i++) {
        const d = perpDist(arr[i], arr[start], arr[end]);
        if (d > maxD) {
          maxD = d;
          maxIdx = i;
        }
      }
      if (maxD > eps) {
        rdp(arr, start, maxIdx, out);
        rdp(arr, maxIdx, end, out);
      } else {
        out.push(arr[end]);
      }
    };
    const out = [pts[0]];
    rdp(pts, 0, pts.length - 1, out);
    return out;
  }

  function pointsToSmoothSvgPath(pts) {
    if (!pts || pts.length < 2) return "";
    const f = (v) => Number(v).toFixed(1);
    if (pts.length === 2) {
      return `M ${f(pts[0][0])} ${f(pts[0][1])} L ${f(pts[1][0])} ${f(pts[1][1])}`;
    }
    const segs = [`M ${f(pts[0][0])} ${f(pts[0][1])}`];
    for (let i = 1; i < pts.length - 1; i++) {
      const mx = (pts[i][0] + pts[i + 1][0]) / 2;
      const my = (pts[i][1] + pts[i + 1][1]) / 2;
      segs.push(`Q ${f(pts[i][0])} ${f(pts[i][1])} ${f(mx)} ${f(my)}`);
    }
    const last = pts[pts.length - 1];
    segs.push(`L ${f(last[0])} ${f(last[1])}`);
    return segs.join(" ");
  }

  function hexToSoftFill(hex) {
    const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec((hex || "").trim());
    if (!m) return "rgba(37, 99, 235, 0.12)";
    return `rgba(${parseInt(m[1], 16)}, ${parseInt(m[2], 16)}, ${parseInt(m[3], 16)}, 0.13)`;
  }

  function sampleLineOrArrow(op) {
    const { x1, y1, x2, y2 } = op;
    const dx = x2 - x1;
    const dy = y2 - y1;
    const dist = Math.hypot(dx, dy) || 1;
    const [cpx, cpy] = getLineControlPoint(op);

    const approxLen = Math.hypot(cpx - x1, cpy - y1) + Math.hypot(x2 - cpx, y2 - cpy);
    const steps = Math.max(10, Math.min(120, Math.ceil(Math.max(dist, approxLen) / 6)));
    const shaft = [];
    for (let i = 0; i <= steps; i++) {
      const t = i / steps;
      const omt = 1 - t;
      const px = omt * omt * x1 + 2 * omt * t * cpx + t * t * x2;
      const py = omt * omt * y1 + 2 * omt * t * cpy + t * t * y2;
      shaft.push([px, py]);
    }

    if (op.op !== "arrow") {
      return [shaft];
    }

    // Tangent at end of quadratic curve (fallback to chord if control point equals end)
    const tx = x2 - cpx;
    const ty = y2 - cpy;
    const ang = Math.hypot(tx, ty) > 0.5 ? Math.atan2(ty, tx) : Math.atan2(dy, dx);
    const headLen = Math.min(22, Math.max(12, Math.max(dist, approxLen * 0.7) * 0.15));
    const spread = 0.48;
    const pLeft = [x2 - headLen * Math.cos(ang - spread), y2 - headLen * Math.sin(ang - spread)];
    const pRight = [x2 - headLen * Math.cos(ang + spread), y2 - headLen * Math.sin(ang + spread)];
    return [shaft, [pLeft, [x2, y2], pRight]];
  }

  function samplePolyline(points, closed = false) {
    if (!points || points.length < 2) return [];
    const src = closed ? [...points, points[0]] : points;
    const dense = [src[0]];
    for (let i = 1; i < src.length; i++) {
      const a = src[i - 1];
      const b = src[i];
      const d = Math.hypot(b[0] - a[0], b[1] - a[1]);
      const n = Math.max(1, Math.ceil(d / 6));
      for (let k = 1; k <= n; k++) {
        const t = k / n;
        dense.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]);
      }
    }
    return [dense];
  }

  function applyOrganicJitter(subpaths, seed, amplitude = 1.15) {
    const rand = mulberry32(seed || 1);
    return subpaths.map((pts) => {
      if (pts.length <= 2) return pts;
      return pts.map(([x, y], idx) => {
        if (idx === 0 || idx === pts.length - 1) return [x, y];
        const wave = Math.sin(idx * 0.45 + rand() * 0.4) * amplitude;
        const jx = (rand() - 0.5) * amplitude * 1.1 + wave * 0.4;
        const jy = (rand() - 0.5) * amplitude * 1.1 - wave * 0.4;
        return [x + jx, y + jy];
      });
    });
  }

  function measureSubpaths(subpaths) {
    let total = 0;
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    const lengths = [];
    for (const pts of subpaths) {
      let len = 0;
      for (let i = 0; i < pts.length; i++) {
        const [x, y] = pts[i];
        if (x < minX) minX = x;
        if (y < minY) minY = y;
        if (x > maxX) maxX = x;
        if (y > maxY) maxY = y;
        if (i > 0) {
          len += Math.hypot(x - pts[i - 1][0], y - pts[i - 1][1]);
        }
      }
      lengths.push(len);
      total += len;
    }
    return { total, lengths, bbox: isFinite(minX) ? [minX, minY, maxX, maxY] : null };
  }

  function adaptColorForDark(color) {
    if (!color || color === "none") return color;
    const c = color.trim().toLowerCase();
    // Flip dark inks to chalk white on dark chalkboard theme
    if (["#000", "#000000", "#111", "#111111", "#111827", "#18181b", "#1e293b", "#222", "#222222", "#2d211c", "#334155", "#0f172a"].includes(c)) {
      return "#f1f5f9";
    }
    if (["#f1f5f9", "#eff6ff", "#fef2f2", "#fef3c7", "#e2e8f0", "#ffffff"].includes(c)) {
      return "rgba(255,255,255,0.09)";
    }
    return color;
  }

  class WhiteboardRenderer {
    constructor(canvas, callbacks = {}) {
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.callbacks = callbacks;

      this.items = []; // prepared drawable items
      this.rawOps = [];
      this.theme = "white"; // white | dot | dark
      this.sketchy = true;
      this.showPenTip = true;
      this.showObjectIds = false;
      this.highlightedObjectId = null;
      this.selectedId = null;
      this.selectedGroup = null;
      this.hoveredId = null;
      this.handFont = false;
      this.speed = 1.3;
      this.autoFollow = true;
      this._thinkingPreview = null;

      // Camera in logical board coordinates (top padding keeps content clear of floating top HUD)
      this.topSafePad = 160;
      this.zoom = 1.0;
      this.cameraX = 0;
      this.cameraY = -this.topSafePad;
      this.targetCameraY = -this.topSafePad;
      this.maxContentY = 200;

      // Manual whiteboard drawing tool state
      this.tool = "select"; // select | pen | line | curve | arrow | rect | ellipse | text
      this.drawColor = "#18181b";
      this.drawWidth = 3.2;
      this.drawFill = false;
      this.drawDashed = false;
      this._drawingDraft = null;
      this._curveEditPreview = null; // live preview while dragging line/curve/arrow control points

      // Direct mouse interaction state (pan / move / resize / curve_handle / draw)
      this._dragMode = null;
      this._dragState = null;
      this._previewTransform = null; // { ids: Set, dx, dy, scale, ox, oy, badge }
      this._instantUpdateTargets = new Set();
      this._spacePanning = false;
      this._lastFrameTs = performance.now();
      this._penState = null; // { x, y, color, active }

      this._initialized = false;
      this._resize();
      this._initialized = true;
      window.addEventListener("resize", () => this._resize());
      this._bindInteractions();
      this._loop = this._loop.bind(this);
      requestAnimationFrame(this._loop);
    }

    _resize() {
      const rect = this.canvas.parentElement.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      this.viewW = Math.max(320, rect.width);
      this.viewH = Math.max(240, rect.height);
      this.canvas.width = Math.floor(this.viewW * dpr);
      this.canvas.height = Math.floor(this.viewH * dpr);
      this.dpr = dpr;

      // Compute responsive base scale so 1400px logical board fits comfortably
      this.baseScale = Math.min(1.05, Math.max(0.55, (this.viewW - 40) / LOGICAL_WIDTH));
      if (this._initialized) {
        this.callbacks.onViewportChange?.();
      }
    }

    getViewportMetrics() {
      const scale = this.baseScale * this.zoom;
      const offsetX = (this.viewW - LOGICAL_WIDTH * scale) / 2 - this.cameraX * scale;
      const camY = this.cameraY;
      return { scale, offsetX, camY };
    }

    screenToBoard(clientX, clientY) {
      const rect = this.canvas.getBoundingClientRect();
      const sx = clientX - rect.left;
      const sy = clientY - rect.top;
      const { scale, offsetX, camY } = this.getViewportMetrics();
      return [(sx - offsetX) / scale, sy / scale + camY];
    }

    boardToScreen(wx, wy) {
      const { scale, offsetX, camY } = this.getViewportMetrics();
      return [offsetX + wx * scale, (wy - camY) * scale];
    }

    _distPointToSegment(px, py, ax, ay, bx, by) {
      const vx = bx - ax;
      const vy = by - ay;
      const lenSq = vx * vx + vy * vy;
      if (lenSq <= 0.0001) return Math.hypot(px - ax, py - ay);
      const t = Math.max(0, Math.min(1, ((px - ax) * vx + (py - ay) * vy) / lenSq));
      return Math.hypot(px - (ax + t * vx), py - (ay + t * vy));
    }

    _itemContainsPoint(item, wx, wy, scale) {
      if (!item || item.deleting || item.progress <= 0 || !item.bbox) return false;
      const op = item.op;
      const pad = Math.max(7, 9 / scale);

      if (op.op === "line" || op.op === "arrow") {
        const hitDist = Math.max(12, 14 / scale);
        const shaft = item.cleanSubpaths?.[0];
        if (shaft && shaft.length >= 2) {
          for (let i = 1; i < shaft.length; i++) {
            const d = this._distPointToSegment(wx, wy, shaft[i - 1][0], shaft[i - 1][1], shaft[i][0], shaft[i][1]);
            if (d <= hitDist) return true;
          }
        }
        if (item.innerText) {
          const it = item.innerText;
          if (
            wx >= it.cx - it.measuredW / 2 - 8 &&
            wx <= it.cx + it.measuredW / 2 + 8 &&
            wy >= it.topY - 6 &&
            wy <= it.topY + it.totalH + 6
          ) {
            return true;
          }
        }
        return false;
      }

      if (op.op === "circle") {
        return Math.hypot(wx - op.cx, wy - op.cy) <= op.r + pad;
      }

      if (op.op === "ellipse") {
        const rad = -((op.rotation || 0) * Math.PI) / 180;
        const dx = wx - op.cx;
        const dy = wy - op.cy;
        const lx = dx * Math.cos(rad) - dy * Math.sin(rad);
        const ly = dx * Math.sin(rad) + dy * Math.cos(rad);
        const rx = op.rx + pad;
        const ry = op.ry + pad;
        return (lx * lx) / (rx * rx) + (ly * ly) / (ry * ry) <= 1.0;
      }

      const [x1, y1, x2, y2] = item.bbox;
      return wx >= x1 - pad && wx <= x2 + pad && wy >= y1 - pad && wy <= y2 + pad;
    }

    _hitTestItem(wx, wy) {
      const { scale } = this.getViewportMetrics();
      // Pass 1: non-highlight items (topmost first) so text always beats background highlight
      for (let i = this.items.length - 1; i >= 0; i--) {
        const item = this.items[i];
        if (item.kind === "highlight") continue;
        if (this._itemContainsPoint(item, wx, wy, scale)) return item;
      }
      // Pass 2: highlight items
      for (let i = this.items.length - 1; i >= 0; i--) {
        const item = this.items[i];
        if (item.kind !== "highlight") continue;
        if (this._itemContainsPoint(item, wx, wy, scale)) return item;
      }
      return null;
    }

    getSelectedItems() {
      if (this.selectedGroup) {
        return this.items.filter((it) => !it.deleting && it.group === this.selectedGroup);
      }
      if (this.selectedId) {
        const found = this.items.find((it) => !it.deleting && it.id === this.selectedId);
        return found ? [found] : [];
      }
      return [];
    }

    setTool(tool) {
      const valid = ["select", "pen", "line", "curve", "arrow", "rect", "ellipse", "text"];
      if (!valid.includes(tool)) return;
      this.tool = tool;
      this._drawingDraft = null;
      if (tool === "pen" || tool === "text") {
        this.clearSelection();
      }
      this.canvas.style.cursor = tool === "select" ? "grab" : "crosshair";
      this.callbacks.onToolChange?.(tool);
    }

    getSingleSelectedLineItem() {
      const sel = this.getSelectedItems();
      if (sel.length === 1 && (sel[0].op.op === "line" || sel[0].op.op === "arrow")) {
        return sel[0];
      }
      return null;
    }

    getLineHandlePositions(item) {
      if (!item) return null;
      const op = this._curveEditPreview && this._curveEditPreview.id === item.id
        ? this._curveEditPreview
        : item.op;
      const mid = getLineMidpointOnCurve(op);
      const cp = getLineControlPoint(op);
      return {
        p1: [op.x1, op.y1],
        p2: [op.x2, op.y2],
        mid,
        cp,
        curved: isLineCurved(op),
      };
    }

    _hitTestLineHandle(wx, wy) {
      const lineItem = this.getSingleSelectedLineItem();
      if (!lineItem) return null;
      const { scale } = this.getViewportMetrics();
      const h = this.getLineHandlePositions(lineItem);
      const hitR = Math.max(11, 14 / scale);
      let best = null;
      let bestDist = hitR;
      // Check mid first on tie so bending short lines stays effortless
      for (const key of ["mid", "p1", "p2"]) {
        const d = Math.hypot(wx - h[key][0], wy - h[key][1]);
        if (d <= bestDist) {
          bestDist = d;
          best = key;
        }
      }
      return best;
    }

    canResizeSelection() {
      const sel = this.getSelectedItems();
      if (!sel.length) return false;
      if (sel.length === 1 && sel[0].kind === "section") return false;
      if (this.getSingleSelectedLineItem()) return false;
      return true;
    }

    getSelectionBBox(includePreview = true) {
      const sel = this.getSelectedItems();
      if (!sel.length) return null;
      if (includePreview && this._curveEditPreview && sel.length === 1 && sel[0].id === this._curveEditPreview.id) {
        const pv = this._curveEditPreview;
        const [mx, my] = getLineMidpointOnCurve(pv);
        return [
          Math.min(pv.x1, pv.x2, mx),
          Math.min(pv.y1, pv.y2, my),
          Math.max(pv.x1, pv.x2, mx),
          Math.max(pv.y1, pv.y2, my),
        ];
      }
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      for (const it of sel) {
        if (!it.bbox) continue;
        if (it.bbox[0] < minX) minX = it.bbox[0];
        if (it.bbox[1] < minY) minY = it.bbox[1];
        if (it.bbox[2] > maxX) maxX = it.bbox[2];
        if (it.bbox[3] > maxY) maxY = it.bbox[3];
      }
      if (!isFinite(minX)) return null;
      if (includePreview && this._previewTransform) {
        const pt = this._previewTransform;
        const tx = (v) => pt.ox + (v - pt.ox) * pt.scale + pt.dx;
        const ty = (v) => pt.oy + (v - pt.oy) * pt.scale + pt.dy;
        const nx1 = tx(minX);
        const ny1 = ty(minY);
        const nx2 = tx(maxX);
        const ny2 = ty(maxY);
        return [Math.min(nx1, nx2), Math.min(ny1, ny2), Math.max(nx1, nx2), Math.max(ny1, ny2)];
      }
      return [minX, minY, maxX, maxY];
    }

    _getHandlePositions(bbox, scale) {
      const pad = Math.min(10, Math.max(5, 7 / scale));
      const [x1, y1, x2, y2] = bbox;
      return {
        nw: [x1 - pad, y1 - pad],
        ne: [x2 + pad, y1 - pad],
        sw: [x1 - pad, y2 + pad],
        se: [x2 + pad, y2 + pad],
      };
    }

    _hitTestHandle(wx, wy) {
      if (!this.canResizeSelection()) return null;
      const bbox = this.getSelectionBBox(false);
      if (!bbox) return null;
      const { scale } = this.getViewportMetrics();
      const handles = this._getHandlePositions(bbox, scale);
      const hitR = Math.max(10, 13 / scale);
      for (const name of ["nw", "ne", "sw", "se"]) {
        const [hx, hy] = handles[name];
        if (Math.hypot(wx - hx, wy - hy) <= hitR) {
          return name;
        }
      }
      return null;
    }

    getSelectionInfo() {
      const items = this.getSelectedItems();
      if (!items.length) return null;
      const primary = items.find((i) => i.id === this.selectedId) || items[0];
      const bbox = this.getSelectionBBox(true);
      if (!bbox) return null;
      const [sx1, sy1] = this.boardToScreen(bbox[0], bbox[1]);
      const [sx2, sy2] = this.boardToScreen(bbox[2], bbox[3]);
      return {
        id: primary.id,
        group: primary.group || "",
        isGroup: !!this.selectedGroup,
        count: items.length,
        op: primary.op,
        bbox,
        screenRect: {
          left: sx1,
          top: sy1,
          right: sx2,
          bottom: sy2,
          width: Math.max(1, sx2 - sx1),
          height: Math.max(1, sy2 - sy1),
        },
      };
    }

    selectObject(id, selectGroup = false) {
      const item = this.items.find((it) => !it.deleting && it.id === String(id));
      if (!item) {
        this.clearSelection();
        return;
      }
      this.selectedId = item.id;
      this.selectedGroup = selectGroup && item.group ? item.group : null;
      this.highlightedObjectId = this.selectedGroup || this.selectedId;
      this.callbacks.onSelectionChange?.(this.getSelectionInfo());
    }

    toggleGroupSelection() {
      const primary = this.items.find((it) => !it.deleting && it.id === this.selectedId);
      if (!primary || !primary.group) return;
      this.selectedGroup = this.selectedGroup ? null : primary.group;
      this.highlightedObjectId = this.selectedGroup || this.selectedId;
      this.callbacks.onSelectionChange?.(this.getSelectionInfo());
    }

    clearSelection() {
      const had = !!(this.selectedId || this.selectedGroup);
      this.selectedId = null;
      this.selectedGroup = null;
      this.highlightedObjectId = null;
      if (had) {
        this.callbacks.onSelectionChange?.(null);
      }
    }

    _updateCursor(wx, wy) {
      if (this._dragMode === "pan" || this._dragMode === "move" || this._dragMode === "curve_handle") {
        this.canvas.style.cursor = "grabbing";
        return;
      }
      if (this._dragMode === "draw") {
        this.canvas.style.cursor = "crosshair";
        return;
      }
      if (this._dragMode === "resize") {
        const h = this._dragState?.handle;
        this.canvas.style.cursor = h === "nw" || h === "se" ? "nwse-resize" : "nesw-resize";
        return;
      }
      if (this._spacePanning) {
        this.canvas.style.cursor = "grab";
        return;
      }
      if (this.tool !== "pen" && this.tool !== "text") {
        const lineHandle = this._hitTestLineHandle(wx, wy);
        if (lineHandle) {
          this.hoveredId = null;
          this.canvas.style.cursor = "grab";
          return;
        }
        const handle = this._hitTestHandle(wx, wy);
        if (handle) {
          this.hoveredId = null;
          this.canvas.style.cursor = handle === "nw" || handle === "se" ? "nwse-resize" : "nesw-resize";
          return;
        }
      }
      if (this.tool !== "select") {
        this.hoveredId = null;
        this.canvas.style.cursor = this.tool === "text" ? "text" : "crosshair";
        return;
      }
      const hit = this._hitTestItem(wx, wy);
      this.hoveredId = hit ? hit.id : null;
      this.canvas.style.cursor = hit ? "move" : "grab";
    }

    _buildDraftOp(draft) {
      if (!draft) return null;
      const stroke = draft.color || "#18181b";
      const strokeWidth = draft.width || 3.2;
      const dashed = !!draft.dashed;

      if (draft.tool === "pen") {
        const simp = simplifyPointsRDP(draft.points, 1.8);
        if (simp.length < 2) return null;
        const d = pointsToSmoothSvgPath(simp);
        return {
          op: "path",
          d,
          stroke,
          strokeWidth,
          fill: "none",
          freehand: true,
          label: "자유 드로잉",
        };
      }

      const x1 = draft.x1, y1 = draft.y1;
      let x2 = draft.x2, y2 = draft.y2;

      if ((draft.tool === "line" || draft.tool === "arrow") && draft.shift) {
        const dx = x2 - x1;
        const dy = y2 - y1;
        const dist = Math.hypot(dx, dy);
        const snapAng = Math.round(Math.atan2(dy, dx) / (Math.PI / 12)) * (Math.PI / 12);
        x2 = x1 + Math.cos(snapAng) * dist;
        y2 = y1 + Math.sin(snapAng) * dist;
      }

      if ((draft.tool === "rect" || draft.tool === "ellipse") && draft.shift) {
        const dx = x2 - x1;
        const dy = y2 - y1;
        const side = Math.max(Math.abs(dx), Math.abs(dy));
        x2 = x1 + (dx >= 0 ? side : -side);
        y2 = y1 + (dy >= 0 ? side : -side);
      }

      const dist = Math.hypot(x2 - x1, y2 - y1);
      if (dist < 6) return null;

      if (draft.tool === "line") {
        return {
          op: "line",
          x1: Math.round(x1),
          y1: Math.round(y1),
          x2: Math.round(x2),
          y2: Math.round(y2),
          curve: 0,
          stroke,
          strokeWidth,
          dashed,
        };
      }

      if (draft.tool === "curve") {
        const mx = (x1 + x2) / 2;
        const my = (y1 + y2) / 2;
        const dx = x2 - x1;
        const dy = y2 - y1;
        const nx = -dy / (dist || 1);
        const ny = dx / (dist || 1);
        const arch = Math.max(44, Math.min(130, dist * 0.32));
        return {
          op: "line",
          x1: Math.round(x1),
          y1: Math.round(y1),
          x2: Math.round(x2),
          y2: Math.round(y2),
          cpx: Math.round(mx + nx * arch),
          cpy: Math.round(my + ny * arch),
          curve: 0,
          stroke,
          strokeWidth,
          dashed,
        };
      }

      if (draft.tool === "arrow") {
        return {
          op: "arrow",
          x1: Math.round(x1),
          y1: Math.round(y1),
          x2: Math.round(x2),
          y2: Math.round(y2),
          curve: 0,
          stroke,
          strokeWidth,
          dashed,
        };
      }

      const minX = Math.min(x1, x2);
      const minY = Math.min(y1, y2);
      const w = Math.max(8, Math.abs(x2 - x1));
      const h = Math.max(8, Math.abs(y2 - y1));
      const fill = draft.fill ? hexToSoftFill(stroke) : "none";

      if (draft.tool === "rect") {
        return {
          op: "rect",
          x: Math.round(minX),
          y: Math.round(minY),
          w: Math.round(w),
          h: Math.round(h),
          radius: 10,
          stroke,
          strokeWidth,
          fill,
          dashed,
        };
      }

      if (draft.tool === "ellipse") {
        const cx = Math.round(minX + w / 2);
        const cy = Math.round(minY + h / 2);
        if (draft.shift) {
          return {
            op: "circle",
            cx,
            cy,
            r: Math.max(4, Math.round(Math.max(w, h) / 2)),
            stroke,
            strokeWidth,
            fill,
          };
        }
        return {
          op: "ellipse",
          cx,
          cy,
          rx: Math.max(4, Math.round(w / 2)),
          ry: Math.max(4, Math.round(h / 2)),
          rotation: 0,
          stroke,
          strokeWidth,
          fill,
        };
      }
      return null;
    }

    _bindInteractions() {
      const el = this.canvas;

      window.addEventListener("keydown", (e) => {
        const inInput = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName);
        if (e.code === "Space" && !inInput) {
          this._spacePanning = true;
          if (!this._dragMode) el.style.cursor = "grab";
        }
      });
      window.addEventListener("keyup", (e) => {
        if (e.code === "Space") {
          this._spacePanning = false;
        }
      });

      el.addEventListener(
        "wheel",
        (e) => {
          e.preventDefault();
          if (e.ctrlKey || e.metaKey) {
            const factor = e.deltaY < 0 ? 1.08 : 0.92;
            this.zoom = Math.max(0.4, Math.min(2.6, this.zoom * factor));
            this.callbacks.onZoomChange?.(this.zoom);
          } else {
            this.setAutoFollow(false);
            const scale = this.baseScale * this.zoom;
            this.cameraY = Math.max(-this.topSafePad, this.cameraY + e.deltaY / scale);
            this.targetCameraY = this.cameraY;
            if (Math.abs(e.deltaX) > 0) {
              this.cameraX += e.deltaX / scale;
            }
          }
          this.callbacks.onViewportChange?.();
        },
        { passive: false }
      );

      el.addEventListener("pointerdown", (e) => {
        if (e.button !== 0 && e.button !== 1) return;
        const [wx, wy] = this.screenToBoard(e.clientX, e.clientY);

        // Middle mouse or Space+Drag always pans the canvas
        if (e.button === 1 || this._spacePanning) {
          this._dragMode = "pan";
          this._dragState = { x: e.clientX, y: e.clientY, camX: this.cameraX, camY: this.cameraY };
          el.setPointerCapture(e.pointerId);
          this._updateCursor(wx, wy);
          return;
        }

        // 1. Live handles of currently selected object work immediately (even while in arrow/curve/shape tool!)
        if (this.tool !== "pen" && this.tool !== "text") {
          const lineHandle = this._hitTestLineHandle(wx, wy);
          if (lineHandle) {
            const lineItem = this.getSingleSelectedLineItem();
            const op = lineItem.op;
            const [origCpx, origCpy] = getLineControlPoint(op);
            const wasCurved = isLineCurved(op);
            this._dragMode = "curve_handle";
            this._dragState = {
              id: lineItem.id,
              handle: lineHandle,
              origOp: { ...op },
              origCpx,
              origCpy,
              wasCurved,
              moved: false,
            };
            this._curveEditPreview = {
              id: lineItem.id,
              op: op.op,
              x1: op.x1,
              y1: op.y1,
              x2: op.x2,
              y2: op.y2,
              cpx: wasCurved ? origCpx : null,
              cpy: wasCurved ? origCpy : null,
              curve: 0,
              stroke: op.stroke,
              strokeWidth: op.strokeWidth,
              dashed: op.dashed,
              opacity: op.opacity,
              badge: lineHandle === "mid" ? "곡선 변형" : "끝점 이동",
            };
            el.setPointerCapture(e.pointerId);
            this._updateCursor(wx, wy);
            return;
          }

          const handle = this._hitTestHandle(wx, wy);
          if (handle) {
            const selItems = this.getSelectedItems();
            const bbox = this.getSelectionBBox(false);
            if (selItems.length && bbox) {
              const [x1, y1, x2, y2] = bbox;
              const anchorMap = { nw: [x2, y2], ne: [x1, y2], sw: [x2, y1], se: [x1, y1] };
              const handleCornerMap = { nw: [x1, y1], ne: [x2, y1], sw: [x1, y2], se: [x2, y2] };
              const [ax, ay] = anchorMap[handle];
              const [hx, hy] = handleCornerMap[handle];
              const v0x = hx - ax;
              const v0y = hy - ay;
              const origDiag = Math.max(12, Math.hypot(v0x, v0y));
              this._dragMode = "resize";
              this._dragState = {
                handle,
                ax,
                ay,
                v0x,
                v0y,
                origDiag,
                scale: 1,
                moved: false,
                ids: new Set(selItems.map((it) => it.id)),
                targetId: this.selectedId,
                targetGroup: this.selectedGroup,
              };
              el.setPointerCapture(e.pointerId);
              this._updateCursor(wx, wy);
              return;
            }
          }
        }

        // 2. Text placement tool
        if (this.tool === "text") {
          const [sx, sy] = this.boardToScreen(wx, wy);
          this.callbacks.onPlaceTextRequest?.({
            wx: Math.round(wx),
            wy: Math.round(wy),
            screenX: sx,
            screenY: sy,
            color: this.drawColor,
          });
          return;
        }

        // 3. Manual Drawing Tools (pen, line, curve, arrow, rect, ellipse)
        if (this.tool !== "select") {
          this.clearSelection();
          this._dragMode = "draw";
          this._drawingDraft = {
            tool: this.tool,
            x1: wx,
            y1: wy,
            x2: wx,
            y2: wy,
            shift: e.shiftKey,
            points: [[wx, wy]],
            color: this.drawColor,
            width: this.drawWidth,
            fill: this.drawFill,
            dashed: this.drawDashed,
          };
          this._dragState = { tool: this.tool };
          el.setPointerCapture(e.pointerId);
          this._updateCursor(wx, wy);
          return;
        }

        // 4. Select mode: check direct click on any canvas object -> select & begin drag-to-move
        const hit = this._hitTestItem(wx, wy);
        if (hit) {
          const keepGroup = !!(this.selectedGroup && hit.group && hit.group === this.selectedGroup);
          const wantGroup = keepGroup || (e.shiftKey && !!hit.group);
          this.selectedId = hit.id;
          this.selectedGroup = wantGroup ? hit.group : null;
          this.highlightedObjectId = this.selectedGroup || this.selectedId;
          const selItems = this.getSelectedItems();
          const isSingleSection = selItems.length === 1 && selItems[0].kind === "section";

          this._dragMode = "move";
          this._dragState = {
            startWx: wx,
            startWy: wy,
            dx: 0,
            dy: 0,
            moved: false,
            lockX: isSingleSection,
            ids: new Set(selItems.map((it) => it.id)),
            targetId: this.selectedId,
            targetGroup: this.selectedGroup,
          };
          el.setPointerCapture(e.pointerId);
          this.callbacks.onSelectionChange?.(this.getSelectionInfo());
          this._updateCursor(wx, wy);
          return;
        }

        // 5. Clicked empty canvas in Select mode -> clear selection & start panning
        this.clearSelection();
        this._dragMode = "pan";
        this._dragState = { x: e.clientX, y: e.clientY, camX: this.cameraX, camY: this.cameraY };
        el.setPointerCapture(e.pointerId);
        this._updateCursor(wx, wy);
      });

      el.addEventListener("pointermove", (e) => {
        const [wx, wy] = this.screenToBoard(e.clientX, e.clientY);
        if (!this._dragMode || !this._dragState) {
          this._updateCursor(wx, wy);
          return;
        }

        if (this._dragMode === "pan") {
          const scale = this.baseScale * this.zoom;
          const dx = (e.clientX - this._dragState.x) / scale;
          const dy = (e.clientY - this._dragState.y) / scale;
          if (Math.abs(dy) > 4 || Math.abs(dx) > 4) {
            this.setAutoFollow(false);
          }
          this.cameraX = this._dragState.camX - dx;
          this.cameraY = Math.max(-this.topSafePad, this._dragState.camY - dy);
          this.targetCameraY = this.cameraY;
          this.callbacks.onViewportChange?.();
          return;
        }

        if (this._dragMode === "draw" && this._drawingDraft) {
          const draft = this._drawingDraft;
          if (draft.tool === "pen") {
            const { scale } = this.getViewportMetrics();
            const last = draft.points[draft.points.length - 1];
            if (Math.hypot(wx - last[0], wy - last[1]) >= Math.max(2, 2.5 / scale)) {
              draft.points.push([wx, wy]);
            }
          } else {
            draft.x2 = wx;
            draft.y2 = wy;
            draft.shift = e.shiftKey;
          }
          return;
        }

        if (this._dragMode === "curve_handle" && this._curveEditPreview) {
          const st = this._dragState;
          const pv = this._curveEditPreview;
          st.moved = true;
          if (st.handle === "p1") {
            let nx1 = wx, ny1 = wy;
            if (e.shiftKey) {
              const dx = nx1 - pv.x2, dy = ny1 - pv.y2;
              const d = Math.hypot(dx, dy);
              const ang = Math.round(Math.atan2(dy, dx) / (Math.PI / 12)) * (Math.PI / 12);
              nx1 = pv.x2 + Math.cos(ang) * d;
              ny1 = pv.y2 + Math.sin(ang) * d;
            }
            const ddx = nx1 - st.origOp.x1;
            const ddy = ny1 - st.origOp.y1;
            pv.x1 = Math.round(nx1);
            pv.y1 = Math.round(ny1);
            if (st.wasCurved) {
              pv.cpx = Math.round(st.origCpx + ddx * 0.5);
              pv.cpy = Math.round(st.origCpy + ddy * 0.5);
            }
            pv.badge = "시작점 이동";
          } else if (st.handle === "p2") {
            let nx2 = wx, ny2 = wy;
            if (e.shiftKey) {
              const dx = nx2 - pv.x1, dy = ny2 - pv.y1;
              const d = Math.hypot(dx, dy);
              const ang = Math.round(Math.atan2(dy, dx) / (Math.PI / 12)) * (Math.PI / 12);
              nx2 = pv.x1 + Math.cos(ang) * d;
              ny2 = pv.y1 + Math.sin(ang) * d;
            }
            const ddx = nx2 - st.origOp.x2;
            const ddy = ny2 - st.origOp.y2;
            pv.x2 = Math.round(nx2);
            pv.y2 = Math.round(ny2);
            if (st.wasCurved) {
              pv.cpx = Math.round(st.origCpx + ddx * 0.5);
              pv.cpy = Math.round(st.origCpy + ddy * 0.5);
            }
            pv.badge = "끝점 이동";
          } else if (st.handle === "mid") {
            const mx = (pv.x1 + pv.x2) / 2;
            const my = (pv.y1 + pv.y2) / 2;
            if (Math.hypot(wx - mx, wy - my) < 10) {
              // Magnetic snap back to perfectly straight line
              pv.cpx = null;
              pv.cpy = null;
              pv.curve = 0;
              pv.badge = "직선 스냅";
            } else {
              // Set quadratic Bezier control point so curve passes EXACTLY through (wx, wy) at t=0.5!
              pv.cpx = Math.round(2 * wx - mx);
              pv.cpy = Math.round(2 * wy - my);
              pv.curve = 0;
              pv.badge = "곡선 변형";
            }
          }
          this.callbacks.onViewportChange?.();
          return;
        }

        if (this._dragMode === "move") {
          const dx = this._dragState.lockX ? 0 : wx - this._dragState.startWx;
          const dy = wy - this._dragState.startWy;
          if (Math.hypot(dx, dy) > 2.5) {
            this._dragState.moved = true;
          }
          if (this._dragState.moved) {
            this._dragState.dx = dx;
            this._dragState.dy = dy;
            this._previewTransform = {
              ids: this._dragState.ids,
              dx,
              dy,
              scale: 1,
              ox: 0,
              oy: 0,
              badge: `${dx >= 0 ? "+" : ""}${Math.round(dx)}, ${dy >= 0 ? "+" : ""}${Math.round(dy)}`,
            };
            this.callbacks.onViewportChange?.();
          }
          return;
        }

        if (this._dragMode === "resize") {
          const st = this._dragState;
          const v1x = wx - st.ax;
          const v1y = wy - st.ay;
          const proj = (v1x * st.v0x + v1y * st.v0y) / st.origDiag;
          const s = Math.max(0.25, Math.min(4.0, proj / st.origDiag));
          if (Math.abs(s - 1.0) > 0.01) {
            st.moved = true;
          }
          st.scale = s;
          this._previewTransform = {
            ids: st.ids,
            dx: 0,
            dy: 0,
            scale: s,
            ox: st.ax,
            oy: st.ay,
            badge: `${s.toFixed(2)}x`,
          };
          this.callbacks.onViewportChange?.();
        }
      });

      const finishPointer = (e) => {
        if (!this._dragMode || !this._dragState) return;
        const mode = this._dragMode;
        const st = this._dragState;
        const draft = this._drawingDraft;
        const curvePv = this._curveEditPreview;
        this._dragMode = null;
        this._dragState = null;
        this._previewTransform = null;
        this._drawingDraft = null;
        this._curveEditPreview = null;

        if (mode === "draw" && draft) {
          const op = this._buildDraftOp(draft);
          if (op) {
            const shouldSelect = draft.tool !== "pen";
            this.callbacks.onManualDraw?.({ op, select: shouldSelect });
          }
        } else if (mode === "curve_handle" && st.moved && curvePv) {
          this._instantUpdateTargets.add(st.id);
          const patch = {
            x1: curvePv.x1,
            y1: curvePv.y1,
            x2: curvePv.x2,
            y2: curvePv.y2,
            curve: 0,
          };
          if (curvePv.cpx !== null && curvePv.cpy !== null) {
            patch.cpx = curvePv.cpx;
            patch.cpy = curvePv.cpy;
          } else {
            patch.straighten = true;
          }
          this.callbacks.onDirectTransform?.({
            target: st.id,
            isGroup: false,
            patch,
          });
        } else if (mode === "move" && st.moved) {
          const rdx = Math.round(st.dx);
          const rdy = Math.round(st.dy);
          if (rdx !== 0 || rdy !== 0) {
            for (const tid of st.ids) this._instantUpdateTargets.add(tid);
            const isGroup = !!st.targetGroup;
            this.callbacks.onDirectTransform?.({
              target: isGroup ? st.targetGroup : st.targetId,
              isGroup,
              patch: { dx: rdx, dy: rdy },
            });
          }
        } else if (mode === "resize" && st.moved && Math.abs(st.scale - 1.0) > 0.015) {
          for (const tid of st.ids) this._instantUpdateTargets.add(tid);
          const isGroup = !!st.targetGroup;
          this.callbacks.onDirectTransform?.({
            target: isGroup ? st.targetGroup : st.targetId,
            isGroup,
            patch: {
              scale: Number(st.scale.toFixed(3)),
              ox: Number(st.ax.toFixed(1)),
              oy: Number(st.ay.toFixed(1)),
            },
          });
        }

        const [wx, wy] = this.screenToBoard(e.clientX, e.clientY);
        this._updateCursor(wx, wy);
        this.callbacks.onViewportChange?.();
      };

      el.addEventListener("pointerup", finishPointer);
      el.addEventListener("pointercancel", finishPointer);

      el.addEventListener("dblclick", (e) => {
        if (this.tool === "pen") return;
        const [wx, wy] = this.screenToBoard(e.clientX, e.clientY);
        const hit = this._hitTestItem(wx, wy);
        if (!hit) return;
        this.selectObject(hit.id, false);
        const info = this.getSelectionInfo();
        if (info) {
          this.callbacks.onInlineEditRequest?.(info);
        }
      });
    }

    setAutoFollow(flag) {
      if (this.autoFollow !== flag) {
        this.autoFollow = flag;
        this.callbacks.onAutoFollowChange?.(flag);
      }
      if (flag) {
        this.cameraX = 0;
        this._scrollToKeepVisible(this.maxContentY);
      }
    }

    resetZoom() {
      this.zoom = 1.0;
      this.cameraX = 0;
      this.callbacks.onZoomChange?.(1.0);
    }

    setTheme(theme) {
      this.theme = theme;
    }

    clear() {
      this.items = [];
      this.rawOps = [];
      this.selectedId = null;
      this.selectedGroup = null;
      this.highlightedObjectId = null;
      this.hoveredId = null;
      this._previewTransform = null;
      this.cameraX = 0;
      this.cameraY = -this.topSafePad;
      this.targetCameraY = -this.topSafePad;
      this.maxContentY = 200;
      this._penState = null;
      this.callbacks.onSelectionChange?.(null);
      this.callbacks.onOpsChange?.(this.rawOps);
    }

    loadSnapshot(ops) {
      this.clear();
      for (const op of ops) {
        this.pushOp(op, true);
      }
    }

    replayAll() {
      this.cameraX = 0;
      this.cameraY = -this.topSafePad;
      this.targetCameraY = -this.topSafePad;
      this.setAutoFollow(true);
      for (const item of this.items) {
        item.progress = 0;
        item.done = false;
      }
    }

    _recomputeMaxContentY() {
      let maxY = 200;
      for (const item of this.items) {
        if (!item.deleting && item.bbox && item.bbox[3] > maxY) {
          maxY = item.bbox[3];
        }
      }
      this.maxContentY = maxY;
    }

    _syncRawOps() {
      this.rawOps = this.items.filter((it) => !it.deleting).map((it) => it.op);
      this._recomputeMaxContentY();
      this.callbacks.onOpsChange?.(this.rawOps);
    }

    focusObject(id) {
      const target = this.items.find((it) => !it.deleting && (it.id === id || it.group === id));
      if (!target || !target.bbox) return;
      this.setAutoFollow(false);
      const scale = this.baseScale * this.zoom;
      const visibleH = this.viewH / scale;
      const cy = (target.bbox[1] + target.bbox[3]) / 2;
      this.targetCameraY = Math.max(-this.topSafePad, cy - visibleH * 0.45);
      target.flashAlpha = 1.0;
    }

    setThinkingPreview(text) {
      if (!text) {
        this._thinkingPreview = null;
        return;
      }
      const nextY = this.items.length ? Math.max(70, this.maxContentY + 56) : 70;
      this._thinkingPreview = {
        text: String(text).slice(0, 64),
        y: nextY,
        startedAt: performance.now(),
      };
      if (this.autoFollow) {
        this._scrollToKeepVisible(nextY + 60);
      }
    }

    pushOp(op, instant = false) {
      if (!op || !op.op) return;
      this._thinkingPreview = null;
      if (op.op === "clear") {
        this.clear();
        return;
      }
      if (op.op === "scroll") {
        if (!instant && this.autoFollow) {
          this.targetCameraY = Math.max(-this.topSafePad, (op.y || 0) - this.topSafePad);
        }
        return;
      }

      if (op.op === "delete") {
        const delIds = new Set(
          (op.deleted_ids || op.ids || (op.id ? [op.id] : [])).map((v) => String(v))
        );
        const delGroup = op.group ? String(op.group) : "";
        let matched = false;
        for (const item of this.items) {
          if (item.deleting) continue;
          if (delIds.has(item.id) || (delGroup && item.group === delGroup)) {
            matched = true;
            if (instant) {
              item.deleting = true;
              item.deleteProgress = 1;
            } else {
              item.deleting = true;
              item.deleteProgress = 0;
            }
          }
        }
        if (instant) {
          this.items = this.items.filter((it) => !it.deleting);
        }
        if (matched) {
          if (
            (this.selectedId && delIds.has(this.selectedId)) ||
            (this.selectedGroup && delGroup && this.selectedGroup === delGroup)
          ) {
            this.clearSelection();
          }
          this._syncRawOps();
        }
        return;
      }

      if (op.op === "update") {
        const resolvedList = Array.isArray(op.resolved_ops) ? op.resolved_ops : [];
        let changed = false;
        let touchedSelected = false;
        for (const resolved of resolvedList) {
          const rid = String(resolved.id || "");
          const idx = this.items.findIndex((it) => !it.deleting && it.id === rid);
          const nextItem = this._prepareItem(resolved, idx);
          if (!nextItem) continue;
          const isInstantDirect = instant || this._instantUpdateTargets.delete(rid);
          nextItem.progress = isInstantDirect ? 1 : 0.18;
          nextItem.done = isInstantDirect;
          nextItem.flashAlpha = instant ? 0 : isInstantDirect ? 0.35 : 1.0;
          if (idx >= 0) {
            this.items[idx] = nextItem;
          } else {
            this.items.push(nextItem);
          }
          if (!isInstantDirect && nextItem.bbox && this.autoFollow) {
            this._scrollToKeepVisible(nextItem.bbox[3]);
          }
          if (rid === this.selectedId || (this.selectedGroup && resolved.group === this.selectedGroup)) {
            touchedSelected = true;
          }
          changed = true;
        }
        if (changed) {
          this._syncRawOps();
          if (touchedSelected) {
            this.callbacks.onSelectionChange?.(this.getSelectionInfo());
          }
        }
        return;
      }

      // Create op (or replace in-place if identical id already exists)
      const existingIdx = op.id ? this.items.findIndex((it) => !it.deleting && it.id === String(op.id)) : -1;
      const item = this._prepareItem(op, existingIdx >= 0 ? existingIdx : this.items.length);
      if (!item) return;
      if (instant) {
        item.progress = 1;
        item.done = true;
      }
      if (existingIdx >= 0) {
        item.flashAlpha = instant ? 0 : 1.0;
        this.items[existingIdx] = item;
      } else {
        this.items.push(item);
      }
      this._syncRawOps();
    }

    _prepareItem(op, snapSearchLimit = this.items.length) {
      const seed = hashSeed(op.id || snapSearchLimit + 1);
      const id = String(op.id || `obj_${snapSearchLimit + 1}`);
      const group = String(op.group || "");
      const baseMeta = { id, group, flashAlpha: 0, deleting: false, deleteProgress: 0 };

      if (op.op === "text") {
        const size = op.size || 26;
        const lines = this._wrapText(op.text, size, op.bold, op.maxWidth || 760);
        const totalChars = Math.max(1, op.text.length);
        const lineH = size * 1.36;
        const measuredW = this._measureLinesWidth(lines, size, op.bold);
        const totalH = lines.length * lineH;
        const align = op.align || "left";
        const x1 = align === "center" ? op.x - measuredW / 2 : align === "right" ? op.x - measuredW : op.x;
        const x2 = x1 + measuredW;

        let valign = op.valign || "top";
        let topY;
        if (valign === "middle") {
          topY = op.y - totalH / 2;
        } else if (valign === "baseline") {
          topY = op.y - size * 0.88;
        } else if (valign === "bottom") {
          topY = op.y - totalH;
        } else {
          topY = op.y;
        }

        // Auto-Snap Rule A: if a standalone highlight was drawn just before this text, snap text cleanly inside it
        const searchEnd = Math.min(this.items.length, snapSearchLimit);
        if (!op.highlight) {
          for (let i = searchEnd - 1; i >= Math.max(0, searchEnd - 6); i--) {
            const prev = this.items[i];
            if (prev.kind !== "highlight" || prev._linkedToText) continue;
            const hl = prev.op;
            const horizOverlap = x1 < hl.x + hl.w + 36 && x2 > hl.x - 36;
            const vertNear = op.y >= hl.y - size * 0.5 && op.y <= hl.y + hl.h + size * 1.25;
            if (horizOverlap && vertNear) {
              prev._linkedToText = true;
              const desiredH = Math.max(hl.h, totalH + 8);
              const centerY = hl.y + hl.h / 2;
              topY = centerY - totalH / 2;
              hl.y = centerY - desiredH / 2;
              hl.h = desiredH;
              hl.x = Math.min(hl.x, x1 - 8);
              hl.w = Math.max(hl.w, x2 - hl.x + 8);
              prev.bbox = [hl.x, hl.y, hl.x + hl.w, hl.y + hl.h];
              break;
            }
          }
        }

        // Auto-Snap Rule B: if standalone text is placed inside a recent rect/circle/ellipse, vertically center & clamp inside it
        if (!op.valign) {
          for (let i = searchEnd - 1; i >= Math.max(0, searchEnd - 8); i--) {
            const prev = this.items[i];
            if (prev.kind !== "stroke" || prev.innerText || !prev.bbox) continue;
            if (!["rect", "circle", "ellipse"].includes(prev.op.op)) continue;
            const [bx1, by1, bx2, by2] = prev.bbox;
            const bw = bx2 - bx1;
            const bh = by2 - by1;
            const thinBox = bh <= size * 2.8;
            const insideX = op.x >= bx1 + 2 && op.x <= bx2 - 2;
            const insideY = op.y >= by1 + 2 && op.y <= (thinBox ? by2 + size * 0.25 : by2 - 2);
            if (insideX && insideY && totalH <= bh + 18) {
              const boxCy = (by1 + by2) / 2;
              const anchorCy = Math.abs(op.y - boxCy) < bh * 0.22 ? boxCy : op.y;
              topY = anchorCy - totalH / 2;
              // Clamp cleanly inside container vertical bounds so text never pokes below the shape
              if (totalH <= bh - 8) {
                topY = Math.max(by1 + 4, Math.min(by2 - totalH - 4, topY));
              }
              break;
            }
          }
        }

        return {
          ...baseMeta,
          op,
          kind: "text",
          lines,
          lineH,
          measuredW,
          totalH,
          topY,
          x1,
          totalChars,
          duration: op.duration || Math.max(0.28, Math.min(1.6, totalChars * 0.026)),
          progress: 0,
          done: false,
          bbox: [x1, topY, x2, topY + totalH],
        };
      }

      if (op.op === "section") {
        const y = op.y || 60;
        const h = op.subtitle ? 76 : 48;
        return {
          ...baseMeta,
          op,
          kind: "section",
          duration: 0.55,
          progress: 0,
          done: false,
          bbox: [60, y, LOGICAL_WIDTH - 60, y + h],
        };
      }

      if (op.op === "highlight") {
        return {
          ...baseMeta,
          op,
          kind: "highlight",
          duration: 0.34,
          progress: 0,
          done: false,
          bbox: [op.x, op.y, op.x + op.w, op.y + op.h],
        };
      }

      let rawSubpaths = [];
      let closedFill = op.fill && op.fill !== "none";

      if (op.op === "ellipse") {
        rawSubpaths = sampleEllipse(op.cx, op.cy, op.rx, op.ry, op.rotation || 0);
      } else if (op.op === "circle") {
        rawSubpaths = sampleEllipse(op.cx, op.cy, op.r, op.r, 0);
      } else if (op.op === "rect") {
        rawSubpaths = sampleRoundedRect(op.x, op.y, op.w, op.h, op.radius || 0);
      } else if (op.op === "line" || op.op === "arrow") {
        rawSubpaths = sampleLineOrArrow(op);
        closedFill = false;
      } else if (op.op === "polyline") {
        rawSubpaths = samplePolyline(op.points, op.closed);
      } else if (op.op === "path") {
        rawSubpaths = sampleSvgPathD(op.d);
      }

      if (!rawSubpaths.length) return null;

      const cleanMeasure = measureSubpaths(rawSubpaths);
      const sketchySubpaths = op.freehand ? rawSubpaths : applyOrganicJitter(rawSubpaths, seed, 1.05);
      const dur = op.duration || Math.max(0.24, Math.min(1.45, cleanMeasure.total / 520));

      // Built-in mathematically centered text for rect / circle / ellipse / arrow / line
      let innerText = null;
      if (op.text && String(op.text).trim()) {
        const txt = String(op.text).trim();
        const isArrow = op.op === "arrow" || op.op === "line";
        let cx = 0, cy = 0, maxW = 240, defaultSize = 20;
        if (op.op === "rect") {
          cx = op.x + op.w / 2;
          cy = op.y + op.h / 2;
          maxW = Math.max(48, op.w - 22);
          defaultSize = Math.min(24, Math.max(15, Math.round(op.h * 0.3)));
        } else if (op.op === "circle") {
          cx = op.cx;
          cy = op.cy;
          maxW = Math.max(44, op.r * 1.65);
          defaultSize = Math.min(22, Math.max(14, Math.round(op.r * 0.42)));
        } else if (op.op === "ellipse") {
          cx = op.cx;
          cy = op.cy;
          maxW = Math.max(48, op.rx * 1.6);
          defaultSize = Math.min(22, Math.max(14, Math.round(op.ry * 0.52)));
        } else if (isArrow && rawSubpaths[0] && rawSubpaths[0].length > 1) {
          const shaft = rawSubpaths[0];
          const midPt = shaft[Math.floor(shaft.length / 2)];
          cx = midPt[0];
          cy = midPt[1] - 18;
          maxW = 260;
          defaultSize = 16;
        }
        const tSize = op.textSize || defaultSize;
        const tBold = op.bold !== undefined ? !!op.bold : !isArrow;
        const tLines = this._wrapText(txt, tSize, tBold, maxW);
        const tLineH = tSize * 1.32;
        const tW = this._measureLinesWidth(tLines, tSize, tBold);
        const tH = tLines.length * tLineH;
        innerText = {
          text: txt,
          lines: tLines,
          size: tSize,
          bold: tBold,
          color: op.textColor || (isArrow ? "#334155" : "#18181b"),
          cx,
          cy,
          lineH: tLineH,
          measuredW: tW,
          totalH: tH,
          topY: cy - tH / 2,
          totalChars: txt.length,
          isArrow,
        };
      }

      return {
        ...baseMeta,
        op,
        kind: "stroke",
        cleanSubpaths: rawSubpaths,
        sketchySubpaths,
        lengths: cleanMeasure.lengths,
        totalLength: Math.max(1, cleanMeasure.total),
        closedFill,
        innerText,
        duration: dur + (innerText ? 0.25 : 0),
        progress: 0,
        done: false,
        bbox: cleanMeasure.bbox,
      };
    }

    _measureLinesWidth(lines, size, bold) {
      const ctx = this.ctx;
      ctx.save();
      ctx.font = this._getFont(size, bold);
      let maxW = 0;
      for (const l of lines) {
        const w = ctx.measureText(l).width;
        if (w > maxW) maxW = w;
      }
      ctx.restore();
      return Math.max(16, maxW);
    }

    _getFont(size, bold) {
      const family = this.handFont
        ? '"Gaegu", "Noto Sans KR", cursive'
        : '"Noto Sans KR", -apple-system, sans-serif';
      const weight = bold ? "700" : "500";
      const adjusted = this.handFont ? Math.round(size * 1.16) : size;
      return `${weight} ${adjusted}px ${family}`;
    }

    _wrapText(text, size, bold, maxWidth) {
      const ctx = this.ctx;
      ctx.save();
      ctx.font = this._getFont(size, bold);
      const out = [];
      const paragraphs = String(text).split("\n");
      for (const para of paragraphs) {
        if (!para) {
          out.push("");
          continue;
        }
        let line = "";
        for (const ch of para) {
          const test = line + ch;
          if (ctx.measureText(test).width > maxWidth && line.length > 0) {
            out.push(line);
            line = ch === " " ? "" : ch;
          } else {
            line = test;
          }
        }
        if (line) out.push(line);
      }
      ctx.restore();
      return out;
    }

    _scrollToKeepVisible(y) {
      if (!this.autoFollow) return;
      const scale = this.baseScale * this.zoom;
      const visibleH = this.viewH / scale;
      const bottomLimit = this.targetCameraY + visibleH * 0.74;
      const topLimit = this.targetCameraY + this.topSafePad;
      if (y > bottomLimit) {
        this.targetCameraY = Math.max(-this.topSafePad, y - visibleH * 0.62);
      } else if (y < topLimit && y > 0) {
        this.targetCameraY = Math.max(-this.topSafePad, y - this.topSafePad - 20);
      }
    }

    _loop(now) {
      const dt = Math.min(0.05, Math.max(0.001, (now - this._lastFrameTs) / 1000));
      this._lastFrameTs = now;

      // v5 classic sequential one-stroke-at-a-time advancement
      const pendingCount = this.items.filter((it) => !it.done && !it.deleting).length;
      const catchupBoost = pendingCount > 10 ? 1.85 : pendingCount > 5 ? 1.35 : 1.0;
      const effSpeed = this.speed * catchupBoost;

      this._penState = null;
      const activeItem = this.items.find((it) => !it.done && !it.deleting);
      if (activeItem) {
        activeItem.progress = Math.min(1, activeItem.progress + (dt * effSpeed) / activeItem.duration);
        if (activeItem.progress >= 1) {
          activeItem.progress = 1;
          activeItem.done = true;
        }
        if (activeItem.bbox) {
          this._scrollToKeepVisible(activeItem.bbox[3]);
        }
      }

      // Decay update highlight pulse & animate deleting fade-out
      let removedAny = false;
      for (const item of this.items) {
        if (item.flashAlpha > 0) {
          item.flashAlpha = Math.max(0, item.flashAlpha - dt * 1.45);
        }
        if (item.deleting) {
          item.deleteProgress = Math.min(1, item.deleteProgress + dt / 0.24);
          if (item.deleteProgress >= 1) {
            removedAny = true;
          }
        }
      }
      if (removedAny) {
        this.items = this.items.filter((it) => !(it.deleting && it.deleteProgress >= 1));
      }

      // Smooth spring camera interpolation
      if (Math.abs(this.targetCameraY - this.cameraY) > 0.4) {
        this.cameraY += (this.targetCameraY - this.cameraY) * Math.min(1, dt * 7.5);
        if (this.selectedId) {
          this.callbacks.onViewportChange?.();
        }
      } else {
        this.cameraY = this.targetCameraY;
      }

      this._render(this.ctx, this.viewW, this.viewH, this.dpr, false);
      requestAnimationFrame(this._loop);
    }

    _drawBackground(ctx, w, h, scale, offsetX, camY) {
      if (this.theme === "dark") {
        ctx.fillStyle = "#111827";
        ctx.fillRect(0, 0, w, h);
        // Subtle chalkboard grid dots
        const gap = 36 * scale;
        ctx.fillStyle = "rgba(148, 163, 184, 0.14)";
        const startX = ((offsetX % gap) + gap) % gap;
        const startY = ((-camY * scale) % gap + gap) % gap;
        for (let x = startX; x < w; x += gap) {
          for (let y = startY; y < h; y += gap) {
            ctx.fillRect(x, y, 1.5, 1.5);
          }
        }
      } else if (this.theme === "dot") {
        ctx.fillStyle = "#fcfcfd";
        ctx.fillRect(0, 0, w, h);
        const gap = 28 * scale;
        ctx.fillStyle = "#cbd5e1";
        const startX = ((offsetX % gap) + gap) % gap;
        const startY = ((-camY * scale) % gap + gap) % gap;
        for (let x = startX; x < w; x += gap) {
          for (let y = startY; y < h; y += gap) {
            ctx.beginPath();
            ctx.arc(x, y, 1.15, 0, Math.PI * 2);
            ctx.fill();
          }
        }
      } else {
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(0, 0, w, h);
      }
    }

    _render(ctx, viewW, viewH, dpr, isExport = false) {
      ctx.save();
      ctx.scale(dpr, dpr);

      const scale = isExport ? 1.0 : this.baseScale * this.zoom;
      const offsetX = isExport ? 0 : (viewW - LOGICAL_WIDTH * scale) / 2 - this.cameraX * scale;
      const camY = isExport ? 0 : this.cameraY;

      this._drawBackground(ctx, viewW, viewH, scale, offsetX, camY);

      ctx.save();
      ctx.translate(offsetX, -camY * scale);
      ctx.scale(scale, scale);

      const visTop = isExport ? -1e6 : camY - 240;
      const visBot = isExport ? 1e6 : camY + viewH / scale + 240;

      for (const item of this.items) {
        if (item.progress <= 0) continue;
        if (isExport && item.deleting) continue;
        if (item.bbox && (item.bbox[3] < visTop || item.bbox[1] > visBot)) {
          continue;
        }

        ctx.save();
        if (item.deleting) {
          ctx.globalAlpha = Math.max(0, 1 - item.deleteProgress);
        }
        const pt = !isExport && this._previewTransform && this._previewTransform.ids.has(item.id)
          ? this._previewTransform
          : null;
        if (pt) {
          ctx.translate(pt.ox + pt.dx, pt.oy + pt.dy);
          ctx.scale(pt.scale, pt.scale);
          ctx.translate(-pt.ox, -pt.oy);
        }
        let tip = null;
        if (!isExport && this._curveEditPreview && this._curveEditPreview.id === item.id) {
          this._drawLiveLinePreview(ctx, this._curveEditPreview);
        } else {
          tip = this._drawItem(ctx, item, isExport);
        }

        // Red dissolve highlight while deleting
        if (!isExport && item.deleting && item.bbox) {
          const [x1, y1, x2, y2] = item.bbox;
          ctx.strokeStyle = "#ef4444";
          ctx.lineWidth = 2;
          ctx.setLineDash([5, 4]);
          ctx.strokeRect(x1 - 5, y1 - 5, x2 - x1 + 10, y2 - y1 + 10);
          ctx.setLineDash([]);
        }
        ctx.restore();

        // Blue edit pulse halo after update
        if (!isExport && !item.deleting && item.flashAlpha > 0 && item.bbox) {
          const [x1, y1, x2, y2] = item.bbox;
          ctx.save();
          ctx.globalAlpha = item.flashAlpha * 0.55;
          ctx.strokeStyle = "#3b82f6";
          ctx.fillStyle = "rgba(59, 130, 246, 0.12)";
          ctx.lineWidth = 2.5;
          ctx.beginPath();
          ctx.roundRect(x1 - 8, y1 - 8, x2 - x1 + 16, y2 - y1 + 16, 10);
          ctx.fill();
          ctx.stroke();
          ctx.restore();
        }

        // Hover outline on canvas or inspector hover (when not actively selected)
        const isPrimarySelected =
          (this.selectedGroup && item.group === this.selectedGroup) ||
          (!this.selectedGroup && this.selectedId && item.id === this.selectedId);
        const isInspectorHover =
          this.highlightedObjectId &&
          !isPrimarySelected &&
          (item.id === this.highlightedObjectId || (item.group && item.group === this.highlightedObjectId));
        const isCanvasHover = !this._dragMode && !isPrimarySelected && this.hoveredId === item.id;

        if (!isExport && !item.deleting && (isInspectorHover || isCanvasHover) && item.bbox) {
          const [x1, y1, x2, y2] = item.bbox;
          ctx.save();
          ctx.strokeStyle = isInspectorHover ? "#2563eb" : "rgba(37, 99, 235, 0.45)";
          ctx.fillStyle = isInspectorHover ? "rgba(37, 99, 235, 0.08)" : "rgba(37, 99, 235, 0.03)";
          ctx.lineWidth = isInspectorHover ? 2 : 1.5;
          if (isInspectorHover) ctx.setLineDash([6, 4]);
          ctx.beginPath();
          ctx.roundRect(x1 - 6, y1 - 6, x2 - x1 + 12, y2 - y1 + 12, 8);
          ctx.fill();
          ctx.stroke();
          ctx.restore();
        }

        if (!isExport && !item.done && !item.deleting && tip) {
          this._penState = tip;
        }
      }

      // Live manual drawing draft preview (pen, line, curve, arrow, rect, ellipse)
      if (!isExport && this._drawingDraft) {
        this._drawDraftPreview(ctx, this._drawingDraft, scale);
      }

      // Direct mouse selection box & interactive corner / 3-point curve handles
      if (!isExport) {
        this._drawSelectionChrome(ctx, scale);
      }

      // Optional Object ID badge overlay so users can refer to exact IDs by voice/text
      if (!isExport && this.showObjectIds) {
        this._drawObjectIdBadges(ctx, visTop, visBot);
      }

      // Optional subtle on-canvas live sketching cue while waiting for first streamed op
      if (!isExport && this._thinkingPreview) {
        this._drawThinkingCue(ctx, this._thinkingPreview);
      }

      // Draw live animated pen nib cursor
      if (!isExport && this.showPenTip && this._penState) {
        this._drawPenCursor(ctx, this._penState);
      }

      ctx.restore();
      ctx.restore();
    }

    _drawLiveLinePreview(ctx, op) {
      const subpaths = sampleLineOrArrow(op);
      const isDark = this.theme === "dark";
      const strokeColor = isDark ? adaptColorForDark(op.stroke) : op.stroke || "#18181b";
      ctx.save();
      ctx.strokeStyle = strokeColor;
      ctx.lineWidth = op.strokeWidth || 3;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.globalAlpha = op.opacity ?? 1;
      if (op.dashed) ctx.setLineDash([8, 6]);
      for (const pts of subpaths) {
        if (pts.length < 2) continue;
        ctx.beginPath();
        ctx.moveTo(pts[0][0], pts[0][1]);
        for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
        ctx.stroke();
      }
      ctx.restore();
    }

    _drawDraftPreview(ctx, draft, scale) {
      const isDark = this.theme === "dark";
      const color = isDark ? adaptColorForDark(draft.color) : draft.color || "#18181b";
      ctx.save();
      ctx.lineCap = "round";
      ctx.lineJoin = "round";

      if (draft.tool === "pen") {
        const pts = draft.points;
        if (pts.length >= 2) {
          ctx.strokeStyle = color;
          ctx.lineWidth = draft.width || 3.2;
          ctx.beginPath();
          ctx.moveTo(pts[0][0], pts[0][1]);
          for (let i = 1; i < pts.length - 1; i++) {
            const mx = (pts[i][0] + pts[i + 1][0]) / 2;
            const my = (pts[i][1] + pts[i + 1][1]) / 2;
            ctx.quadraticCurveTo(pts[i][0], pts[i][1], mx, my);
          }
          const last = pts[pts.length - 1];
          ctx.lineTo(last[0], last[1]);
          ctx.stroke();
        }
        ctx.restore();
        return;
      }

      const op = this._buildDraftOp(draft);
      if (!op) {
        ctx.restore();
        return;
      }

      if (op.op === "line" || op.op === "arrow") {
        this._drawLiveLinePreview(ctx, op);
        // Show subtle endpoint dots while dragging
        const r = Math.max(4.5, 5.5 / scale);
        ctx.fillStyle = "#ffffff";
        ctx.strokeStyle = "#2563eb";
        ctx.lineWidth = Math.max(1.5, 2 / scale);
        for (const [px, py] of [[op.x1, op.y1], [op.x2, op.y2]]) {
          ctx.beginPath();
          ctx.arc(px, py, r, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
        }
      } else if (op.op === "rect") {
        if (op.fill && op.fill !== "none") {
          ctx.fillStyle = op.fill;
          ctx.beginPath();
          ctx.roundRect(op.x, op.y, op.w, op.h, op.radius || 10);
          ctx.fill();
        }
        ctx.strokeStyle = color;
        ctx.lineWidth = op.strokeWidth || 3.2;
        if (op.dashed) ctx.setLineDash([8, 6]);
        ctx.beginPath();
        ctx.roundRect(op.x, op.y, op.w, op.h, op.radius || 10);
        ctx.stroke();
        ctx.setLineDash([]);
        this._drawPillTag(ctx, `${Math.round(op.w)} × ${Math.round(op.h)}`, op.x + op.w, op.y + op.h + 12 / scale, scale);
      } else if (op.op === "circle" || op.op === "ellipse") {
        const rx = op.op === "circle" ? op.r : op.rx;
        const ry = op.op === "circle" ? op.r : op.ry;
        if (op.fill && op.fill !== "none") {
          ctx.fillStyle = op.fill;
          ctx.beginPath();
          ctx.ellipse(op.cx, op.cy, rx, ry, 0, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.strokeStyle = color;
        ctx.lineWidth = op.strokeWidth || 3.2;
        ctx.beginPath();
        ctx.ellipse(op.cx, op.cy, rx, ry, 0, 0, Math.PI * 2);
        ctx.stroke();
        this._drawPillTag(ctx, `${Math.round(rx * 2)} × ${Math.round(ry * 2)}`, op.cx + rx, op.cy + ry + 12 / scale, scale);
      }
      ctx.restore();
    }

    _drawPillTag(ctx, text, rightX, topY, scale) {
      const fs = Math.max(11, 12 / scale);
      ctx.save();
      ctx.font = `600 ${fs}px "JetBrains Mono", Consolas, monospace`;
      const tw = ctx.measureText(text).width;
      const bw = tw + 14 / scale;
      const bh = 22 / scale;
      const bx = rightX - bw;
      ctx.fillStyle = "rgba(15, 23, 42, 0.9)";
      ctx.beginPath();
      ctx.roundRect(bx, topY, bw, bh, 6 / scale);
      ctx.fill();
      ctx.fillStyle = "#f8fafc";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(text, bx + bw / 2, topY + bh / 2);
      ctx.restore();
    }

    _drawSelectionChrome(ctx, scale) {
      // Special 3-point interactive handles for single selected line / curve / arrow
      const lineItem = this.getSingleSelectedLineItem();
      if (lineItem) {
        const h = this.getLineHandlePositions(lineItem);
        const pt = this._previewTransform && this._previewTransform.ids.has(lineItem.id)
          ? this._previewTransform
          : null;
        const tx = (v) => (pt ? pt.ox + (v - pt.ox) * pt.scale + pt.dx : v);
        const ty = (v) => (pt ? pt.oy + (v - pt.oy) * pt.scale + pt.dy : v);
        const p1 = [tx(h.p1[0]), ty(h.p1[1])];
        const p2 = [tx(h.p2[0]), ty(h.p2[1])];
        const mid = [tx(h.mid[0]), ty(h.mid[1])];

        ctx.save();
        // Subtle dashed chord guide while curved or bending
        if (h.curved || this._dragMode === "curve_handle") {
          ctx.strokeStyle = "rgba(37, 99, 235, 0.35)";
          ctx.lineWidth = Math.max(1.2, 1.4 / scale);
          ctx.setLineDash([5 / scale, 4 / scale]);
          ctx.beginPath();
          ctx.moveTo(p1[0], p1[1]);
          ctx.lineTo(mid[0], mid[1]);
          ctx.lineTo(p2[0], p2[1]);
          ctx.stroke();
          ctx.setLineDash([]);
        }

        // Start (p1) & End (p2) endpoint handles — crisp blue-bordered white circles
        const endR = Math.max(5.5, 6.5 / scale);
        ctx.fillStyle = "#ffffff";
        ctx.strokeStyle = "#2563eb";
        ctx.lineWidth = Math.max(1.8, 2.2 / scale);
        for (const [cx, cy] of [p1, p2]) {
          ctx.beginPath();
          ctx.arc(cx, cy, endR, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
        }

        // Center curve-bend handle (mid) — distinct orange diamond on the curve!
        const dia = Math.max(6.5, 7.5 / scale);
        ctx.fillStyle = "#f97316";
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = Math.max(1.6, 2 / scale);
        ctx.beginPath();
        ctx.moveTo(mid[0], mid[1] - dia);
        ctx.lineTo(mid[0] + dia, mid[1]);
        ctx.lineTo(mid[0], mid[1] + dia);
        ctx.lineTo(mid[0] - dia, mid[1]);
        ctx.closePath();
        ctx.fill();
        ctx.stroke();

        const badgeTxt = this._curveEditPreview?.badge || this._previewTransform?.badge;
        if (badgeTxt) {
          this._drawPillTag(ctx, badgeTxt, Math.max(p1[0], p2[0], mid[0]) + 10 / scale, Math.max(p1[1], p2[1], mid[1]) + 14 / scale, scale);
        }
        ctx.restore();
        return;
      }

      const bbox = this.getSelectionBBox(true);
      if (!bbox) return;
      const pad = Math.min(10, Math.max(5, 7 / scale));
      const [x1, y1, x2, y2] = bbox;
      const rx = x1 - pad;
      const ry = y1 - pad;
      const rw = x2 - x1 + pad * 2;
      const rh = y2 - y1 + pad * 2;

      ctx.save();
      ctx.strokeStyle = "#2563eb";
      ctx.fillStyle = "rgba(37, 99, 235, 0.05)";
      ctx.lineWidth = Math.max(1.5, 1.8 / scale);
      ctx.beginPath();
      ctx.roundRect(rx, ry, rw, rh, 6 / scale);
      ctx.fill();
      ctx.stroke();

      // 4 corner resize handles (skip for full-width section banners)
      if (this.canResizeSelection()) {
        const hs = Math.max(8, 10 / scale);
        const half = hs / 2;
        const corners = [
          [rx, ry],
          [rx + rw, ry],
          [rx, ry + rh],
          [rx + rw, ry + rh],
        ];
        ctx.fillStyle = "#ffffff";
        ctx.strokeStyle = "#2563eb";
        ctx.lineWidth = Math.max(1.5, 2 / scale);
        for (const [cx, cy] of corners) {
          ctx.beginPath();
          ctx.roundRect(cx - half, cy - half, hs, hs, 2.5 / scale);
          ctx.fill();
          ctx.stroke();
        }
      }

      // Live delta / scale pill badge during mouse drag
      if (this._previewTransform?.badge) {
        this._drawPillTag(ctx, this._previewTransform.badge, rx + rw, ry + rh + 10 / scale, scale);
      }
      ctx.restore();
    }

    _drawThinkingCue(ctx, cue) {
      const elapsed = (performance.now() - cue.startedAt) / 1000;
      const pulse = 0.55 + 0.45 * Math.sin(elapsed * 6.5);
      const isDark = this.theme === "dark";
      const x = 80;
      const y = cue.y;
      ctx.save();
      // Pulsing live ink dot
      ctx.beginPath();
      ctx.arc(x + 8, y + 18, 6 + pulse * 3, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(59, 130, 246, 0.22)";
      ctx.fill();
      ctx.beginPath();
      ctx.arc(x + 8, y + 18, 4.5, 0, Math.PI * 2);
      ctx.fillStyle = "#3b82f6";
      ctx.fill();

      // Subtle preview of what's about to be drawn
      ctx.font = this._getFont(19, false);
      ctx.fillStyle = isDark ? `rgba(148,163,184,${0.55 + pulse * 0.35})` : `rgba(100,116,139,${0.55 + pulse * 0.35})`;
      ctx.textBaseline = "middle";
      ctx.textAlign = "left";
      const dots = ".".repeat((Math.floor(elapsed * 3) % 3) + 1);
      ctx.fillText(`스케치 생성 중${dots}  "${cue.text}"`, x + 24, y + 18);
      ctx.restore();
    }

    _drawObjectIdBadges(ctx, visTop, visBot) {
      ctx.save();
      ctx.font = '600 11px "JetBrains Mono", Consolas, monospace';
      ctx.textBaseline = "middle";
      ctx.textAlign = "left";
      for (const item of this.items) {
        if (item.deleting || item.progress <= 0 || !item.id || !item.bbox) continue;
        const [x1, y1, , y2] = item.bbox;
        if (y2 < visTop || y1 > visBot) continue;
        const label = item.group ? `#${item.id} (${item.group})` : `#${item.id}`;
        const tw = ctx.measureText(label).width;
        const bx = Math.max(8, x1);
        const by = Math.max(4, y1 - 19);
        const isSel =
          this.highlightedObjectId &&
          (item.id === this.highlightedObjectId || item.group === this.highlightedObjectId);
        ctx.fillStyle = isSel ? "#2563eb" : "rgba(15, 23, 42, 0.82)";
        ctx.beginPath();
        ctx.roundRect(bx, by, tw + 10, 17, 5);
        ctx.fill();
        ctx.fillStyle = "#f8fafc";
        ctx.fillText(label, bx + 5, by + 9);
      }
      ctx.restore();
    }

    _drawItem(ctx, item, isExport) {
      const op = item.op;
      const p = isExport ? 1 : item.progress;
      const isDark = this.theme === "dark";

      if (item.kind === "highlight") {
        ctx.save();
        ctx.globalAlpha = op.opacity ?? 0.38;
        ctx.fillStyle = op.color || "#fde047";
        const curW = op.w * this._easeOut(p);
        ctx.beginPath();
        ctx.roundRect(op.x, op.y, Math.max(2, curW), op.h, 6);
        ctx.fill();
        ctx.restore();
        return { x: op.x + curW, y: op.y + op.h * 0.5, color: op.color || "#eab308" };
      }

      if (item.kind === "section") {
        const y = op.y || 60;
        const accent = op.accent || "#2563eb";
        const color = isDark ? adaptColorForDark(op.color) : op.color || "#18181b";
        const ruleP = Math.min(1, p * 1.4);
        ctx.save();
        // Left accent bar
        ctx.fillStyle = accent;
        ctx.beginPath();
        ctx.roundRect(64, y + 4, 7, (op.subtitle ? 58 : 34) * ruleP, 4);
        ctx.fill();

        // Title typing (use middle baseline for crisp CJK alignment with accent bar)
        const title = op.title || "";
        const visChars = Math.ceil(title.length * Math.min(1, p * 1.5));
        ctx.font = this._getFont(30, true);
        ctx.fillStyle = color;
        ctx.textBaseline = "middle";
        ctx.textAlign = "left";
        ctx.fillText(title.slice(0, visChars), 84, y + 21);

        if (op.subtitle && p > 0.3) {
          const subP = Math.min(1, (p - 0.3) / 0.7);
          const subChars = Math.ceil(op.subtitle.length * subP);
          ctx.font = this._getFont(17, false);
          ctx.fillStyle = isDark ? "#94a3b8" : "#64748b";
          ctx.fillText(op.subtitle.slice(0, subChars), 84, y + 51);
        }

        // Bottom hairline divider
        const lineY = y + (op.subtitle ? 72 : 46);
        ctx.strokeStyle = isDark ? "rgba(148,163,184,0.28)" : "#e2e8f0";
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(64, lineY);
        ctx.lineTo(64 + (LOGICAL_WIDTH - 128) * this._easeOut(ruleP), lineY);
        ctx.stroke();
        ctx.restore();
        return { x: 64 + (LOGICAL_WIDTH - 128) * ruleP, y: lineY, color: accent };
      }

      if (item.kind === "text") {
        const color = isDark ? adaptColorForDark(op.color) : op.color || "#18181b";
        ctx.save();

        // Built-in self-measuring marker highlight swept cleanly behind exact text box
        if (op.highlight) {
          const hlP = Math.min(1, p / 0.4);
          ctx.save();
          ctx.globalAlpha = op.highlightOpacity ?? 0.42;
          ctx.fillStyle = op.highlight;
          const hlX = item.x1 - 8;
          const hlY = item.topY - 3;
          const hlW = (item.measuredW + 16) * this._easeOut(hlP);
          const hlH = item.totalH + 6;
          ctx.beginPath();
          ctx.roundRect(hlX, hlY, Math.max(2, hlW), hlH, 6);
          ctx.fill();
          ctx.restore();
        }

        const textP = op.highlight ? Math.max(0, (p - 0.12) / 0.88) : p;
        ctx.globalAlpha = op.opacity ?? 1;
        ctx.font = this._getFont(op.size, op.bold);
        ctx.fillStyle = color;
        ctx.textBaseline = "middle";
        ctx.textAlign = op.align || "left";

        let charsBudget = Math.max(1, Math.ceil(item.totalChars * textP));
        let tipX = op.x;
        let tipY = item.topY + item.lineH * 0.5;

        if (textP > 0) {
          for (let i = 0; i < item.lines.length; i++) {
            if (charsBudget <= 0) break;
            const line = item.lines[i];
            const slice = line.slice(0, charsBudget);
            const lineCy = item.topY + i * item.lineH + item.lineH * 0.5;
            ctx.fillText(slice, op.x, lineCy);
            const w = ctx.measureText(slice).width;
            if (op.align === "center") tipX = op.x + w / 2;
            else if (op.align === "right") tipX = op.x;
            else tipX = op.x + w;
            tipY = lineCy;
            charsBudget -= line.length + 1;
          }
        }
        ctx.restore();
        return { x: tipX + 4, y: tipY, color };
      }

      if (item.kind === "stroke") {
        const subpaths = this.sketchy ? item.sketchySubpaths : item.cleanSubpaths;
        const strokeColor = isDark ? adaptColorForDark(op.stroke) : op.stroke || "#18181b";
        const fillColor = isDark ? adaptColorForDark(op.fill) : op.fill;

        ctx.save();
        ctx.globalAlpha = op.opacity ?? 1;
        ctx.lineCap = "round";
        ctx.lineJoin = "round";

        // Soft fill fade-in as outline completes
        if (item.closedFill && fillColor && fillColor !== "none" && p > 0.72) {
          const fillAlpha = Math.min(1, (p - 0.72) / 0.28) * (op.opacity ?? 1);
          ctx.save();
          ctx.globalAlpha = fillAlpha;
          ctx.fillStyle = fillColor;
          ctx.beginPath();
          for (const pts of subpaths) {
            if (pts.length < 2) continue;
            ctx.moveTo(pts[0][0], pts[0][1]);
            for (let i = 1; i < pts.length; i++) {
              ctx.lineTo(pts[i][0], pts[i][1]);
            }
            ctx.closePath();
          }
          ctx.fill();
          ctx.restore();
        }

        // Progressive stroke reveal along exact arc length
        const strokeP = item.innerText ? Math.min(1, p / 0.72) : p;
        ctx.strokeStyle = strokeColor;
        ctx.lineWidth = op.strokeWidth || 2.8;
        if (op.dashed) {
          ctx.setLineDash([8, 6]);
        }

        let targetLen = item.totalLength * strokeP;
        let tip = null;

        for (let s = 0; s < subpaths.length; s++) {
          const pts = subpaths[s];
          if (pts.length < 2) continue;
          if (targetLen <= 0) break;

          ctx.beginPath();
          ctx.moveTo(pts[0][0], pts[0][1]);
          let drawn = 0;
          let lastPt = pts[0];

          for (let i = 1; i < pts.length; i++) {
            const a = pts[i - 1];
            const b = pts[i];
            const segLen = Math.hypot(b[0] - a[0], b[1] - a[1]);
            if (drawn + segLen <= targetLen || strokeP >= 0.999) {
              ctx.lineTo(b[0], b[1]);
              drawn += segLen;
              lastPt = b;
            } else {
              const rem = Math.max(0, targetLen - drawn);
              const t = segLen > 0 ? rem / segLen : 0;
              const ix = a[0] + (b[0] - a[0]) * t;
              const iy = a[1] + (b[1] - a[1]) * t;
              ctx.lineTo(ix, iy);
              lastPt = [ix, iy];
              drawn = targetLen;
              break;
            }
          }
          ctx.stroke();
          tip = { x: lastPt[0], y: lastPt[1], color: strokeColor };
          targetLen -= item.lengths[s] || drawn;
        }

        // Built-in centered label inside rect / circle / ellipse or above arrow
        if (item.innerText && p > 0.56) {
          const it = item.innerText;
          const tp = Math.min(1, (p - 0.56) / 0.44);
          const tColor = isDark ? adaptColorForDark(it.color) : it.color;
          ctx.save();
          ctx.setLineDash([]);
          if (it.isArrow) {
            ctx.fillStyle = isDark ? "rgba(17,24,39,0.85)" : "rgba(255,255,255,0.88)";
            ctx.beginPath();
            ctx.roundRect(it.cx - it.measuredW / 2 - 6, it.topY - 2, it.measuredW + 12, it.totalH + 4, 5);
            ctx.fill();
          }
          ctx.font = this._getFont(it.size, it.bold);
          ctx.fillStyle = tColor;
          ctx.textAlign = "center";
          ctx.textBaseline = "middle";
          let budget = Math.max(1, Math.ceil(it.totalChars * tp));
          for (let i = 0; i < it.lines.length; i++) {
            if (budget <= 0) break;
            const ln = it.lines[i];
            const sl = ln.slice(0, budget);
            const ly = it.topY + i * it.lineH + it.lineH * 0.5;
            ctx.fillText(sl, it.cx, ly);
            tip = { x: it.cx + ctx.measureText(sl).width / 2 + 3, y: ly, color: tColor };
            budget -= ln.length + 1;
          }
          ctx.restore();
        }

        ctx.restore();
        return tip;
      }

      return null;
    }

    _drawPenCursor(ctx, tip) {
      ctx.save();
      // Subtle ink glow
      ctx.beginPath();
      ctx.arc(tip.x, tip.y, 10, 0, Math.PI * 2);
      ctx.fillStyle = tip.color;
      ctx.globalAlpha = 0.18;
      ctx.fill();

      // Stylized floating stylus nib pointing to (tip.x, tip.y)
      ctx.globalAlpha = 0.95;
      ctx.translate(tip.x, tip.y);
      ctx.rotate(-Math.PI / 4);
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.lineTo(6, -14);
      ctx.lineTo(10, -44);
      ctx.lineTo(-2, -44);
      ctx.lineTo(-4, -14);
      ctx.closePath();
      ctx.fillStyle = "#1e293b";
      ctx.fill();
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 1.6;
      ctx.stroke();

      // Colored tip dot
      ctx.beginPath();
      ctx.arc(0, 0, 3.2, 0, Math.PI * 2);
      ctx.fillStyle = tip.color;
      ctx.fill();
      ctx.restore();
    }

    _easeOut(t) {
      return 1 - Math.pow(1 - Math.max(0, Math.min(1, t)), 2.2);
    }

    exportPNG() {
      const h = Math.max(900, Math.ceil(this.maxContentY + 140));
      const dpr = 2;
      const off = document.createElement("canvas");
      off.width = LOGICAL_WIDTH * dpr;
      off.height = h * dpr;
      const ctx = off.getContext("2d");
      this._render(ctx, LOGICAL_WIDTH, h, dpr, true);
      const a = document.createElement("a");
      a.download = `live-sketch-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.png`;
      a.href = off.toDataURL("image/png");
      a.click();
    }

    exportSVG() {
      const h = Math.max(900, Math.ceil(this.maxContentY + 140));
      const isDark = this.theme === "dark";
      const bg = isDark ? "#111827" : "#ffffff";
      const parts = [
        `<svg xmlns="http://www.w3.org/2000/svg" width="${LOGICAL_WIDTH}" height="${h}" viewBox="0 0 ${LOGICAL_WIDTH} ${h}">`,
        `<rect width="100%" height="100%" fill="${bg}"/>`,
      ];

      const esc = (s) =>
        String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

      for (const item of this.items) {
        if (item.deleting) continue;
        const op = item.op;
        if (item.kind === "highlight") {
          parts.push(
            `<rect x="${op.x}" y="${op.y}" width="${op.w}" height="${op.h}" rx="6" fill="${esc(op.color || "#fde047")}" opacity="${op.opacity ?? 0.38}"/>`
          );
        } else if (item.kind === "section") {
          const y = op.y || 60;
          const col = isDark ? adaptColorForDark(op.color) : op.color || "#18181b";
          parts.push(`<rect x="64" y="${y + 4}" width="7" height="${op.subtitle ? 58 : 34}" rx="4" fill="${esc(op.accent || "#2563eb")}"/>`);
          parts.push(`<text x="84" y="${y + 30}" font-family="Noto Sans KR, sans-serif" font-size="30" font-weight="700" fill="${esc(col)}">${esc(op.title || "")}</text>`);
          if (op.subtitle) {
            parts.push(`<text x="84" y="${y + 58}" font-family="Noto Sans KR, sans-serif" font-size="17" fill="#64748b">${esc(op.subtitle)}</text>`);
          }
          parts.push(`<line x1="64" y1="${y + (op.subtitle ? 72 : 46)}" x2="${LOGICAL_WIDTH - 64}" y2="${y + (op.subtitle ? 72 : 46)}" stroke="#e2e8f0" stroke-width="2"/>`);
        } else if (item.kind === "text") {
          const col = isDark ? adaptColorForDark(op.color) : op.color || "#18181b";
          const anchor = op.align === "center" ? "middle" : op.align === "right" ? "end" : "start";
          if (op.highlight) {
            parts.push(
              `<rect x="${item.x1 - 8}" y="${item.topY - 3}" width="${item.measuredW + 16}" height="${item.totalH + 6}" rx="6" fill="${esc(op.highlight)}" opacity="${op.highlightOpacity ?? 0.42}"/>`
            );
          }
          item.lines.forEach((line, idx) => {
            const cy = item.topY + idx * item.lineH + item.lineH * 0.5;
            parts.push(
              `<text x="${op.x}" y="${cy}" text-anchor="${anchor}" dominant-baseline="central" font-family="Noto Sans KR, sans-serif" font-size="${op.size}" font-weight="${op.bold ? 700 : 500}" fill="${esc(col)}">${esc(line)}</text>`
            );
          });
        } else if (item.kind === "stroke") {
          const stroke = isDark ? adaptColorForDark(op.stroke) : op.stroke || "#18181b";
          const fill = item.closedFill ? (isDark ? adaptColorForDark(op.fill) : op.fill) : "none";
          const subpaths = this.sketchy ? item.sketchySubpaths : item.cleanSubpaths;
          const dStr = subpaths
            .map((pts) =>
              pts.map((pt, i) => `${i === 0 ? "M" : "L"} ${pt[0].toFixed(1)} ${pt[1].toFixed(1)}`).join(" ") +
              (item.closedFill ? " Z" : "")
            )
            .join(" ");
          const dash = op.dashed ? ' stroke-dasharray="8 6"' : "";
          parts.push(
            `<path d="${dStr}" stroke="${esc(stroke)}" stroke-width="${op.strokeWidth || 2.8}" fill="${esc(fill || "none")}" stroke-linecap="round" stroke-linejoin="round"${dash} opacity="${op.opacity ?? 1}"/>`
          );
          if (item.innerText) {
            const it = item.innerText;
            const tCol = isDark ? adaptColorForDark(it.color) : it.color;
            it.lines.forEach((line, idx) => {
              const cy = it.topY + idx * it.lineH + it.lineH * 0.5;
              parts.push(
                `<text x="${it.cx}" y="${cy}" text-anchor="middle" dominant-baseline="central" font-family="Noto Sans KR, sans-serif" font-size="${it.size}" font-weight="${it.bold ? 700 : 500}" fill="${esc(tCol)}">${esc(line)}</text>`
              );
            });
          }
        }
      }

      parts.push("</svg>");
      const blob = new Blob([parts.join("\n")], { type: "image/svg+xml;charset=utf-8" });
      const a = document.createElement("a");
      a.download = `live-sketch-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.svg`;
      a.href = URL.createObjectURL(blob);
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1500);
    }
  }

  window.WhiteboardRenderer = WhiteboardRenderer;
})();
