"""번역문을 원문 자리에 맞춰 배치한다 (다른 UI를 덮지 않도록).

글자 크기: 원문 중국어 글자의 실제 높이(잉크, overlay.ink_size)와 한글 높이가 같도록 (못 재면 OCR 줄 높이로 어림).
예전에는 OCR 줄 높이의 0.72배를 글꼴 크기로 써서 한글이 원문보다 평균 20% 작았다 (녹화 1,985줄 점검).

우선순위:
  1. 원래 크기에 가깝게(NEAR_SCALE 이상), 원래 줄 수로 원문 상자 안 → 옆 빈 공간.
  2. MID_SCALE까지 줄여 가며 1을 다시.
  3. 줄 수를 늘려 아래 빈 공간까지 (MID_SCALE 이상).
  4. 더 작게 줄여 상자 안 → 빈 공간, 그래도 넘치면 마지막 줄을 '…'로 줄인다.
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
# 원문 잉크 높이를 OCR 줄 높이에 견준 허용 범위 (재기 실패: 아이콘·그림 배경까지 잡히면 줄 높이 전체가 됨)
INK_MIN, INK_MAX = 0.66, 0.9
INK_FALLBACK = 0.8  # 잉크를 못 쟀을 때 원문 글자 높이 어림 (녹화 점검 중앙값 0.79)
HANGUL_INK = 0.92   # 글꼴 크기에 대한 한글 높이 비율 (글꼴이 ink_ratio를 알려 주지 않을 때)
SCALE = 1.0         # 글자 크기 배율 (설정 창 '글자 크기', settings.json text_scale). 오버레이가 바꿈


def free_space(box, others, screen_w, screen_h):
    """box에서 오른쪽·아래로 다른 글자 영역에 닿기 전까지 쓸 수 있는 폭과 높이."""
    x0, y0, x1, y1 = box
    right, bottom = screen_w, screen_h
    for ox0, oy0, ox1, oy1 in others:
        if (ox0, oy0, ox1, oy1) == box:
            continue
        if oy0 < y1 and oy1 > y0 and ox0 >= x1 - 2:      # 같은 줄, 오른쪽
            right = min(right, ox0 - GAP)
        if ox0 < x1 and ox1 > x0 and oy0 >= y1 - 2:      # 같은 열, 아래쪽
            bottom = min(bottom, oy0 - GAP)
    return max(x1 - x0, right - x0), max(y1 - y0, bottom - y0)


def wrap(text, measure, width):
    """띄어쓰기 단위로 줄바꿈하고, 한 단어가 폭보다 길면 글자 단위로 자른다."""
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


def base_size(line_h, font_for, ink=None):
    """원문과 같은 높이로 보일 한국어 글꼴 크기. ink = 원문 글자의 실제 높이(세로쓰기면 폭), 못 쟀으면 None."""
    lh = min(line_h, MAX_LINE_H)
    target = min(max(ink * min(1.0, MAX_LINE_H / max(line_h, 1)), lh * INK_MIN), lh * INK_MAX) if ink else lh * INK_FALLBACK
    ratio = getattr(font_for(100), "ink_ratio", HANGUL_INK)
    return max(MIN_SIZE, int(round(min(MAX_SIZE, target / ratio) * SCALE)))


def layout(text, box, line_h, avail_w, avail_h, font_for, vertical=False, ink=None):
    """(글자 크기, 줄 목록)을 고른다. font_for(size)는 measure 가능한 폰트를 돌려준다.

    vertical: 원문이 세로쓰기(홈의 '干/员' 같은 큰 메뉴 글자). 한국어는 가로로 눕혀
    원문 한 글자 크기로 쓰고, 오른쪽 빈 공간까지 펼친다 (좁은 폭에 세로로 쌓으면 '오퍼/레이/터'처럼 됨).
    """
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    base = base_size(line_h, font_for, ink)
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
    n_lines = max(1, round(bh / max(line_h, 1)))
    # 한 줄짜리 짧은 라벨(버튼 등)은 옆으로 넓히면 버튼 밖으로 삐져나오므로 더 줄여 보고, 넓혀도 1.6배까지만
    label = n_lines == 1 and bw < 400
    # 짧은 라벨은 한 단어가 글자 단위로 끊기지 않게('먼슬리카/드') 더 작게까지 줄여 본다
    min_scale = (0.4 if " " not in text else 0.5) if label else MIN_SCALE
    sizes = list(range(base, max(MIN_SIZE, int(base * min_scale)) - 1, -1))
    if label:
        avail_w = min(avail_w, bw * 1.6)

    def lines_fit(size, width, height, max_lines=99):
        f = font_for(size)
        lines = wrap(text, f.measure, width)
        return lines if len(lines) <= max_lines and len(lines) * f.metrics("linespace") <= height else None

    def in_box(size):  # 원래 자리 안 (폭은 약간 여유, 높이는 원래 줄 수만큼)
        return lines_fit(size, bw * 1.1, max(bh, n_lines * font_for(size).metrics("linespace")) * 1.05)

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
    # 줄을 늘려 아래 빈 공간까지 (원래 크기의 MID_SCALE 이상)
    for size in near + mid:
        lines = lines_fit(size, avail_w, avail_h)
        if lines:
            return size, lines
    # 더 작게
    for fits in (in_box, lambda size: lines_fit(size, avail_w, avail_h)):
        for size in small:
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
