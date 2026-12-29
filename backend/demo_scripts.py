"""Built-in narration demo scripts and instant pre-baked NDJSON showcase."""

from __future__ import annotations

from typing import Any, Dict, List

DEMO_SCRIPTS: List[Dict[str, Any]] = [
    {
        "id": "lotr_video_style",
        "title": "반지의 제왕 (영상 레퍼런스 스타일)",
        "description": "레퍼런스 영상처럼 반지 원정대, 사우론의 눈, 운명의 산, 절대반지, 9명의 원정대를 차례로 그려나갑니다.",
        "interval_sec": 7.5,
        "lines": [
            "오늘은 반지의 제왕 중 1부, 반지 원정대 이야기를 해볼게요. 핵심 물건은 바로 황금빛 절대반지입니다.",
            "한편 어둠의 군주 사우론이 귀환하면서 붉은 눈으로 중간계를 감시하기 시작합니다. 그래서 요정들의 땅에서 엘론드의 회의가 열리죠.",
            "회의에서 프로도는 절대반지의 존재를 공개하고, 결국 화산인 운명의 산 불구덩이에서 반지를 파괴하기로 결정합니다.",
            "절대반지는 제2시대에 제작된 힘의 반지 중 하나로, 반지 중 으뜸이자 나머지 반지 모두를 지배하는 유일한 반지입니다.",
            "다른 반지들과 달리 절대반지에는 보석도 무늬도 전혀 없어요. 하지만 불에 노출되면 사우론이 새겨놓은 문장이 반지 표면에 떠오릅니다.",
            "결국 엘론드의 회의에서 9명의 반지 원정대가 구성됩니다. 프로도(호빗), 간달프(마법사), 아라곤(검), 레골라스(활), 김리(도끼), 샘, 피핀, 메리, 보로미르(방패)까지 아홉 명이 함께 여정을 떠납니다.",
        ],
    },
    {
        "id": "ai_stt_pipeline",
        "title": "실시간 음성-드로잉 아키텍처 설명",
        "description": "마이크 -> Nemotron 3.5 스트리밍 STT -> CLI 드로잉 디렉터 -> HTML5 캔버스 구조를 도해로 그립니다.",
        "interval_sec": 7.0,
        "lines": [
            "지금 보고 계신 이 시스템은 그림판 매크로가 아니라 스크립트 기반 실시간 드로잉 엔진입니다.",
            "먼저 마이크 음성이 16kHz PCM 스트림으로 들어오면, 로컬 NVIDIA Nemotron 3.5 스트리밍 모델이 560ms 청크 단위로 한국어를 초저지연 인식합니다.",
            "인식된 문장은 영구 실행 중인 AI CLI 세션으로 전달되어, 실시간 토큰 스트리밍으로 NDJSON 드로잉 명령어를 한 줄씩 뱉어냅니다.",
            "마지막으로 브라우저의 HTML5 캔버스 렌더러가 각 명령어를 받는 즉시 펜촉 애니메이션과 함께 선을 긋고, 아래로 부드럽게 자동 스크롤하며 무한 화이트보드를 채워나갑니다.",
        ],
    },
    {
        "id": "blackhole_physics",
        "title": "블랙홀과 사건의 지평선",
        "description": "중력 우물, 사건의 지평선, 강착 원반, 호킹 복사를 실시간 스케치로 풀어냅니다.",
        "interval_sec": 7.0,
        "lines": [
            "블랙홀은 질량이 한 점인 특이점에 무한대로 압축되어 시공간을 극단적으로 휘게 만드는 천체입니다.",
            "블랙홀 주변에는 빛조차 빠져나올 수 없는 경계면이 존재하는데, 이것을 사건의 지평선이라고 부릅니다.",
            "주변의 가스와 먼지는 빨려 들어가면서 초고속으로 회전하며 뜨거운 빛을 내는 강착 원반과 양극 제트를 형성합니다.",
            "흥미롭게도 스티븐 호킹은 양자 요동 때문에 사건의 지평선 근처에서 입자 쌍이 생성되어 블랙홀이 아주 천천히 증발하는 호킹 복사를 예측했습니다.",
        ],
    },
]


# Pre-baked NDJSON showcase so users can test pure script-driven stroke animation instantaneously (0ms LLM wait)
INSTANT_SHOWCASE_NDJSON: List[Dict[str, Any]] = [
    {"op": "section", "y": 46, "title": "반지 원정대", "subtitle": "스크립트 기반 실시간 화이트보드 시연", "color": "#18181b", "accent": "#ea580c"},
    {"op": "highlight", "x": 76, "y": 134, "w": 210, "h": 42, "color": "#fed7aa", "opacity": 0.55},
    {"op": "text", "x": 82, "y": 136, "text": "절대반지", "size": 36, "color": "#c2410c", "bold": True},
    {"op": "text", "x": 82, "y": 190, "text": "반지의 제왕에서 가장 중요한 물건\n나머지 힘의 반지 모두를 지배하는 유일한 반지", "size": 22, "color": "#334155", "maxWidth": 520},
    {"op": "ellipse", "cx": 820, "cy": 195, "rx": 92, "ry": 44, "rotation": -8, "stroke": "#ea580c", "strokeWidth": 6, "fill": "none", "label": "절대반지 외곽"},
    {"op": "ellipse", "cx": 820, "cy": 195, "rx": 68, "ry": 28, "rotation": -8, "stroke": "#f97316", "strokeWidth": 3, "fill": "none", "label": "절대반지 내곽"},
    {"op": "path", "d": "M 754 176 Q 820 154 888 178", "stroke": "#fbbf24", "strokeWidth": 3, "fill": "none", "label": "금빛 하이라이트"},

    {"op": "arrow", "x1": 940, "y1": 195, "x2": 1030, "y2": 195, "stroke": "#334155", "strokeWidth": 3},
    {"op": "circle", "cx": 1085, "cy": 205, "r": 24, "stroke": "#ea580c", "strokeWidth": 3, "fill": "none"},
    {"op": "polyline", "points": [[1085, 162], [1097, 174], [1085, 184], [1073, 174]], "closed": True, "stroke": "#0284c7", "strokeWidth": 2.5, "fill": "#bae6fd"},
    {"op": "circle", "cx": 1165, "cy": 205, "r": 24, "stroke": "#ea580c", "strokeWidth": 3, "fill": "none"},
    {"op": "polyline", "points": [[1165, 162], [1177, 174], [1165, 184], [1153, 174]], "closed": True, "stroke": "#0284c7", "strokeWidth": 2.5, "fill": "#bae6fd"},
    {"op": "circle", "cx": 1245, "cy": 205, "r": 24, "stroke": "#ea580c", "strokeWidth": 3, "fill": "none"},
    {"op": "polyline", "points": [[1245, 162], [1257, 174], [1245, 184], [1233, 174]], "closed": True, "stroke": "#0284c7", "strokeWidth": 2.5, "fill": "#bae6fd"},
    {"op": "text", "x": 1165, "y": 244, "text": "다른 반지들 (보석 있음)", "size": 17, "color": "#0369a1", "align": "center"},

    {"op": "text", "x": 82, "y": 330, "text": "사우론의 귀환", "size": 32, "color": "#dc2626", "bold": True},
    {"op": "path", "d": "M 105 435 Q 205 370 305 435 Q 205 500 105 435 Z", "stroke": "#dc2626", "strokeWidth": 4, "fill": "#fef2f2", "label": "사우론의 눈"},
    {"op": "path", "d": "M 205 398 Q 222 435 205 472 Q 188 435 205 398 Z", "stroke": "#18181b", "strokeWidth": 3, "fill": "#18181b", "label": "동공"},

    {"op": "arrow", "x1": 345, "y1": 435, "x2": 530, "y2": 435, "stroke": "#2563eb", "strokeWidth": 3},

    {"op": "text", "x": 575, "y": 330, "text": "엘론드의 회의", "size": 32, "color": "#2563eb", "bold": True},
    {"op": "text", "x": 575, "y": 382, "text": "• 프로도: 절대반지의 존재 공개\n• 운명의 산에서 반지를 파괴하기로 결정", "size": 21, "color": "#1e293b", "maxWidth": 420},
    {"op": "polyline", "points": [[1010, 520], [1115, 360], [1145, 385], [1175, 360], [1285, 520]], "stroke": "#334155", "strokeWidth": 3, "fill": "#f1f5f9", "label": "운명의 산"},
    {"op": "polyline", "points": [[1145, 385], [1162, 415], [1142, 442], [1166, 476], [1152, 508]], "stroke": "#ef4444", "strokeWidth": 3, "label": "용암"},
    {"op": "text", "x": 1148, "y": 530, "text": "운명의 산", "size": 18, "color": "#b91c1c", "bold": True, "align": "center"},

    {"op": "scroll", "y": 560},
    {"op": "section", "y": 600, "title": "반지 원정대 (9인의 구성원)", "subtitle": "프로도 · 간달프 · 아라곤 · 레골라스 · 김리 · 샘 · 피핀 · 메리 · 보로미르", "color": "#18181b", "accent": "#2563eb"},

    # 1. Frodo
    {"op": "circle", "cx": 140, "cy": 745, "r": 16, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "polyline", "points": [[125, 765], [155, 765], [162, 822], [118, 822]], "closed": True, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "line", "x1": 132, "y1": 822, "x2": 128, "y2": 850, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "line", "x1": 148, "y1": 822, "x2": 152, "y2": 850, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "text", "x": 140, "y": 862, "text": "프로도", "size": 16, "color": "#18181b", "bold": True, "align": "center"},

    # 2. Gandalf (hat + staff)
    {"op": "polyline", "points": [[244, 712], [272, 668], [300, 712]], "closed": True, "stroke": "#475569", "strokeWidth": 2.5, "fill": "#e2e8f0"},
    {"op": "circle", "cx": 272, "cy": 726, "r": 15, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "polyline", "points": [[252, 744], [292, 744], [304, 848], [240, 848]], "closed": True, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "line", "x1": 318, "y1": 712, "x2": 318, "y2": 850, "stroke": "#92400e", "strokeWidth": 3},
    {"op": "text", "x": 272, "y": 862, "text": "간달프", "size": 16, "color": "#18181b", "bold": True, "align": "center"},

    # 3. Aragorn (sword)
    {"op": "circle", "cx": 412, "cy": 728, "r": 16, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "polyline", "points": [[392, 748], [432, 748], [440, 822], [384, 822]], "closed": True, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "line", "x1": 402, "y1": 822, "x2": 398, "y2": 852, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "line", "x1": 422, "y1": 822, "x2": 426, "y2": 852, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "line", "x1": 446, "y1": 760, "x2": 470, "y2": 844, "stroke": "#475569", "strokeWidth": 3},
    {"op": "text", "x": 412, "y": 862, "text": "아라곤", "size": 16, "color": "#18181b", "bold": True, "align": "center"},

    # 4. Legolas (ears + bow)
    {"op": "polyline", "points": [[526, 722], [540, 728], [540, 718]], "stroke": "#18181b", "strokeWidth": 2},
    {"op": "polyline", "points": [[584, 722], [570, 728], [570, 718]], "stroke": "#18181b", "strokeWidth": 2},
    {"op": "circle", "cx": 555, "cy": 728, "r": 15, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "polyline", "points": [[536, 746], [574, 746], [580, 822], [530, 822]], "closed": True, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "line", "x1": 546, "y1": 822, "x2": 544, "y2": 852, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "line", "x1": 564, "y1": 822, "x2": 566, "y2": 852, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "path", "d": "M 594 744 Q 622 790 594 838 L 594 744", "stroke": "#059669", "strokeWidth": 2.6, "fill": "none"},
    {"op": "text", "x": 555, "y": 862, "text": "레골라스", "size": 16, "color": "#18181b", "bold": True, "align": "center"},

    # 5. Gimli (short + axe)
    {"op": "circle", "cx": 698, "cy": 754, "r": 15, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "polyline", "points": [[676, 772], [720, 772], [724, 828], [672, 828]], "closed": True, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "line", "x1": 688, "y1": 828, "x2": 686, "y2": 852, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "line", "x1": 708, "y1": 828, "x2": 710, "y2": 852, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "line", "x1": 736, "y1": 762, "x2": 736, "y2": 850, "stroke": "#78350f", "strokeWidth": 3},
    {"op": "rect", "x": 736, "y": 766, "w": 22, "h": 18, "radius": 3, "stroke": "#475569", "strokeWidth": 2.5, "fill": "#cbd5e1"},
    {"op": "text", "x": 698, "y": 862, "text": "김리", "size": 16, "color": "#18181b", "bold": True, "align": "center"},

    # 6. Sam
    {"op": "circle", "cx": 835, "cy": 748, "r": 15, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "polyline", "points": [[818, 766], [852, 766], [858, 824], [812, 824]], "closed": True, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "line", "x1": 826, "y1": 824, "x2": 824, "y2": 852, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "line", "x1": 844, "y1": 824, "x2": 846, "y2": 852, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "text", "x": 835, "y": 862, "text": "샘", "size": 16, "color": "#18181b", "bold": True, "align": "center"},

    # 7. Pippin
    {"op": "circle", "cx": 962, "cy": 750, "r": 15, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "polyline", "points": [[946, 768], [978, 768], [984, 824], [940, 824]], "closed": True, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "line", "x1": 954, "y1": 824, "x2": 952, "y2": 852, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "line", "x1": 970, "y1": 824, "x2": 972, "y2": 852, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "text", "x": 962, "y": 862, "text": "피핀", "size": 16, "color": "#18181b", "bold": True, "align": "center"},

    # 8. Merry
    {"op": "circle", "cx": 1088, "cy": 750, "r": 15, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "polyline", "points": [[1072, 768], [1104, 768], [1110, 824], [1066, 824]], "closed": True, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "line", "x1": 1080, "y1": 824, "x2": 1078, "y2": 852, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "line", "x1": 1096, "y1": 824, "x2": 1098, "y2": 852, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "text", "x": 1088, "y": 862, "text": "메리", "size": 16, "color": "#18181b", "bold": True, "align": "center"},

    # 9. Boromir (shield)
    {"op": "circle", "cx": 1228, "cy": 728, "r": 16, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "polyline", "points": [[1208, 748], [1248, 748], [1254, 822], [1202, 822]], "closed": True, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "line", "x1": 1218, "y1": 822, "x2": 1215, "y2": 852, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "line", "x1": 1238, "y1": 822, "x2": 1241, "y2": 852, "stroke": "#18181b", "strokeWidth": 2.5},
    {"op": "path", "d": "M 1184 770 L 1214 770 L 1214 804 Q 1199 824 1184 804 Z", "stroke": "#b45309", "strokeWidth": 2.5, "fill": "#fef3c7"},
    {"op": "text", "x": 1228, "y": 862, "text": "보로미르", "size": 16, "color": "#18181b", "bold": True, "align": "center"},
]
