"""번역문을 원문 자리에 맞춰 배치한다 (다른 UI를 덮지 않도록).

글자 크기: 원문 중국어 글자의 실제 높이(잉크, overlay.ink_size)에 일정 배율(INK_SCALE)을 곱한 한글 높이
(못 재면 OCR 줄 높이로 어림). 예전에는 OCR 줄 높이의 0.72배를 글꼴 크기로 써서 한글이 원문보다 평균 20% 작았고
(녹화 1,985줄 점검), 그다음에는 'OCR 줄 높이 × 0.66' 하한이 가로 글 55%의 크기를 정해서 같은 크기 원문끼리도
OCR 상자 높이에 따라 1.2~2배 차이가 났다 (12-12 그리기 점검). 잰 원문 높이를 기준으로 하고, 너무 작으면 READ_MIN까지 키운다.

우선순위:
  1. 원래 크기에 가깝게(NEAR_SCALE 이상), 원래 줄 수로 원문 상자 안 → 옆 빈 공간.
  2. MID_SCALE까지 줄여 가며 1을 다시.
  3. 줄 수를 늘려 아래 빈 공간까지 (MID_SCALE 이상).
  4. 더 작게 줄여 상자 안 → 빈 공간, 그래도 넘치면 마지막 줄을 '…'로 줄인다.
  짧은 라벨(한 줄, 폭 400 미만)은 띄어쓰기에서만 줄을 바꾸고, 낱말은 원래 크기의 0.6배까지 줄인 뒤에야 글자 단위로 자른다.
  빈 공간 = 다른 글자 상자에 닿기 전까지(free_space)이면서 둘레 배경이 이어지는 곳까지(overlay.bg_room).
  예전에는 빈 공간이 있어도 상자 안에서 65%(짧은 라벨은 40%)까지 줄이는 쪽을 먼저 골라 글자가 작아졌다.
"""

import re

MIN_SCALE = 0.65   # 원래 글자 크기의 이 비율까지 줄임
MIN_SIZE = 10      # 픽셀
GAP = 6            # 다른 글자 영역과 띄울 간격
MAX_LINE_H = 120   # 이보다 큰 글자 줄은 이 높이로 보고 글자 크기를 정함 (큰 제목·이름용)
MAX_SIZE = 96      # 큰 제목·홈 메뉴 글자 (예전 48은 오퍼레이터 이름·홈 메뉴를 원문의 30~50%로 그렸음)
NEAR_SCALE = 0.85  # 이만큼까지 줄여서 들어가면 원래 자리 안, 아니면 빈 공간으로 넓히기를 먼저
MID_SCALE = 0.7    # 이만큼까지는 줄 수를 늘리기보다 줄여서 원래 줄 수로
# 원문 잉크 높이를 OCR 줄 높이에 견준 허용 범위. 재기 실패만 막는다: 아이콘·그림 배경까지 잡히면 줄 높이 전체(INK_MAX),
# 점·밑줄만 잡히면 아주 작음(INK_MIN). 예전 하한 0.66은 실제 원문(줄 높이의 0.5~0.82배, 중앙값 0.63)의 55%를
# 줄 높이 쪽으로 끌어올려, 같은 크기 원문도 OCR 상자가 크면 한국어가 커졌다
INK_MIN, INK_MAX = 0.4, 0.9
INK_BLOCK = 1.05    # 잰 높이가 줄 높이의 이 배를 넘으면 여러 줄을 통째로 잰 것: 버리고 INK_FALLBACK (여러 줄 글이 1.4배로 넘쳤음)
INK_FALLBACK = 0.63  # 잉크를 못 쟀을 때 원문 글자 높이 어림 (12-12 녹화 점검 ink/줄 높이 중앙값 0.63)
INK_SCALE = 1.08    # 한글 높이 = 원문 높이 × 이 배. 1.0이면 같은 높이지만, 예전 하한(0.66)으로 원문보다 크게 그리던 글이
                    # 갑자기 작아 보이지 않게 조금 키운다. batch_eval로 정함 (12-12 녹화 두 묶음): 원문 높이를 잰 글의
                    # 평균 글꼴이 예전보다 1~4% 크고, 한글/원문 높이 중앙값 1.08. 1.10이면 중앙값 1.12에 글끼리 겹침이 늘고,
                    # 1.05면 평균 글꼴이 줄었다
READ_MIN = 14       # 최소 판독 크기 (글꼴 px). 1280x800 창의 작은 글(원문 11px 안팎)도 이만큼은 먼저 해 본다 (자리 없으면 layout이 줄임)
HANGUL_INK = 0.92   # 글꼴 크기에 대한 한글 높이 비율 (글꼴이 ink_ratio를 알려 주지 않을 때)
SCALE = 1.0         # 글자 크기 배율 (설정 창 '글자 크기', settings.json text_scale). 오버레이가 바꿈


def free_space(box, others, screen_w, screen_h):
    """box에서 오른쪽·아래로 다른 글자 영역에 닿기 전까지 쓸 수 있는 폭과 높이."""
    x0, y0, x1, y1 = box
    right, bottom = screen_w, screen_h
    for ox0, oy0, ox1, oy1 in others:
        if (ox0, oy0, ox1, oy1) == box:
            continue
        # 같은 줄, 오른쪽. OCR 상자끼리 몇 px 겹쳐도(이 상자 오른쪽 절반에서 시작해 더 오른쪽에서 끝남) 오른쪽 이웃:
        # 예전에는 못 보고 지나쳐 스테이지 제목 번역이 바로 옆 '行动前' 번역 위로 넘쳤다
        if oy0 < y1 and oy1 > y0 and (ox0 >= x1 - 2 or (ox0 > (x0 + x1) / 2 and ox1 > x1)):
            right = min(right, ox0 - GAP)
        if ox0 < x1 and ox1 > x0 and oy0 >= y1 - 2:      # 같은 열, 아래쪽
            bottom = min(bottom, oy0 - GAP)
    return max(x1 - x0, right - x0), max(y1 - y0, bottom - y0)


def wrap(text, measure, width, split_words=True):
    """띄어쓰기 단위로 줄바꿈하고, 한 단어가 폭보다 길면 글자 단위로 자른다 (split_words=False면 자르지 않고 None)."""
    lines = []
    for para in text.split("\n"):
        cur = ""
        for word in re.findall(r"\S+\s*", para) or [""]:
            if measure(cur + word.rstrip()) <= width:
                cur += word
                continue
            if cur:
                lines.append(cur.rstrip())
                cur = ""
            if not split_words and measure(word.rstrip()) > width:
                return None
            while measure(word.rstrip()) > width and len(word) > 1:
                cut = len(word) - 1
                while cut > 1 and measure(word[:cut]) > width:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            cur = word
        lines.append(cur.rstrip())
    return lines


def ellipsize(line, measure, width):
    while line and measure(line + "…") > width:
        line = line[:-1]
    return line + "…"


def base_size(line_h, font_for, ink=None, multi=False):
    """원문 크기에 맞춘 한국어 글꼴 크기. ink = 원문 글자의 실제 높이(세로쓰기면 폭), 못 쟀으면 None.

    한글 높이 = 원문 높이 × INK_SCALE. 원문 높이는 잰 값 그대로 (재기 실패로 보이는 값만 INK_MIN~INK_MAX로 자름),
    여러 줄 항목(multi)에서 줄 높이의 INK_BLOCK배를 넘으면 블록 전체를 잰 것이라 버리고 줄 높이로 어림한다.
    한 줄 항목은 넘쳐도 INK_MAX로 자르기만 한다 (한 줄에도 블록 규칙을 쓰면 잰 값이 1.05배를 조금 넘을 때 글자가 30% 작아져
    거의 같은 원문끼리 크기가 뛰었음: 검토에서 찾음).
    READ_MIN보다 작으면 READ_MIN (원문 줄 높이보다는 크게 하지 않음). 설정 '글자 크기'(SCALE)는 맨 끝에 곱한다.
    """
    lh = min(line_h, MAX_LINE_H)
    if multi and ink and ink > line_h * INK_BLOCK:
        ink = None
    zh = min(max(ink * min(1.0, MAX_LINE_H / max(line_h, 1)), lh * INK_MIN), lh * INK_MAX) if ink else lh * INK_FALLBACK
    ratio = getattr(font_for(100), "ink_ratio", HANGUL_INK)
    size = max(min(READ_MIN, lh), min(MAX_SIZE, zh * INK_SCALE / ratio))
    return max(MIN_SIZE, int(round(size * SCALE)))


def layout(text, box, line_h, avail_w, avail_h, font_for, vertical=False, ink=None, room_l=None, n_lines=None):
    """(글자 크기, 줄 목록)을 고른다. font_for(size)는 measure 가능한 폰트를 돌려준다.

    avail_w: 쓸 수 있는 폭 (원문 왼쪽 끝부터 오른쪽 빈 공간까지 + 왼쪽으로 비켜설 수 있는 폭 room_l).
    room_l: 둘레 배경이 이어지는 만큼을 재서 avail을 정한 항목이면 왼쪽 여유 폭, 재지 않았으면 None (render.fit_item이 넘김).
    n_lines: 원문 줄 수를 따로 아는 경우 (줄바꿈 꼬리 줄을 붙인 문단 첫 줄: 상자는 첫 줄 하나지만 원문은 여러 줄).
    vertical: 원문이 세로쓰기(홈의 '干/员' 같은 큰 메뉴 글자). 한국어는 가로로 눕혀
    원문 한 글자 크기로 쓰고, 오른쪽 빈 공간까지 펼친다 (좁은 폭에 세로로 쌓으면 '오퍼/레이/터'처럼 됨).
    """
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    base = base_size(line_h, font_for, ink, multi=not vertical and round((box[3] - box[1]) / max(line_h, 1)) >= 2)
    if vertical:
        sizes = list(range(base, max(MIN_SIZE, int(base * 0.6)) - 1, -1))
        width = min(avail_w, max(bw * 5, 240))
        # 1. 가로 한 줄 (원래 크기에 가깝게)
        for size in sizes[:max(1, len(sizes) // 2)]:
            if font_for(size).measure(text) <= width:
                return size, [text]
        # 2. 짧으면 원문처럼 한 글자씩 세로로 (좁은 칸의 '단/말/기')
        chars = text.replace(" ", "")
        if len(chars) <= 4:
            # 원문 한 칸에 한 글자씩이라 원래 크기보다 꽤 작아도 됨 (홈의 '终端' 두 칸에 '단/말/기' 세 글자)
            for size in range(base, max(MIN_SIZE, int(base * 0.45)) - 1, -1):
                f = font_for(size)
                if f.measure("가") <= bw * 1.1 and len(chars) * f.metrics("linespace") <= bh * 1.05:
                    return size, list(chars)
        # 3. 가로 두 줄까지
        for size in sizes:
            f = font_for(size)
            lines = wrap(text, f.measure, width)
            if len(lines) <= 2 and len(lines) * f.metrics("linespace") <= max(bh, avail_h):
                return size, lines
        return sizes[-1], wrap(text, font_for(sizes[-1]).measure, width)[:2]
    # 꼬리 줄이 붙은 문단은 원문 줄 수만큼 접어 쓴다: 첫 줄 상자로만 세면 1줄이라, 옆 빈 공간으로 한 줄로 길게 펴서
    # 원문 단 밖(왼쪽 목록·화면 끝)까지 나갔음
    n_lines = n_lines or max(1, round(bh / max(line_h, 1)))
    label = n_lines == 1 and bw < 400  # 한 줄짜리 짧은 라벨 (버튼·이름·탭)
    # 짧은 라벨은 한 단어가 글자 단위로 끊기지 않게('먼슬리카/드') 더 작게까지 줄여 본다
    min_scale = (0.4 if " " not in text else 0.5) if label else MIN_SCALE
    sizes = list(range(base, max(MIN_SIZE, int(base * min_scale)) - 1, -1))
    if label:
        # 둘레 배경을 재지 않은 라벨은 옆으로 넓히면 버튼 밖으로 삐져나오므로 1.6배까지만.
        # 잰 라벨은 배경이 이어지는 만큼까지: 1.6배로 막았더니 긴 한국어 이름이 둘레가 비어 있어도
        # 원문 크기의 60~75%로 줄었다 ('오퍼레이터 관리', '트라고디아', '메테오라/이트').
        # 다만 왼쪽 여유(room_l)는 반만: 왼쪽 이웃 라벨의 번역도 오른쪽으로 그 틈까지 넓어지므로
        # 다 쓰면 촘촘한 이름 목록에서 서로 맞붙었다 ('콘트레일'과 왼쪽으로 비켜선 '그레이 더 라이트닝베어러')
        cap = bw * 1.6 if room_l is None else max(bw * 1.6, avail_w - room_l / 2)
        avail_w = min(avail_w, cap)
    # 라벨은 띄어쓰기에서만 줄을 바꾸고, 한 단어는 이 크기 아래로 줄여도 안 들어갈 때에야 글자 단위로 나눈다.
    # 예전에는 '줄을 늘려 아래 빈 공간까지'가 더 작게 줄이기보다 먼저라 '메테오라/이트'처럼 낱말이 잘렸음
    split_below = base * 0.6 if label else float("inf")
    box_w = min(bw * 1.1, avail_w)  # 원래 자리 폭 (약간 여유). 쓸 수 있는 폭을 넘으면 화면 끝·옆 글 밖으로 잘림

    def lines_fit(size, width, height, max_lines=99):
        f = font_for(size)
        lines = wrap(text, f.measure, width, split_words=size < split_below)
        return lines if lines and len(lines) <= max_lines and len(lines) * f.metrics("linespace") <= height else None

    def in_box(size):  # 원래 자리 안 (폭은 약간 여유, 높이는 원래 줄 수만큼)
        ls = font_for(size).metrics("linespace")
        # 여러 줄이면 높이 여유(avail_h)를 넘는 줄 수는 받지 않는다 (원문 줄 수만큼은 늘 받아서 블록이 넘쳤음).
        # 한 줄은 글자 높이가 줄 간격보다 작아 위아래로 조금 넘쳐도 되므로 예전처럼
        height = max(bh, n_lines * ls) if n_lines == 1 else max(bh, min(n_lines * ls, avail_h))
        return lines_fit(size, box_w, height * 1.05)

    near = [s for s in sizes if s >= base * NEAR_SCALE]
    mid = [s for s in sizes if base * MID_SCALE <= s < base * NEAR_SCALE]
    small = [s for s in sizes if s < base * MID_SCALE]
    # 원래 줄 수 그대로: 자리 안 → 옆 빈 공간 (줄을 늘리면 아래 아이콘·버튼에 겹치기 쉬워 뒤로 미룸)
    for group in (near, mid):
        for fits in (in_box, lambda size: lines_fit(size, avail_w, avail_h, n_lines)):
            for size in group:
                lines = fits(size)
                if lines:
                    return size, lines
    # 줄을 늘려 아래 빈 공간까지 (원래 크기의 MID_SCALE 이상, 라벨은 띄어쓰기에서만)
    for size in near + mid:
        lines = lines_fit(size, avail_w, avail_h)
        if lines:
            return size, lines
    # 더 작게: 라벨은 낱말을 자르지 않는 크기(split_below 이상)를 먼저 다 해 본 뒤에 자르는 크기로
    for band in ([s for s in small if s >= split_below], [s for s in small if s < split_below]):
        for fits in (in_box, lambda size: lines_fit(size, avail_w, avail_h)):
            for size in band:
                lines = fits(size)
                if lines:
                    return size, lines
    # 말줄임 전에 최소 크기의 85%까지 조금 더 줄여 본다: 글이 잘리는 것보다 1~2px 작은 편이 낫다
    # (원래 크기를 원문에 맞춰 키웠더니 최소 크기도 따라 올라 '프라마닉스 더 프레리타'가 '프라마닉스 더…'로 잘렸음)
    for size in range(sizes[-1] - 1, max(MIN_SIZE, int(sizes[-1] * 0.85)) - 1, -1):
        for fits in (in_box, lambda size: lines_fit(size, avail_w, avail_h)):
            lines = fits(size)
            if lines:
                return size, lines
    # 3. 최소 크기에서 들어가는 줄까지만 쓰고 말줄임
    size = sizes[-1]
    f = font_for(size)
    lines = wrap(text, f.measure, avail_w)
    max_lines = max(1, int(avail_h // f.metrics("linespace")))
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = ellipsize(lines[-1], f.measure, avail_w)
    return size, lines
