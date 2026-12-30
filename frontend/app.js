/**
 * Live Sketch Studio Main Controller
 * Connects WebSocket session, Nemotron 3.5 live mic, CLI director, Script Player, and NDJSON editor.
 */

(function () {
  const $ = (id) => document.getElementById(id);

  // State
  let ws = null;
  let reconnectTimer = null;
  let micActive = false;
  let localMicActive = false;
  let isDrawing = false;
  let statusSnapshot = null;
  let demoScripts = [];
  let scriptBeats = [];
  let scriptIndex = 0;
  let scriptPlaying = false;
  let scriptTimer = null;
  let activeFeedCard = null;
  let queuedFeedCards = [];
  let editorDirty = false;
  let selectedObjId = null;
  let selectedIsGroup = false;
  let selectedGroupName = "";
  let inlineEditingId = null;
  let inlinePlacePos = null;
  let glossaryState = { auto_learn: true, entries: [] };

  // DOM refs
  const stageWrap = $("stageWrap");
  const canvasSelectionBar = $("canvasSelectionBar");
  const selBarId = $("selBarId");
  const selBarGroupBtn = $("selBarGroupBtn");
  const selBarArrowBtn = $("selBarArrowBtn");
  const selBarStraightBtn = $("selBarStraightBtn");
  const selBarDashBtn = $("selBarDashBtn");
  const selBarColor = $("selBarColor");
  const inlineTextEditor = $("inlineTextEditor");
  const inlineTextInput = $("inlineTextInput");
  const inlineEditorHint = inlineTextEditor.querySelector(".inline-editor-hint");
  const orbMicBtn = $("orbMicBtn");
  const dockMicBtn = $("dockMicBtn");
  const panelMicBtn = $("panelMicBtn");
  const statusDot = $("statusDot");
  const orbLabel = $("orbLabel");
  const queuePill = $("queuePill");
  const flushNowBtn = $("flushNowBtn");
  const partialCaption = $("partialCaption");
  const badgeStt = $("badgeStt");
  const badgeCli = $("badgeCli");
  const micLevelFill = $("micLevelFill");
  const transcriptFeed = $("transcriptFeed");
  const opsCounter = $("opsCounter");
  const ndjsonEditor = $("ndjsonEditor");
  const btnResumeFollow = $("btnResumeFollow");
  const btnZoomReset = $("btnZoomReset");

  // Initialize Canvas Renderer
  let renderer = null;
  renderer = new window.WhiteboardRenderer($("boardCanvas"), {
    onAutoFollowChange: (following) => {
      btnResumeFollow.classList.toggle("hidden", following);
      $("chkAutoFollow").checked = following;
    },
    onZoomChange: (zoom) => {
      btnZoomReset.textContent = `${Math.round(zoom * 100)}%`;
    },
    onOpsChange: (ops) => {
      opsCounter.textContent = `${ops.length} ops`;
      renderObjectInspector(ops);
      if (!editorDirty && document.activeElement !== ndjsonEditor) {
        ndjsonEditor.value = ops.map((o) => JSON.stringify(o)).join("\n");
      }
      positionCanvasOverlays();
    },
    onSelectionChange: (info) => {
      syncCanvasSelectionUI(info);
    },
    onViewportChange: () => {
      positionCanvasOverlays();
    },
    onDirectTransform: ({ target, isGroup, patch }) => {
      wsSend({ type: "update_object", id: target, is_group: !!isGroup, patch, learn_glossary: false });
    },
    onInlineEditRequest: (info) => {
      openInlineCanvasEditor(info);
    },
    onManualDraw: ({ op, select }) => {
      wsSend({ type: "add_op", op, instant: true, select: !!select });
    },
    onPlaceTextRequest: (pos) => {
      openInlineNewText(pos);
    },
    onToolChange: (tool) => {
      syncDrawToolbarUI(tool);
    },
  });

  // Browser Mic Streamer
  const micStreamer = new window.MicStreamer({
    onChunk: (pcmBuf) => {
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(pcmBuf);
      }
    },
    onVolume: (vol) => {
      orbMicBtn.style.setProperty("--mic-vol", vol.toFixed(3));
      micLevelFill.style.width = `${Math.min(100, Math.round(vol * 100))}%`;
    },
    onError: (err) => {
      showToast(`마이크 접근 오류: ${err.message || err}`, true);
    },
  });

  function showToast(message, isError = false) {
    const stack = $("toastStack");
    const el = document.createElement("div");
    el.className = `toast${isError ? " error" : ""}`;
    el.textContent = message;
    stack.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transition = "opacity 0.25s";
      setTimeout(() => el.remove(), 260);
    }, 3400);
  }

  function updateOrbUI() {
    const listening = micActive || localMicActive;
    orbMicBtn.classList.toggle("listening", listening && !isDrawing);
    orbMicBtn.classList.toggle("drawing", isDrawing);
    dockMicBtn.classList.toggle("active", listening);
    panelMicBtn.classList.toggle("recording", listening);
    panelMicBtn.textContent = listening ? "마이크 중지 (인식 종료)" : "실시간 마이크 시작";

    statusDot.className = "status-dot";
    if (isDrawing) {
      statusDot.classList.add("drawing");
      orbLabel.textContent = listening
        ? "듣는 중 · 화이트보드에 그리는 중..."
        : "화이트보드에 내용 그리는 중...";
    } else if (listening) {
      statusDot.classList.add("listening");
      orbLabel.textContent = "말씀해 주세요 (Nemotron 실시간 인식 중)";
    } else if (ws && ws.readyState === WebSocket.OPEN) {
      statusDot.classList.add("ready");
      orbLabel.textContent = "대기 중 · 마이크 또는 아래 입력창으로 시작";
    } else {
      statusDot.classList.add("error");
      orbLabel.textContent = "서버 연결 중...";
    }
  }

  function populateModelsForProvider(provider, preferredModel) {
    const sel = $("selectCliModel");
    const byProv = statusSnapshot?.models_by_provider || {};
    const list = byProv[provider] || statusSnapshot?.models || [];
    if (!list.length) return;
    const prev = preferredModel || sel.value;
    sel.innerHTML = "";
    for (const m of list) {
      const opt = document.createElement("option");
      opt.value = m.id;
      opt.textContent = m.display ? `${m.display} (${m.id})` : m.id;
      sel.appendChild(opt);
    }
    if (prev && [...sel.options].some((o) => o.value === prev)) {
      sel.value = prev;
    } else if (sel.options.length > 0) {
      sel.selectedIndex = 0;
    }
  }

  function applyStatus(st) {
    if (!st) return;
    statusSnapshot = { ...(statusSnapshot || {}), ...st };

    if (typeof statusSnapshot.stt_loaded === "boolean") {
      const ms = statusSnapshot.stt_chunk_ms || 160;
      badgeStt.textContent = statusSnapshot.stt_loaded
        ? `Nemotron 3.5 · ${ms}ms (${statusSnapshot.stt_language || "ko"})`
        : "Nemotron 로딩 중...";
      badgeStt.classList.toggle("ok", statusSnapshot.stt_loaded);
      const tag = $("sttEngineTag");
      if (tag) tag.textContent = `${ms}ms INT8`;
      const chunkSel = $("selectSttChunk");
      if (chunkSel && String(ms)) chunkSel.value = String(ms);
    }

    if (statusSnapshot.cli) {
      const cli = statusSnapshot.cli;
      badgeCli.textContent = `CLI: ${cli.provider} · ${cli.model || "default"}`;
      badgeCli.classList.toggle("ok", !!cli.stream_ready);
      const readyText =
        cli.provider === "agy" && cli.agy_ready
          ? "agy 영구 스트리밍 준비됨"
          : cli.provider === "codex-app" && cli.codex_app_ready
            ? "Codex 영구 스트리밍 준비됨"
            : cli.stream_ready
              ? `${cli.provider} 준비됨`
              : `${cli.provider} 미연결`;
      $("cliStatusTag").textContent = readyText;
      $("cliStatusTag").classList.toggle("tag-green", !!cli.stream_ready);

      $("selectCliProvider").value = cli.provider;
      $("selectCliEffort").value = cli.effort || "low";
      $("selectDrawStyle").value = cli.style || "sketch";
      $("inputCustomCmd").value = cli.custom_cmd || "";
      $("customCmdWrap").classList.toggle("hidden", cli.provider !== "custom");
      populateModelsForProvider(cli.provider, cli.model);
    } else if (Array.isArray(statusSnapshot.models) && statusSnapshot.models.length) {
      populateModelsForProvider($("selectCliProvider").value);
    }

    if (statusSnapshot.stt_language) {
      $("selectSttLang").value = statusSnapshot.stt_language;
    }

    localMicActive = !!statusSnapshot.local_mic_active;
    updateOrbUI();
  }

  function appendFeedItem(utterance, source, state = "active") {
    const empty = transcriptFeed.querySelector(".empty-hint");
    if (empty) empty.remove();

    const item = document.createElement("div");
    item.className = `feed-item${state === "active" ? " active" : state === "queued" ? " queued" : ""}`;
    const srcLabel = source === "voice" ? "Nemotron 음성" : "스크립트 입력";
    const statLabel = state === "active" ? "그리는 중..." : state === "queued" ? "인식 완료 · 그리기 대기" : "완료";
    item.innerHTML = `
      <div class="feed-meta">
        <span>${srcLabel}</span>
        <span class="feed-meta-right">
          <button type="button" class="feed-fix-btn" title="오인식된 고유명사 수정 및 자동 기억">단어 교정</button>
          <span class="feed-stat">${statLabel}</span>
        </span>
      </div>
      <div class="feed-text"></div>
    `;
    const textEl = item.querySelector(".feed-text");
    textEl.textContent = utterance;
    item.dataset.rawText = utterance;

    const fixBtn = item.querySelector(".feed-fix-btn");
    fixBtn.addEventListener("click", () => {
      const existing = item.querySelector(".feed-fix-row");
      if (existing) {
        existing.remove();
        return;
      }
      const row = document.createElement("form");
      row.className = "feed-fix-row";
      row.innerHTML = `<input type="text" /><button type="submit" class="feed-fix-save">교정·기억</button>`;
      const inp = row.querySelector("input");
      inp.value = item.dataset.rawText || textEl.textContent || "";
      row.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const oldText = (item.dataset.rawText || "").trim();
        const newText = inp.value.trim();
        if (!newText || newText === oldText) {
          row.remove();
          return;
        }
        try {
          const res = await fetch("/api/glossary/correct-transcript", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ old_text: oldText, new_text: newText, update_board: true }),
          }).then((r) => r.json());
          item.dataset.rawText = newText;
          textEl.textContent = newText;
          row.remove();
          if (res.glossary) renderGlossary(res.glossary);
          if (res.board_updated > 0) {
            showToast(`발화 교정 완료 · 캔버스 ${res.board_updated}개 객체도 함께 수정됨`);
          }
        } catch (err) {
          showToast(`교정 저장 실패: ${err}`, true);
        }
      });
      item.appendChild(row);
      inp.focus();
      inp.select();
    });

    transcriptFeed.prepend(item);
    if (state === "active") {
      activeFeedCard = item;
    } else if (state === "queued") {
      queuedFeedCards.push(item);
    }
    return item;
  }

  function updateQueueBadge(count) {
    if (!queuePill) return;
    if (count > 0) {
      queuePill.textContent = `인식 대기 ${count}`;
      queuePill.classList.remove("hidden");
    } else {
      queuePill.classList.add("hidden");
    }
  }

  // WebSocket Connection
  function connectWS() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${location.host}/ws/session`;
    ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";

    ws.onopen = () => {
      updateOrbUI();
    };

    ws.onclose = () => {
      if (micActive) {
        micStreamer.stop();
        micActive = false;
      }
      updateOrbUI();
      clearTimeout(reconnectTimer);
      reconnectTimer = setTimeout(connectWS, 1800);
    };

    ws.onmessage = (ev) => {
      let msg;
      try {
        msg = JSON.parse(ev.data);
      } catch {
        return;
      }

      if (msg.type === "init") {
        if (msg.client_version && window.CLIENT_VERSION && msg.client_version !== window.CLIENT_VERSION) {
          location.reload();
          return;
        }
        applyStatus(msg.status);
        if (msg.glossary) {
          renderGlossary(msg.glossary);
        }
        if (Array.isArray(msg.ops) && msg.ops.length > 0) {
          renderer.loadSnapshot(msg.ops);
        }
        if (Array.isArray(msg.transcripts)) {
          transcriptFeed.innerHTML = "";
          if (msg.transcripts.length === 0) {
            transcriptFeed.innerHTML =
              '<div class="empty-hint">음성이나 텍스트를 입력하면 여기에 실시간 인식 내용과 CLI 응답 속도가 기록됩니다.</div>';
          } else {
            for (const t of msg.transcripts) {
              appendFeedItem(t, "voice", "done");
            }
          }
        }
      } else if (msg.type === "status") {
        applyStatus(msg);
      } else if (msg.type === "stt_partial") {
        const text = (msg.text || "").trim();
        if (text) {
          partialCaption.textContent = text;
          partialCaption.classList.remove("hidden");
          flushNowBtn.classList.remove("hidden");
        } else {
          partialCaption.textContent = "";
          partialCaption.classList.add("hidden");
          flushNowBtn.classList.add("hidden");
        }
      } else if (msg.type === "stt_final") {
        // Show newly recognized speech immediately even while CLI is still drawing the previous turn!
        if (msg.text && isDrawing) {
          appendFeedItem(msg.text, "voice", "queued");
        }
        partialCaption.textContent = "";
        partialCaption.classList.add("hidden");
        flushNowBtn.classList.add("hidden");
      } else if (msg.type === "queue_updated") {
        updateQueueBadge(msg.queued_count || 0);
      } else if (msg.type === "director_start") {
        isDrawing = true;
        updateOrbUI();
        updateQueueBadge(msg.queued_count || 0);
        renderer.setThinkingPreview(msg.utterance);
        // Promote/replace any queued voice cards that were coalesced into this turn
        if (msg.source === "voice" && queuedFeedCards.length > 0) {
          for (const qCard of queuedFeedCards) qCard.remove();
          queuedFeedCards = [];
        }
        appendFeedItem(msg.utterance, msg.source, "active");
      } else if (msg.type === "draw_op") {
        renderer.pushOp(msg.op, !!msg.instant);
        if (msg.select && msg.op?.id) {
          renderer.selectObject(msg.op.id, false);
        }
      } else if (msg.type === "director_done") {
        isDrawing = false;
        renderer.setThinkingPreview(null);
        updateQueueBadge(msg.queued_count || 0);
        updateOrbUI();
        if (activeFeedCard) {
          activeFeedCard.classList.remove("active");
          const m = msg.metrics || {};
          const stat = [];
          if (m.first_op_ms) stat.push(`첫 도형 ${(m.first_op_ms / 1000).toFixed(2)}s`);
          if (m.ops_count != null) stat.push(`${m.ops_count} ops`);
          activeFeedCard.querySelector(".feed-stat").textContent = stat.join(" · ") || "완료";
          activeFeedCard = null;
        }
      } else if (msg.type === "glossary_updated") {
        if (msg.glossary) {
          renderGlossary(msg.glossary);
        }
        if (Array.isArray(msg.learned) && msg.learned.length > 0) {
          const summary = msg.learned.map((p) => `"${p.wrong}" → "${p.right}"`).join(", ");
          showToast(`고유명사 기억됨: ${summary} (이후 자동 반영)`);
        }
      } else if (msg.type === "error") {
        isDrawing = false;
        renderer.setThinkingPreview(null);
        updateOrbUI();
        showToast(msg.message || "오류가 발생했습니다.", true);
      }
    };
  }

  function wsSend(obj) {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(obj));
      return true;
    }
    showToast("서버 WebSocket에 연결되어 있지 않습니다.", true);
    return false;
  }

  // Mic Toggle (Browser PCM16 or Local sounddevice)
  async function toggleMic() {
    const mode = $("selectMicSource").value;
    const lang = $("selectSttLang").value;

    if (mode === "local") {
      if (localMicActive) {
        wsSend({ type: "local_mic_stop" });
      } else {
        const devVal = $("selectLocalDevice").value;
        wsSend({
          type: "local_mic_start",
          device_id: devVal === "" ? null : Number(devVal),
        });
      }
      return;
    }

    if (micActive) {
      micStreamer.stop();
      micActive = false;
      wsSend({ type: "mic_stop" });
      updateOrbUI();
    } else {
      try {
        wsSend({ type: "mic_start", language: lang, auto_draw: true });
        await micStreamer.start();
        micActive = true;
        updateOrbUI();
      } catch {
        micActive = false;
        updateOrbUI();
      }
    }
  }

  // Script Player
  function parseScriptLines() {
    const raw = $("scriptTextarea").value;
    return raw
      .split(/\n+/)
      .map((l) => l.trim())
      .filter((l) => l.length > 0);
  }

  function renderScriptBeats() {
    scriptBeats = parseScriptLines();
    const list = $("scriptBeatList");
    list.innerHTML = "";
    $("scriptProgressLabel").textContent = `${Math.min(scriptIndex, scriptBeats.length)} / ${scriptBeats.length}`;

    scriptBeats.forEach((line, idx) => {
      const div = document.createElement("div");
      div.className = "beat-item";
      if (idx < scriptIndex) div.classList.add("done");
      else if (idx === scriptIndex) div.classList.add("current");
      div.innerHTML = `<span class="beat-num">${idx + 1}</span><span></span>`;
      div.querySelector("span:last-child").textContent = line;
      div.addEventListener("click", () => {
        scriptIndex = idx;
        stepScriptBeat();
      });
      list.appendChild(div);
    });
  }

  function stepScriptBeat() {
    scriptBeats = parseScriptLines();
    if (scriptIndex >= scriptBeats.length) {
      stopScriptPlay();
      showToast("대본의 모든 구간을 그렸습니다.");
      return false;
    }
    const line = scriptBeats[scriptIndex];
    wsSend({ type: "prompt", text: line, source: "script" });
    scriptIndex++;
    renderScriptBeats();
    return true;
  }

  function stopScriptPlay() {
    scriptPlaying = false;
    clearTimeout(scriptTimer);
    scriptTimer = null;
    $("btnScriptPlay").textContent = "자동 재생";
    $("btnScriptPlay").classList.remove("recording");
  }

  function scheduleNextBeat() {
    if (!scriptPlaying) return;
    const delayMs = Number($("scriptInterval").value) * 1000;
    scriptTimer = setTimeout(() => {
      if (!scriptPlaying) return;
      if (isDrawing) {
        // Wait politely until current CLI turn completes
        scriptTimer = setTimeout(scheduleNextBeat, 700);
        return;
      }
      if (stepScriptBeat() && scriptIndex < scriptBeats.length) {
        scheduleNextBeat();
      } else {
        stopScriptPlay();
      }
    }, delayMs);
  }

  function toggleScriptPlay() {
    if (scriptPlaying) {
      stopScriptPlay();
      return;
    }
    scriptBeats = parseScriptLines();
    if (!scriptBeats.length) {
      showToast("대본을 먼저 입력해 주세요.", true);
      return;
    }
    if (scriptIndex >= scriptBeats.length) {
      scriptIndex = 0;
    }
    scriptPlaying = true;
    $("btnScriptPlay").textContent = "일시 정지";
    $("btnScriptPlay").classList.add("recording");
    if (stepScriptBeat() && scriptIndex < scriptBeats.length) {
      scheduleNextBeat();
    } else {
      stopScriptPlay();
    }
  }

  // Load Demos & Local Audio Devices
  async function loadInitialMeta() {
    try {
      const [demoRes, devRes] = await Promise.all([
        fetch("/api/demos").then((r) => r.json()),
        fetch("/api/audio-devices").then((r) => r.json()),
      ]);

      demoScripts = demoRes.scripts || [];
      const sel = $("selectDemoScript");
      sel.innerHTML = "";
      for (const s of demoScripts) {
        const opt = document.createElement("option");
        opt.value = s.id;
        opt.textContent = s.title;
        sel.appendChild(opt);
      }
      if (demoScripts.length) {
        $("scriptTextarea").value = demoScripts[0].lines.join("\n\n");
        $("scriptInterval").value = demoScripts[0].interval_sec || 7;
        $("scriptIntervalVal").textContent = `${Number($("scriptInterval").value).toFixed(1)}초`;
        renderScriptBeats();
      }

      const devSel = $("selectLocalDevice");
      devSel.innerHTML = '<option value="">시스템 기본 마이크</option>';
      for (const d of devRes.devices || []) {
        const opt = document.createElement("option");
        opt.value = String(d.id);
        opt.textContent = `${d.name}${d.is_default ? " (기본)" : ""}`;
        devSel.appendChild(opt);
      }
    } catch (err) {
      console.warn("Meta fetch error:", err);
    }
  }

  // Event Wiring
  orbMicBtn.addEventListener("click", toggleMic);
  dockMicBtn.addEventListener("click", toggleMic);
  panelMicBtn.addEventListener("click", toggleMic);

  flushNowBtn.addEventListener("click", () => wsSend({ type: "mic_flush" }));

  $("quickPromptForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const input = $("quickPromptInput");
    const txt = input.value.trim();
    if (!txt) return;
    wsSend({ type: "prompt", text: txt, source: "script" });
    input.value = "";
  });

  // Panel tabs
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-pane").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $(`pane-${btn.dataset.tab}`).classList.add("active");
    });
  });

  // Theme chips
  document.querySelectorAll(".icon-chip[data-theme]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const theme = btn.dataset.theme;
      document.querySelectorAll(".icon-chip[data-theme]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      document.body.className = document.body.className.replace(/theme-\w+/g, "").trim();
      document.body.classList.add(`theme-${theme}`);
      renderer.setTheme(theme);
    });
  });

  // Broadcast & Panel Toggle
  function toggleBroadcast(force) {
    const next = typeof force === "boolean" ? force : !document.body.classList.contains("broadcast-mode");
    document.body.classList.toggle("broadcast-mode", next);
    $("btnExitBroadcast").classList.toggle("hidden", !next);
    setTimeout(() => window.dispatchEvent(new Event("resize")), 220);
  }

  $("btnBroadcast").addEventListener("click", () => toggleBroadcast(true));
  $("btnExitBroadcast").addEventListener("click", () => toggleBroadcast(false));
  $("btnTogglePanel").addEventListener("click", () => {
    $("studioPanel").classList.toggle("collapsed");
    setTimeout(() => window.dispatchEvent(new Event("resize")), 220);
  });

  window.addEventListener("keydown", (e) => {
    const inInput = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName);
    if (e.key === "Escape") {
      if (!inlineTextEditor.classList.contains("hidden")) {
        closeInlineCanvasEditor();
        return;
      }
      if (document.body.classList.contains("broadcast-mode")) {
        toggleBroadcast(false);
        return;
      }
      if (!inInput && renderer && renderer.tool !== "select") {
        renderer.setTool("select");
        return;
      }
      if (!inInput && selectedObjId) {
        renderer.clearSelection();
      }
    } else if (!inInput && !e.ctrlKey && !e.metaKey && !e.altKey) {
      const k = e.key.toLowerCase();
      const toolShortcutMap = {
        v: "select",
        p: "pen",
        l: "line",
        c: "curve",
        a: "arrow",
        r: "rect",
        o: "ellipse",
        t: "text",
      };
      if (toolShortcutMap[k]) {
        e.preventDefault();
        renderer.setTool(toolShortcutMap[k]);
        return;
      }
      if (k === "f") {
        toggleBroadcast();
        return;
      }
      if (selectedObjId && (e.key === "Delete" || e.key === "Backspace")) {
        e.preventDefault();
        const target = selectedIsGroup && selectedGroupName ? selectedGroupName : selectedObjId;
        wsSend({ type: "delete_object", id: target, is_group: selectedIsGroup && !!selectedGroupName });
        renderer.clearSelection();
        return;
      }
      if (selectedObjId && (e.key === "Enter" || e.key === "F2")) {
        e.preventDefault();
        const info = renderer.getSelectionInfo();
        if (info) openInlineCanvasEditor(info);
        return;
      }
      if (selectedObjId && ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) {
        e.preventDefault();
        const step = e.shiftKey ? 40 : 10;
        const dx = e.key === "ArrowLeft" ? -step : e.key === "ArrowRight" ? step : 0;
        const dy = e.key === "ArrowUp" ? -step : e.key === "ArrowDown" ? step : 0;
        const selItems = renderer.getSelectedItems();
        for (const it of selItems) renderer._instantUpdateTargets.add(it.id);
        const target = selectedIsGroup && selectedGroupName ? selectedGroupName : selectedObjId;
        wsSend({ type: "update_object", id: target, is_group: selectedIsGroup && !!selectedGroupName, patch: { dx, dy }, learn_glossary: false });
      }
    } else if (e.altKey && (e.key === "m" || e.key === "M")) {
      e.preventDefault();
      toggleMic();
    }
  });

  function describeOpShort(op) {
    if (op.op === "text") return op.text || "text";
    if (op.op === "section") return op.title || "section";
    return op.text || op.label || op.op;
  }

  function toHexColor(c) {
    if (typeof c === "string" && /^#[0-9a-fA-F]{6}$/.test(c.trim())) return c.trim();
    return "#18181b";
  }

  function syncCanvasSelectionUI(info) {
    if (!info) {
      selectedObjId = null;
      selectedIsGroup = false;
      selectedGroupName = "";
      canvasSelectionBar.classList.add("hidden");
      $("objEditBox").classList.add("hidden");
      if (inlineEditingId) closeInlineCanvasEditor();
      renderObjectInspector(renderer.rawOps);
      return;
    }

    selectedObjId = info.id;
    selectedIsGroup = !!info.isGroup;
    selectedGroupName = info.group || "";

    // Update floating selection toolbar
    selBarId.textContent = info.isGroup
      ? `group:${info.group} (${info.count})`
      : `#${info.id}`;
    if (info.group) {
      selBarGroupBtn.classList.remove("hidden");
      selBarGroupBtn.classList.toggle("active", !!info.isGroup);
      selBarGroupBtn.textContent = info.isGroup ? "개별 선택" : "그룹 전체";
    } else {
      selBarGroupBtn.classList.add("hidden");
    }
    const op = info.op || {};
    const isSingleLineOrArrow = !info.isGroup && (op.op === "line" || op.op === "arrow");
    selBarArrowBtn.classList.toggle("hidden", !isSingleLineOrArrow);
    if (isSingleLineOrArrow) {
      selBarArrowBtn.classList.toggle("active", op.op === "arrow");
      selBarArrowBtn.textContent = op.op === "arrow" ? "화살촉 ON" : "화살촉 OFF";
      const curvedNow =
        (typeof op.cpx === "number" && typeof op.cpy === "number" &&
          Math.hypot(op.cpx - (op.x1 + op.x2) / 2, op.cpy - (op.y1 + op.y2) / 2) > 3) ||
        Math.abs(op.curve || 0) > 3;
      selBarStraightBtn.classList.toggle("hidden", !curvedNow);
    } else {
      selBarStraightBtn.classList.add("hidden");
    }

    const supportsDash = !info.isGroup && ["line", "arrow", "rect"].includes(op.op);
    selBarDashBtn.classList.toggle("hidden", !supportsDash);
    if (supportsDash) {
      selBarDashBtn.classList.toggle("active", !!op.dashed);
      selBarDashBtn.textContent = op.dashed ? "점선 ON" : "점선";
    }

    selBarColor.value = toHexColor(op.color || op.stroke || "#18181b");
    canvasSelectionBar.classList.remove("hidden");

    // Keep side panel object edit box synchronized
    $("objEditTargetLabel").textContent = info.isGroup
      ? `group:${info.group} (${info.count}개)`
      : op.group
        ? `#${info.id} (group: ${op.group})`
        : `#${info.id} · ${op.op}`;
    if (document.activeElement !== $("objEditText")) {
      $("objEditText").value = op.op === "section" ? op.title || "" : op.text || "";
    }
    $("objEditColor").value = toHexColor(op.color || op.stroke || "#18181b");
    $("objEditBox").classList.remove("hidden");

    positionCanvasOverlays();
    renderObjectInspector(renderer.rawOps);
  }

  function positionCanvasOverlays() {
    if (!renderer) return;
    const info = renderer.getSelectionInfo();
    if (!info) {
      canvasSelectionBar.classList.add("hidden");
      return;
    }
    const stageW = stageWrap.clientWidth;
    const stageH = stageWrap.clientHeight;
    const rect = info.screenRect;

    // Position floating selection bar above object (or below if near top HUD)
    const barW = canvasSelectionBar.offsetWidth || 260;
    const barH = canvasSelectionBar.offsetHeight || 34;
    const idealLeft = rect.left + rect.width / 2 - barW / 2;
    const clampedLeft = Math.max(12, Math.min(stageW - barW - 12, idealLeft));
    let idealTop = rect.top - barH - 16;
    if (idealTop < 88) {
      idealTop = rect.bottom + 16;
    }
    const clampedTop = Math.max(14, Math.min(stageH - barH - 86, idealTop));
    canvasSelectionBar.style.left = `${Math.round(clampedLeft)}px`;
    canvasSelectionBar.style.top = `${Math.round(clampedTop)}px`;

    // Reposition inline text editor if open
    if (inlineEditingId && !inlineTextEditor.classList.contains("hidden")) {
      const edW = inlineTextEditor.offsetWidth || 320;
      const edH = inlineTextEditor.offsetHeight || 72;
      const edLeft = Math.max(14, Math.min(stageW - edW - 14, rect.left + rect.width / 2 - edW / 2));
      const edTop = Math.max(70, Math.min(stageH - edH - 88, rect.top + rect.height / 2 - edH / 2));
      inlineTextEditor.style.left = `${Math.round(edLeft)}px`;
      inlineTextEditor.style.top = `${Math.round(edTop)}px`;
    }
  }

  function openInlineCanvasEditor(info) {
    if (!info || !info.op) return;
    inlinePlacePos = null;
    inlineEditingId = info.id;
    const op = info.op;
    inlineTextInput.placeholder = "텍스트 수정 (고유명사 오인식 자동 학습)...";
    if (inlineEditorHint) inlineEditorHint.textContent = "Enter: 수정 적용 + 고유명사 자동 기억 · Esc: 취소";
    inlineTextInput.value = op.op === "section" ? op.title || "" : op.text || "";
    inlineTextEditor.classList.remove("hidden");
    positionCanvasOverlays();
    setTimeout(() => {
      inlineTextInput.focus();
      inlineTextInput.select();
    }, 0);
  }

  function openInlineNewText(pos) {
    inlineEditingId = null;
    inlinePlacePos = pos;
    inlineTextInput.placeholder = "새 텍스트 입력 후 Enter...";
    if (inlineEditorHint) inlineEditorHint.textContent = "Enter: 캔버스에 텍스트 추가 · Esc: 취소";
    inlineTextInput.value = "";
    inlineTextEditor.classList.remove("hidden");
    const stageW = stageWrap.clientWidth;
    const stageH = stageWrap.clientHeight;
    const edW = inlineTextEditor.offsetWidth || 320;
    const edH = inlineTextEditor.offsetHeight || 72;
    const edLeft = Math.max(14, Math.min(stageW - edW - 14, pos.screenX - 20));
    const edTop = Math.max(70, Math.min(stageH - edH - 88, pos.screenY - edH / 2));
    inlineTextEditor.style.left = `${Math.round(edLeft)}px`;
    inlineTextEditor.style.top = `${Math.round(edTop)}px`;
    setTimeout(() => inlineTextInput.focus(), 0);
  }

  function closeInlineCanvasEditor() {
    inlineEditingId = null;
    inlinePlacePos = null;
    inlineTextEditor.classList.add("hidden");
  }

  function commitInlineCanvasEditor() {
    const newTxt = inlineTextInput.value.trim();
    if (inlinePlacePos) {
      const pos = inlinePlacePos;
      closeInlineCanvasEditor();
      if (!newTxt) return;
      wsSend({
        type: "add_op",
        op: {
          op: "text",
          x: pos.wx,
          y: pos.wy,
          text: newTxt,
          size: 26,
          color: pos.color || renderer.drawColor || "#18181b",
          bold: false,
          align: "left",
          valign: "middle",
        },
        instant: true,
        select: true,
      });
      renderer.setTool("select");
      return;
    }
    if (!inlineEditingId) return;
    const oid = inlineEditingId;
    const targetOp = renderer.rawOps.find((o) => String(o.id) === oid);
    closeInlineCanvasEditor();
    if (!targetOp || !newTxt) return;
    const oldTxt = targetOp.op === "section" ? (targetOp.title || "") : (targetOp.text || "");
    if (newTxt === oldTxt) return;
    renderer._instantUpdateTargets.add(oid);
    const patch = targetOp.op === "section" ? { title: newTxt } : { text: newTxt };
    wsSend({ type: "update_object", id: oid, is_group: false, patch, learn_glossary: true });
  }

  function renderGlossary(data) {
    if (!data) return;
    glossaryState = {
      auto_learn: data.auto_learn !== false,
      entries: Array.isArray(data.entries) ? data.entries : [],
    };
    const entries = glossaryState.entries;
    $("chkAutoLearnGlossary").checked = glossaryState.auto_learn;
    $("glossaryCountTag").textContent = `${entries.length}개`;
    const badge = $("glossaryTabBadge");
    if (badge) {
      badge.textContent = String(entries.length);
      badge.classList.toggle("hidden", entries.length === 0);
    }

    const list = $("glossaryList");
    if (!list) return;
    list.innerHTML = "";
    if (!entries.length) {
      list.innerHTML =
        '<div class="empty-hint">등록되거나 자동 학습된 고유명사가 아직 없습니다.<br/>캔버스 글자를 더블클릭해 수정하면 여기에 자동 기록됩니다.</div>';
      return;
    }

    for (const entry of entries) {
      const row = document.createElement("div");
      row.className = "glossary-row";
      const main = document.createElement("div");
      main.className = "glossary-main";

      const canonEl = document.createElement("div");
      canonEl.className = "glossary-canon";
      canonEl.textContent = entry.canonical;
      main.appendChild(canonEl);

      if (Array.isArray(entry.aliases) && entry.aliases.length > 0) {
        const aliasWrap = document.createElement("div");
        aliasWrap.className = "glossary-aliases";
        for (const a of entry.aliases) {
          const chip = document.createElement("span");
          chip.className = "glossary-alias-chip";
          chip.textContent = a;
          aliasWrap.appendChild(chip);
        }
        main.appendChild(aliasWrap);
      }
      if (entry.note) {
        const noteEl = document.createElement("div");
        noteEl.className = "glossary-note";
        noteEl.textContent = entry.note;
        main.appendChild(noteEl);
      }

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "obj-mini-del";
      delBtn.title = "용어 삭제";
      delBtn.textContent = "×";
      delBtn.addEventListener("click", async () => {
        try {
          const res = await fetch(`/api/glossary/${encodeURIComponent(entry.id)}`, { method: "DELETE" }).then((r) => r.json());
          if (res.glossary) renderGlossary(res.glossary);
          showToast(`용어 삭제됨: ${entry.canonical}`);
        } catch (err) {
          showToast(`삭제 실패: ${err}`, true);
        }
      });

      row.appendChild(main);
      row.appendChild(delBtn);
      list.appendChild(row);
    }
  }

  function openObjectEditor(op) {
    if (!op || !op.id) return;
    renderer.selectObject(op.id, false);
    renderer.focusObject(String(op.id));
  }

  function closeObjectEditor() {
    renderer.clearSelection();
  }

  function renderObjectInspector(ops) {
    const list = $("objectList");
    if (!list) return;
    $("objCountBadge").textContent = `${ops.length}개`;

    if (selectedObjId && !ops.some((o) => String(o.id) === selectedObjId)) {
      selectedObjId = null;
      renderer.highlightedObjectId = null;
      $("objEditBox").classList.add("hidden");
    }

    list.innerHTML = "";
    if (!ops.length) {
      list.innerHTML = '<div class="empty-hint">그려진 객체가 없습니다.</div>';
      return;
    }

    // Show newest objects first so recent drawings are immediately reachable
    const reversed = [...ops].reverse();
    for (const op of reversed) {
      const oid = String(op.id || "");
      const row = document.createElement("div");
      row.className = `obj-row${selectedObjId === oid ? " selected" : ""}`;
      const grpHtml = op.group ? `<span class="obj-grp-pill">${op.group}</span>` : "";
      row.innerHTML = `
        <span class="obj-id-pill">#${oid}</span>
        ${grpHtml}
        <span class="obj-desc"></span>
        <div class="obj-row-actions">
          <button type="button" class="obj-mini-del" title="이 객체 삭제">×</button>
        </div>
      `;
      row.querySelector(".obj-desc").textContent = `${op.op}: ${describeOpShort(op)}`;
      row.addEventListener("mouseenter", () => {
        renderer.highlightedObjectId = oid;
      });
      row.addEventListener("mouseleave", () => {
        renderer.highlightedObjectId = selectedObjId;
      });
      row.addEventListener("click", (ev) => {
        if (ev.target.closest(".obj-mini-del")) return;
        openObjectEditor(op);
      });
      row.querySelector(".obj-mini-del").addEventListener("click", (ev) => {
        ev.stopPropagation();
        wsSend({ type: "delete_object", id: oid });
      });
      list.appendChild(row);
    }
  }

  function toggleObjectIdsOverlay() {
    renderer.showObjectIds = !renderer.showObjectIds;
    $("btnToggleIds").classList.toggle("active", renderer.showObjectIds);
    $("btnPanelToggleIds").textContent = renderer.showObjectIds ? "ID 숨기기" : "ID 표시";
  }

  // Floating Left Whiteboard Drawing Toolbar Events
  function syncDrawToolbarUI(activeTool) {
    document.querySelectorAll(".draw-tool-btn[data-tool]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tool === activeTool);
    });
  }

  document.querySelectorAll(".draw-tool-btn[data-tool]").forEach((btn) => {
    btn.addEventListener("click", () => {
      renderer.setTool(btn.dataset.tool);
    });
  });

  function setDrawColor(hex) {
    renderer.drawColor = hex;
    $("drawCustomColor").value = toHexColor(hex);
    document.querySelectorAll(".draw-swatch").forEach((sw) => {
      sw.classList.toggle("active", sw.dataset.color?.toLowerCase() === hex.toLowerCase());
    });
  }

  document.querySelectorAll(".draw-swatch").forEach((sw) => {
    sw.addEventListener("click", () => setDrawColor(sw.dataset.color));
  });
  $("drawCustomColor").addEventListener("input", (e) => setDrawColor(e.target.value));

  const widthPresets = [
    { w: 2.0, dot: 5, label: "얇게 2px" },
    { w: 3.5, dot: 7, label: "보통 3.5px" },
    { w: 6.0, dot: 11, label: "굵게 6px" },
  ];
  let widthPresetIdx = 1;
  $("btnDrawWidth").addEventListener("click", () => {
    widthPresetIdx = (widthPresetIdx + 1) % widthPresets.length;
    const preset = widthPresets[widthPresetIdx];
    renderer.drawWidth = preset.w;
    const dot = $("drawWidthDot");
    dot.style.width = `${preset.dot}px`;
    dot.style.height = `${preset.dot}px`;
    $("btnDrawWidth").title = `선 굵기 전환 (${preset.label})`;
  });

  $("btnDrawFill").addEventListener("click", () => {
    renderer.drawFill = !renderer.drawFill;
    $("btnDrawFill").classList.toggle("active", renderer.drawFill);
  });

  $("btnDrawDashed").addEventListener("click", () => {
    renderer.drawDashed = !renderer.drawDashed;
    $("btnDrawDashed").classList.toggle("active", renderer.drawDashed);
  });

  // Floating Canvas Selection Bar & Inline Text Editor Events
  selBarGroupBtn.addEventListener("click", () => {
    renderer.toggleGroupSelection();
  });
  selBarArrowBtn.addEventListener("click", () => {
    if (!selectedObjId) return;
    const targetOp = renderer.rawOps.find((o) => String(o.id) === selectedObjId);
    if (!targetOp || (targetOp.op !== "line" && targetOp.op !== "arrow")) return;
    renderer._instantUpdateTargets.add(selectedObjId);
    const nextOp = targetOp.op === "arrow" ? "line" : "arrow";
    wsSend({ type: "update_object", id: selectedObjId, is_group: false, patch: { op: nextOp }, learn_glossary: false });
  });
  selBarStraightBtn.addEventListener("click", () => {
    if (!selectedObjId) return;
    renderer._instantUpdateTargets.add(selectedObjId);
    wsSend({ type: "update_object", id: selectedObjId, is_group: false, patch: { straighten: true }, learn_glossary: false });
  });
  selBarDashBtn.addEventListener("click", () => {
    if (!selectedObjId) return;
    const targetOp = renderer.rawOps.find((o) => String(o.id) === selectedObjId);
    if (!targetOp) return;
    renderer._instantUpdateTargets.add(selectedObjId);
    wsSend({ type: "update_object", id: selectedObjId, is_group: false, patch: { dashed: !targetOp.dashed }, learn_glossary: false });
  });
  selBarColor.addEventListener("input", (e) => {
    if (!selectedObjId) return;
    const newCol = e.target.value;
    const targetOp = renderer.rawOps.find((o) => String(o.id) === selectedObjId);
    const selItems = renderer.getSelectedItems();
    for (const it of selItems) renderer._instantUpdateTargets.add(it.id);
    const isGrp = selectedIsGroup && !!selectedGroupName;
    const target = isGrp ? selectedGroupName : selectedObjId;
    const patch = !isGrp && targetOp && ["text", "section", "highlight"].includes(targetOp.op)
      ? { color: newCol }
      : { color: newCol };
    wsSend({ type: "update_object", id: target, is_group: isGrp, patch, learn_glossary: false });
  });
  $("selBarEditBtn").addEventListener("click", () => {
    const info = renderer.getSelectionInfo();
    if (info) openInlineCanvasEditor(info);
  });
  $("selBarDeleteBtn").addEventListener("click", () => {
    if (!selectedObjId) return;
    const isGrp = selectedIsGroup && !!selectedGroupName;
    const target = isGrp ? selectedGroupName : selectedObjId;
    wsSend({ type: "delete_object", id: target, is_group: isGrp });
    renderer.clearSelection();
  });

  $("inlineTextSave").addEventListener("click", commitInlineCanvasEditor);
  $("inlineTextCancel").addEventListener("click", closeInlineCanvasEditor);
  inlineTextInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      commitInlineCanvasEditor();
    } else if (e.key === "Escape") {
      e.preventDefault();
      closeInlineCanvasEditor();
    }
  });

  // Glossary panel actions
  $("chkAutoLearnGlossary").addEventListener("change", async (e) => {
    try {
      const res = await fetch("/api/glossary/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ auto_learn: e.target.checked }),
      }).then((r) => r.json());
      renderGlossary(res);
      showToast(e.target.checked ? "고유명사 자동 학습 켜짐" : "고유명사 자동 학습 꺼짐");
    } catch (err) {
      showToast(`설정 변경 실패: ${err}`, true);
    }
  });

  $("glossaryAddForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const canonical = $("inputGlossaryCanonical").value.trim();
    if (!canonical) {
      showToast("정확한 고유명사를 입력해 주세요.", true);
      return;
    }
    const aliasesRaw = $("inputGlossaryAliases").value.trim();
    const aliases = aliasesRaw
      ? aliasesRaw.split(/[,/|\n]+/).map((s) => s.trim()).filter(Boolean)
      : [];
    const note = $("inputGlossaryNote").value.trim();
    const replaceOnBoard = $("chkGlossaryReplaceBoard").checked;
    try {
      const res = await fetch("/api/glossary", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ canonical, aliases, note, replace_on_board: replaceOnBoard }),
      }).then((r) => r.json());
      if (res.glossary) renderGlossary(res.glossary);
      $("inputGlossaryCanonical").value = "";
      $("inputGlossaryAliases").value = "";
      $("inputGlossaryNote").value = "";
      const extra = res.board_updated > 0 ? ` · 보드 ${res.board_updated}개 즉시 반영` : "";
      showToast(`용어 등록됨: "${canonical}"${extra}`);
    } catch (err) {
      showToast(`용어 등록 실패: ${err}`, true);
    }
  });

  // Canvas dock actions
  $("btnToggleIds").addEventListener("click", toggleObjectIdsOverlay);
  $("btnPanelToggleIds").addEventListener("click", toggleObjectIdsOverlay);
  $("btnCloseObjEdit").addEventListener("click", closeObjectEditor);
  $("btnApplyObjEdit").addEventListener("click", () => {
    if (!selectedObjId) return;
    const targetOp = renderer.rawOps.find((o) => String(o.id) === selectedObjId);
    const patch = {};
    const newTxt = $("objEditText").value.trim();
    const newCol = $("objEditColor").value;
    if (newTxt) {
      if (targetOp?.op === "section") patch.title = newTxt;
      else patch.text = newTxt;
    }
    if (newCol) {
      if (targetOp && ["text", "section", "highlight"].includes(targetOp.op)) patch.color = newCol;
      else patch.stroke = newCol;
    }
    renderer._instantUpdateTargets.add(selectedObjId);
    wsSend({ type: "update_object", id: selectedObjId, patch, learn_glossary: true });
  });
  $("btnDeleteSelectedObj").addEventListener("click", () => {
    if (!selectedObjId) return;
    const isGrp = selectedIsGroup && !!selectedGroupName;
    const target = isGrp ? selectedGroupName : selectedObjId;
    wsSend({ type: "delete_object", id: target, is_group: isGrp });
    closeObjectEditor();
  });
  document.querySelectorAll("[data-nudge]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!selectedObjId) return;
      const [dx, dy] = btn.dataset.nudge.split(",").map(Number);
      const selItems = renderer.getSelectedItems();
      for (const it of selItems) renderer._instantUpdateTargets.add(it.id);
      const isGrp = selectedIsGroup && !!selectedGroupName;
      const target = isGrp ? selectedGroupName : selectedObjId;
      wsSend({ type: "update_object", id: target, is_group: isGrp, patch: { dx, dy }, learn_glossary: false });
    });
  });
  document.querySelectorAll("[data-scale]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!selectedObjId) return;
      const scale = Number(btn.dataset.scale);
      const selItems = renderer.getSelectedItems();
      for (const it of selItems) renderer._instantUpdateTargets.add(it.id);
      const isGrp = selectedIsGroup && !!selectedGroupName;
      const target = isGrp ? selectedGroupName : selectedObjId;
      wsSend({ type: "update_object", id: target, is_group: isGrp, patch: { scale }, learn_glossary: false });
    });
  });

  btnResumeFollow.addEventListener("click", () => renderer.setAutoFollow(true));
  btnZoomReset.addEventListener("click", () => renderer.resetZoom());
  $("btnReplay").addEventListener("click", () => renderer.replayAll());
  $("btnExportPng").addEventListener("click", () => renderer.exportPNG());
  $("btnExportSvg").addEventListener("click", () => renderer.exportSVG());
  $("btnClearBoard").addEventListener("click", () => {
    editorDirty = false;
    stopScriptPlay();
    scriptIndex = 0;
    renderScriptBeats();
    wsSend({ type: "clear" });
  });

  // Mic source & language
  $("selectMicSource").addEventListener("change", (e) => {
    $("localDeviceWrap").classList.toggle("hidden", e.target.value !== "local");
  });

  $("selectSttLang").addEventListener("change", async (e) => {
    await fetch("/api/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ stt_language: e.target.value }),
    });
    showToast(`Nemotron 인식 언어: ${e.target.value}`);
  });

  $("selectSttChunk").addEventListener("change", async (e) => {
    const ms = Number(e.target.value);
    showToast(`Nemotron ${ms}ms 모델로 전환 중...`);
    try {
      const res = await fetch("/api/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ stt_chunk_ms: ms }),
      }).then((r) => r.json());
      applyStatus(res);
      if (micActive) {
        wsSend({ type: "mic_start", language: $("selectSttLang").value, auto_draw: true });
      }
      showToast(`Nemotron ${ms}ms 초저지연 모델 적용 완료!`);
    } catch (err) {
      showToast(`STT 모델 전환 실패: ${err}`, true);
    }
  });

  // Built-in Korean WAV Nemotron test & Instant 0s Showcase
  $("btnTestKoWav").addEventListener("click", async () => {
    showToast("Nemotron 3.5 한국어 스트리밍 테스트 실행 중...");
    try {
      const res = await fetch("/api/stt/test-ko?draw=true", { method: "POST" }).then((r) => r.json());
      showToast(`인식 완료 (${res.infer_sec}s, RTF ${res.rtf}): ${res.text.slice(0, 32)}...`);
    } catch (err) {
      showToast(`WAV 테스트 실패: ${err}`, true);
    }
  });

  $("btnInstantShowcase").addEventListener("click", async () => {
    editorDirty = false;
    renderer.setAutoFollow(true);
    await fetch("/api/demos/instant-showcase?clear_first=true&pacing_ms=85", { method: "POST" });
  });

  // Script player controls
  $("selectDemoScript").addEventListener("change", (e) => {
    const found = demoScripts.find((s) => s.id === e.target.value);
    if (found) {
      stopScriptPlay();
      scriptIndex = 0;
      $("scriptTextarea").value = found.lines.join("\n\n");
      $("scriptInterval").value = found.interval_sec || 7;
      $("scriptIntervalVal").textContent = `${Number($("scriptInterval").value).toFixed(1)}초`;
      renderScriptBeats();
    }
  });
  $("scriptTextarea").addEventListener("input", () => renderScriptBeats());
  $("scriptInterval").addEventListener("input", (e) => {
    $("scriptIntervalVal").textContent = `${Number(e.target.value).toFixed(1)}초`;
  });
  $("btnScriptPlay").addEventListener("click", toggleScriptPlay);
  $("btnScriptStep").addEventListener("click", () => stepScriptBeat());
  $("btnScriptReset").addEventListener("click", () => {
    stopScriptPlay();
    scriptIndex = 0;
    renderScriptBeats();
  });

  // NDJSON editor controls
  ndjsonEditor.addEventListener("input", () => {
    editorDirty = true;
  });
  $("btnRunNdjson").addEventListener("click", () => {
    const txt = ndjsonEditor.value.trim();
    if (!txt) return;
    editorDirty = false;
    renderer.setAutoFollow(true);
    wsSend({ type: "run_ndjson", ndjson: txt, clear_first: true, pacing_ms: 45 });
  });
  $("btnAppendNdjson").addEventListener("click", () => {
    const txt = ndjsonEditor.value.trim();
    if (!txt) return;
    editorDirty = false;
    wsSend({ type: "run_ndjson", ndjson: txt, clear_first: false, pacing_ms: 45 });
  });
  $("btnCopyNdjson").addEventListener("click", async () => {
    await navigator.clipboard.writeText(ndjsonEditor.value);
    showToast("NDJSON 드로잉 스크립트를 복사했습니다.");
  });
  $("btnDownloadJsonl").addEventListener("click", () => {
    const blob = new Blob([ndjsonEditor.value], { type: "application/x-ndjson;charset=utf-8" });
    const a = document.createElement("a");
    a.download = `live-sketch-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.jsonl`;
    a.href = URL.createObjectURL(blob);
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1500);
  });
  $("inputLoadJsonl").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const text = await file.text();
    ndjsonEditor.value = text;
    editorDirty = false;
    renderer.setAutoFollow(true);
    wsSend({ type: "run_ndjson", ndjson: text, clear_first: true, pacing_ms: 45 });
    e.target.value = "";
  });

  // Settings controls
  $("selectCliProvider").addEventListener("change", (e) => {
    const prov = e.target.value;
    $("customCmdWrap").classList.toggle("hidden", prov !== "custom");
    populateModelsForProvider(prov);
  });

  $("selectCliEffort").addEventListener("change", (e) => {
    // Keep agy model variant synced when effort dropdown changes
    if ($("selectCliProvider").value === "agy") {
      const sel = $("selectCliModel");
      const cur = sel.value;
      const eff = e.target.value;
      const next = cur.replace(/-(low|medium|high|xhigh)$/, `-${eff}`);
      if ([...sel.options].some((o) => o.value === next)) {
        sel.value = next;
      }
    }
  });

  $("selectCliModel").addEventListener("change", (e) => {
    if ($("selectCliProvider").value === "agy") {
      const m = e.target.value.match(/-(low|medium|high|xhigh)$/);
      if (m) {
        $("selectCliEffort").value = m[1];
      }
    }
  });

  $("btnSaveSettings").addEventListener("click", async () => {
    const payload = {
      cli_provider: $("selectCliProvider").value,
      cli_model: $("selectCliModel").value,
      cli_effort: $("selectCliEffort").value,
      drawing_style: $("selectDrawStyle").value,
      cli_custom_cmd: $("inputCustomCmd").value.trim(),
    };
    const res = await fetch("/api/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }).then((r) => r.json());
    applyStatus(res);
    showToast(`CLI 설정 저장됨 (${payload.cli_provider} · ${payload.cli_model})`);
  });

  // Visual renderer sliders & switches
  $("rangeSpeed").addEventListener("input", (e) => {
    const v = Number(e.target.value);
    renderer.speed = v;
    $("speedVal").textContent = `${v.toFixed(1)}x`;
  });
  $("chkSketchy").addEventListener("change", (e) => {
    renderer.sketchy = e.target.checked;
  });
  $("chkPenTip").addEventListener("change", (e) => {
    renderer.showPenTip = e.target.checked;
  });
  $("chkHandFont").addEventListener("change", (e) => {
    renderer.handFont = e.target.checked;
  });
  $("chkAutoFollow").addEventListener("change", (e) => {
    renderer.setAutoFollow(e.target.checked);
  });

  // Boot
  loadInitialMeta();
  connectWS();
})();
