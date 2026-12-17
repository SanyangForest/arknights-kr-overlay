"""게임 화면 판정 (screens.json의 고정 문구로 지금 어느 화면인지 알아낸다)."""

import json
import re
from pathlib import Path

import cv2
import numpy as np

import datastore
import paths

SCREENS = paths.CODE / "screens.json"


def load_screens():
    """screens.json의 화면 목록 (배포판은 사전 패치로 고친 pc.db 판이 먼저, datastore.app_text)."""
    return json.loads(datastore.app_text("screens.json"))["screens"]


REF_W, REF_H = 1600, 900  # labels의 box 기준 크기


def _fit_axis(ref, cur):
    """cur ≈ a*ref + b. 기준 글자가 셋 이상이고 넓게 퍼져 있으면 비율도, 아니면 이동만."""
    n = len(ref)
    mr, mc = sum(ref) / n, sum(cur) / n
    var = sum((r - mr) ** 2 for r in ref)
    a = 1.0
    if n >= 3 and var > n * 150 ** 2:
        a = sum((r - mr) * (c - mc) for r, c in zip(ref, cur)) / var
        a = min(1.1, max(0.9, a))
    return a, mc - a * mr


_templates = {}
SEARCH = 90          # 예상 위치 주변 이 픽셀 안에서 원문 글자 그림을 찾음 (메뉴판이 마우스를 따라 80px쯤 움직임)
MATCH_MIN = 0.55     # 이보다 덜 닮았으면 글자가 안 보이는 것 (UI 숨김 등): 그리지 않음


def imread(path, flags=cv2.IMREAD_COLOR):
    """그림 파일 읽기 (없거나 못 읽으면 None). cv2.imread는 경로에 한글이 있으면 None을 돌려줘 (0.2 배포판 폴더 이름이
    '명방한글오버레이'라 홈 화면 글자 그림 6개를 모두 못 읽었음) 바이트로 읽어 푼다."""
    try:
        return cv2.imdecode(np.fromfile(str(path), np.uint8), flags)
    except (OSError, ValueError, cv2.error):  # 없는 파일, 빈 파일
        return None


def _template(path, scale=1.0):
    key = (path, round(scale, 3))
    if key not in _templates:
        tpl = imread(paths.CODE / path, cv2.IMREAD_GRAYSCALE)
        if tpl is not None and key[1] != 1.0:
            tpl = cv2.resize(tpl, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
        _templates[key] = tpl
    return _templates[key]


def _locate(gray, box, path, scale=1.0, extra_x=0):
    """box 주변에서 원문 글자 그림(template)을 찾아 실제 자리. 못 찾으면 None.

    scale: 게임 화면이 기준(1600x900)과 다르면 UI 배율 (템플릿을 그만큼 키우거나 줄임).
    extra_x: 화면 비율이 16:9가 아니면 왼쪽·오른쪽에 붙은 UI가 그만큼 옆으로 밀리므로 가로로 더 찾는다.
    """
    tpl = _template(path, scale)
    if gray is None or tpl is None:
        return box
    th, tw = tpl.shape
    sy = int(SEARCH * scale)
    sx = sy + int(extra_x)
    x0, y0 = max(0, box[0] - sx), max(0, box[1] - sy)
    x1, y1 = min(gray.shape[1], box[0] + tw + sx), min(gray.shape[0], box[1] + th + sy)
    region = gray[y0:y1, x0:x1]
    if region.shape[0] < th or region.shape[1] < tw:
        return None
    res = cv2.matchTemplate(region, tpl, cv2.TM_CCOEFF_NORMED)
    _, score, _, (mx, my) = cv2.minMaxLoc(res)
    if score < MATCH_MIN:
        return None
    return (x0 + mx, y0 + my, x0 + mx + tw, y0 + my + th)


def labels_for(screen_id, screens, w, h, ocr=(), image=None):
    """그 화면의 고정 글자: [(box, zh, ko, vertical)]. box는 지금 게임 화면에 맞춰 옮긴 것.

    ocr: [(사각형, 글자, 점수)]. 화면 정의의 refs 글자가 보이면 그것들이 기준에서 움직인 만큼 함께 옮긴다
    (홈 메뉴판은 마우스를 따라 기울어 움직임). refs가 하나도 안 보이면 그리지 않는다.
    image: 게임 화면(RGB 배열). 주면 옮긴 자리 주변에서 원문 글자 그림을 찾아 정확히 맞추고, 못 찾으면 뺀다.
    """
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY) if image is not None else None
    for s in screens:
        if s["id"] != screen_id or not s.get("labels"):
            continue
        sx, sy = w / REF_W, h / REF_H
        pairs = []
        for box, text, _ in ocr:
            ref = s.get("refs", {}).get(text.strip())
            if ref:
                cx = sum(p[0] for p in box) / len(box)
                cy = sum(p[1] for p in box) / len(box)
                pairs.append((ref[0] * sx, ref[1] * sy, cx, cy))
        if s.get("refs") and not pairs:
            return []
        ax, bx = _fit_axis([p[0] for p in pairs], [p[2] for p in pairs]) if pairs else (1.0, 0.0)
        ay, by = _fit_axis([p[1] for p in pairs], [p[3] for p in pairs]) if pairs else (1.0, 0.0)
        out = []
        for l in s["labels"]:
            x0, y0, x1, y1 = l["box"]
            box = (int(ax * x0 * sx + bx), int(ay * y0 * sy + by), int(ax * x1 * sx + bx), int(ay * y1 * sy + by))
            if l.get("template"):
                # 기준 크기가 아니면 템플릿을 UI 배율만큼 바꿔 찾는다 (예전에는 기준 크기에서만 찾아서, 16:9가 아닌
                # 창(최대화한 1918x1009)에서는 '친구'·'파일'이 타일 밖 엉뚱한 자리에 하나 더 그려졌음)
                scale = h / REF_H if w / h >= REF_W / REF_H else w / REF_W
                box = _locate(gray, box, l["template"], scale, abs(w - REF_W * scale))
                if box is None:
                    continue
            out.append((box, l["zh"], l["ko"], l.get("vertical", False)))
        return out
    return []


CARD_TOP = 0.8   # 전투 배치 카드의 코스트 줄은 화면 높이의 이 아래 (1280x800에서 0.84)
CARD_MISREAD = re.compile(r"(?=.*信)[来信馆人入\dA-Za-z\s\-.,，、]{1,12}")
# 스테이지 정보의 클리어 별(육각형 셋)을 읽은 것: '燃燃烧'(→ '연소'가 별을 덮음)·'燃燃燃'·'燃烦烦'. 진짜 '燃烧'(연소)는 두 글자라 걸리지 않음
STAR_MISREAD = re.compile(r"燃[燃烦][燃烦烧]*")
BATTLE_MARKS = ("可放置角色", "接管作战", "代理指挥作战")


def is_card_misread(text, y, h):
    """전투 배치 카드의 직군 아이콘과 코스트를 글자로 잘못 읽은 모양인가 (메딕 아이콘 + '15' → '来信' → '편지').
    화면 맨 아래쪽(y = 줄 위쪽)에 있고 '信'과 숫자·영문·함께 잘못 나오는 글자만으로 된 줄."""
    return y >= h * CARD_TOP and bool(CARD_MISREAD.fullmatch(text.strip()))


def drop_icon_misreads(result, h):
    """OCR 결과에서 아이콘을 글자로 잘못 읽은 줄을 뺀다: 클리어 별은 어느 화면이든, 배치 카드는 전투 화면에서만
    (이름이 정말 '来信'인 스토리가 있어 다른 화면은 그대로)."""
    result = [r for r in result if not STAR_MISREAD.fullmatch(r[1].strip())]
    if not any(m in text for _, text, _ in result for m in BATTLE_MARKS):
        return result
    return [r for r in result if not is_card_misread(r[1], min(p[1] for p in r[0]), h)]


def classify(texts, screens):
    """OCR 줄 목록으로 화면 id를 정한다. 위에 적힌 화면부터 고정 문구가 하나라도 있으면 그 화면, 없으면 'unknown'."""
    for s in screens:
        if any(a in t for a in s["anchors"] for t in texts):
            return s["id"]
    return "unknown"
