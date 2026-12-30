# Live Sketch Studio (v5)

그림판(MS Paint) 자동화 없이 **실시간 한국어 음성 인식(NVIDIA Nemotron 3.5 Streaming ASR)** + **AI CLI 영구 스트리밍 드로잉 디렉터** + **HTML5 무한 화이트보드 스트로크 렌더러**로 말하거나 대본을 넣으면 즉시 한 획씩 그려주는 실시간 화이트보드 스튜디오입니다.

## 주요 기능 (v5)

1. **로컬 실시간 한국어 STT (`backend/stt_nemotron.py`, `frontend/pcm-worklet.js`)**
   - `sherpa-onnx` + `nvidia/nemotron-3.5-asr-streaming-0.6b` (560ms / 160ms INT8 다국어 모델, 한국어 `ko` · `auto` · `en` · `ja` 지원)
   - 브라우저 전용 오디오 스레드(`AudioWorklet`) 16kHz PCM16 스트리밍 및 PC 로컬 마이크(`sounddevice`) 지원
   - 비차단 오디오 큐 및 롤링 문장 분할로 연속 발화 지원

2. **영구 스트리밍 AI CLI 드로잉 엔진 (`backend/cli_director.py`)**
   - **Antigravity CLI (`agy`)**: `gemini-4-neon-low` 등 영구 `stream-json` 세션으로 문맥을 유지하며 토큰 스트리밍으로 NDJSON 드로잉 명령을 즉시 생성
   - **다중 CLI 지원**: `@google/gemini-cli`, `codex app-server`, `codex exec`, `claude`, 커스텀 CLI 전환 가능
   - 풍부한 4~14 op 손그림 스케치 / 강의 판서 / 깔끔한 다이어그램 스타일 프리셋

3. **객체 고유 ID · 그룹 기반 `update` / `delete` 편집 (`backend/protocol.py`)**
   - 모든 도형·텍스트에 고유 `id` 및 다중 획 `group` 부여
   - 음성·채팅·API로 기존 그림을 덧그리지 않고 **인플레이스 색상/텍스트 수정, 이동(`dx`, `dy`), 확대/축소(`scale`), 삭제(`delete`)** 가능
   - 캔버스 위 `#id (group)` 배지 오버레이 토글 및 실시간 객체 인스펙터 제공

4. **HTML5 무한 화이트보드 & 스트로크 렌더러 (`frontend/renderer.js`)**
   - SVG `path`, `ellipse`, `circle`, `rect`, `arrow`, `line`, `polyline`, `text`, `section` 실제 경로 길이 기반 1.3x 순차 스트로크 & 펜촉 애니메이션
   - 한글 수직 중앙 정렬, 도형 내장 자동 중앙 텍스트, 텍스트 내장 형광펜, 화이트/도트/칠판 테마, 방송 클린 모드(`F`), **PNG / SVG / JSONL** 내보내기

---

## 설치 및 실행

### 1. 의존성 설치
```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
# source .venv/bin/activate

pip install -r requirements.txt
```

### 2. Nemotron 3.5 모델 다운로드
```bash
python scripts/download_models.py --chunk 560
# 160ms 초저지연 모델도 함께 받으려면:
# python scripts/download_models.py --all
```

### 3. 서버 실행
```bash
python run.py --port 8766 --open
```
Windows에서는 `start_v5.bat`을 더블클릭해 실행할 수 있습니다. 실행 후 브라우저에서 `http://127.0.0.1:8766` 으로 접속합니다.

---

## 외부 스크립트 HTTP API 예시

```bash
# 1. 객체 ID를 지정해 실시간 그리기
curl -X POST http://127.0.0.1:8766/api/draw \
  -H "Content-Type: application/json" \
  -d '{
    "ops": [
      {"op": "text", "id": "title_1", "x": 80, "y": 80, "text": "외부 스크립트 드로잉", "size": 34, "bold": true},
      {"op": "ellipse", "id": "ring_1", "group": "one_ring", "cx": 420, "cy": 210, "rx": 90, "ry": 42, "stroke": "#ea580c", "strokeWidth": 5}
    ]
  }'

# 2. 기존 객체 인플레이스 수정 (색상 · 이동 · 확대)
curl -X PATCH http://127.0.0.1:8766/api/objects/ring_1 \
  -H "Content-Type: application/json" \
  -d '{"patch": {"stroke": "#dc2626", "dx": 120, "scale": 1.25}}'

# 3. 기존 객체 삭제 (그룹 전체 삭제는 ?is_group=true)
curl -X DELETE http://127.0.0.1:8766/api/objects/ring_1
```

---

## License

이 저장소의 소스 코드는 **[MIT License](LICENSE)** 를 따릅니다.

### Third-Party Models & Tools Notice
저장소에 포함되지 않고 실행 시 별도로 다운로드·연동하는 외부 모델과 도구는 각 제공자의 라이선스 및 이용약관이 적용됩니다.
- **NVIDIA Nemotron 3.5 ASR Streaming 0.6B** (`scripts/download_models.py`로 별도 다운로드): **OpenMDW-1.1**
- **sherpa-onnx**: **Apache License 2.0**
- **외부 AI CLI** (`agy`, `@google/gemini-cli`, `codex`, `claude`): 각 제공사의 Terms of Service 준수

