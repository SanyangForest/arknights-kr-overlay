"""번역 상자를 픽셀 단위 투명도로 그린다 (레이어드 창 + UpdateLayeredWindow).

Tk의 투명색(-transparentcolor) 방식은 글자 가장자리를 투명한 바탕과 섞을 수 없어 계단처럼 깨지고 색 테두리가 남는다.
PIL로 창 전체 크기의 RGBA 그림을 그려 한 번에 올리면 부드러운 글자, 둥근 상자, 서서히 나타나기를 쓸 수 있다.
창 자체(클릭 통과, 캡처 제외)는 overlay.py가 만든 Tk 창을 그대로 쓴다.
"""

import ctypes
from ctypes import wintypes

from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import fit
import paths
from fit import layout

FONT_PATH = "C:/Windows/Fonts/malgun.ttf"
BOLD_PATH = "C:/Windows/Fonts/malgunbd.ttf"
# 자연스럽게 그리기(natural)의 글꼴: 게임 중국어 글꼴(본고딕 SC)과 같은 집안인 본고딕 KR(Noto Sans KR).
# 함께 넣은 글꼴(overlay/fonts)이 먼저, 없으면 Windows에 깔린 것, 그것도 없으면 맑은 고딕
NOTO_PATHS = [paths.CODE / "fonts" / "NotoSansKR-VF.ttf", Path("C:/Windows/Fonts/NotoSansKR-VF.ttf")]
NOTO_PATH = next((str(p) for p in NOTO_PATHS if p.exists()), None)
# 그리는 방식: "natural" = 원문 글자만 지우고(주변 배경으로 메움) 그 자리에 한국어를 씀 (한국어판처럼),
# "box" = 배경색 상자로 덮고 한국어를 씀 (예전 방식). overlay.py가 settings.json의 render_style로 정한다
STYLE = "natural"
PAD = 3
RADIUS = 5
BUSY_BG = 0.45  # 원문 상자에서 배경색과 다른 픽셀이 이 비율을 넘으면 배경이 그림 (make_patch)
# 등급 색 (공개모집 패널)
RARITY_COLOR = {6: (255, 127, 39), 5: (255, 208, 64), 4: (205, 170, 255), 3: (170, 170, 170), 1: (190, 220, 255)}

# 함수 모양(argtypes)을 따로 정하므로 ctypes.windll 공용 객체가 아닌 별도 객체를 쓴다.
# 공용 객체를 바꾸면 overlay.grab_window처럼 기본 모양을 믿는 다른 코드가 깨진다 (GetDC가 64비트 핸들을 돌려줌)
PANELS = ("recruit", "panel")  # 원문을 덮지 않고 옆에 띄우는 정보 패널 (공개모집 조합, 스테이지 드롭 등)

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32")


class PilFont:
    """fit.layout이 쓰는 Tk 글꼴과 같은 모양(measure, metrics('linespace'))의 PIL 글꼴."""

    def __init__(self, size, bold=False, natural=False):
        if natural and NOTO_PATH:
            self.font = ImageFont.truetype(NOTO_PATH, size)
            self.font.set_variation_by_axes([700 if bold else 500])
        else:
            self.font = ImageFont.truetype(BOLD_PATH if bold else FONT_PATH, size)
        ascent, descent = self.font.getmetrics()
        self.linespace = ascent + descent
        box = self.font.getbbox("한")
        self.ink_ratio = (box[3] - box[1]) / size  # 글꼴 크기에 대한 한글 높이 (fit.base_size가 원문 높이에 맞출 때 씀)

    def measure(self, text):
        return int(self.font.getlength(text))

    def metrics(self, what):
        return self.linespace


_fonts = {}


def font(size, bold=False, natural=False):
    key = (size, bold, natural)
    if key not in _fonts:
        _fonts[key] = PilFont(size, bold, natural)
    return _fonts[key]


def natural_font(size):
    return font(size, natural=True)


def lum(c):
    return (c[0] * 299 + c[1] * 587 + c[2] * 114) / 1000


def fill_from_around(img, mask, line_h, prefer=None):
    """mask 자리를 둘레 픽셀의 가중 평균으로 메운다 (정규화한 흐림: 가려진 픽셀은 빼고 평균).

    cv2.inpaint는 글이 많은 화면에서 항목 20개에 0.9초 걸려 못 씀. 상자 흐림은 크기와 상관없이 빨라 1ms 안팎.
    좁은 창(글자 높이)으로 먼저 메우고, 그 안에 둘레 픽셀이 거의 없는 자리는 넓은 창으로.
    prefer: 먼저 쓸 둘레 픽셀 (배경색과 비슷한 것). 작은 버튼('被动')의 글자를 버튼 밖 어두운 색으로 메워
    버튼 가운데가 뚫려 보였음. 그런 픽셀이 근처에 넉넉히 있으면 그것만으로 메우고, 나머지는 아무 둘레 픽셀로.
    """
    out = img.astype(np.float32)
    todo = mask > 0
    passes = []
    if prefer is not None:
        passes.append((prefer & (mask == 0), 0.15))
    passes.append((mask == 0, 0.05))
    for keep_mask, need in passes:
        keep = keep_mask.astype(np.float32)
        src = img.astype(np.float32) * keep[..., None]
        for k in (max(5, int(line_h) | 1), max(15, int(line_h * 3) | 1)):
            den = cv2.blur(keep, (k, k))
            num = cv2.blur(src, (k, k))
            ok = todo & (den > need)
            out[ok] = num[ok] / den[ok][:, None]
            todo &= ~ok
            if not todo.any():
                break
        if not todo.any():
            break
    if todo.any():
        out[todo] = np.median(img[mask == 0], axis=0) if (mask == 0).any() else 0
    return np.clip(out, 0, 255).astype(np.uint8)


def make_patch(arr, box, bg, line_h, fg=None):
    """원문 글자를 지운 배경 조각: (RGBA 그림, 상자 왼쪽 위에서의 위치). 자연스럽게 그리기에서 원문 자리에 덮는다.

    상자 안에서 배경색(bg)과 뚜렷이 다른 픽셀(글자와 그 테두리)을 조금 넓혀 표시하고, 주변 배경으로 메운다
    (fill_from_around). 버튼 무늬·그러데이션이 그대로 남아 상자를 덮은 티가 나지 않는다. 가장자리는 서서히 투명하게.
    배경이 그림(배너·지도)이라 배경색과 다른 픽셀이 상자 대부분이면, 글자색(fg)에 가까운 픽셀만 지운다:
    전부 지우면 그림 위에 흐린 네모가 남았음 ('礼包限时上架' 배너, 지도 위로 넘친 스킬 설명).
    """
    x0, y0, x1, y1 = (int(v) for v in box)
    H, W = arr.shape[:2]
    m = max(2, int(line_h * 0.12))
    cx0, cy0, cx1, cy1 = max(0, x0 - m * 2), max(0, y0 - m * 2), min(W, x1 + m * 2), min(H, y1 + m * 2)
    if cx1 - cx0 < 4 or cy1 - cy0 < 4:
        return None
    crop = np.ascontiguousarray(arr[cy0:cy1, cx0:cx1, :3])
    diff = np.abs(crop.astype(np.int16) - np.array(bg, dtype=np.int16)).max(axis=2)
    mask = np.zeros(diff.shape, np.uint8)
    ix0, iy0 = max(0, x0 - m - cx0), max(0, y0 - m - cy0)
    ix1, iy1 = min(cx1, x1 + m) - cx0, min(cy1, y1 + m) - cy0
    far = diff > 48
    text = far[iy0:iy1, ix0:ix1]
    busy = text.size and text.mean() > BUSY_BG
    if busy and fg is not None:
        near_fg = np.abs(crop[iy0:iy1, ix0:ix1].astype(np.int16) - np.array(fg, dtype=np.int16)).max(axis=2) < 64
        if near_fg.mean() > 0.03:  # 글자색 픽셀이 거의 없으면 fg를 잘못 잰 것: 예전처럼 전부
            text = text & near_fg
    mask[iy0:iy1, ix0:ix1] = text.astype(np.uint8) * 255
    k = max(3, m * 2 + 1)
    mask = cv2.dilate(mask, np.ones((k, k), np.uint8))
    clean = ~far
    if not busy and fg is not None:
        near = neighbour_ink(crop, far, (x0 - cx0, y0 - cy0, x1 - cx0, y1 - cy0), fg, line_h)
        if near.any():
            # 글자 둘레의 흐린 픽셀까지 남기고, 지운 자리를 메우는 데도 쓰지 않는다 (얼룩이 번짐)
            near = cv2.dilate(near.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
            mask[near] = 0
            clean &= ~near
    # 배경이 단색 계열(버튼·패널)이면 배경색과 비슷한 픽셀로 먼저 메운다 (버튼 밖 색이 스며들지 않게)
    filled = fill_from_around(crop, mask, line_h, None if busy else clean) if mask.any() else crop
    # 덮을 범위: 상자 + m, 그 바깥 m은 서서히 투명하게
    alpha = np.zeros(diff.shape, np.float32)
    alpha[iy0:iy1, ix0:ix1] = 1.0
    alpha = cv2.blur(alpha, (m * 2 + 1, m * 2 + 1))
    alpha = np.clip(alpha * 2.0, 0, 1)
    rgba = np.dstack([filled, (alpha * 255).astype(np.uint8)])
    return Image.fromarray(rgba, "RGBA"), (cx0 - x0, cy0 - y0)


def neighbour_ink(crop, far, box, fg, line_h):
    """far(배경과 다른 픽셀) 중 상자 밖에서 들어온 이웃 글자: 조각 위·아래 가장자리에 닿고 대부분이 상자 밖에 있으며,
    글자 크기이고 원문과 글자색이 비슷한 덩어리 (버튼·알약 판 바깥의 배경이나 테두리 선은 해당 없음). 같은 쪽에 둘 넘게 있을 때만
    글줄로 본다 (그림·아이콘 조각 하나가 남아 얼룩지지 않게).

    상자보다 조금 넓게 지우므로 바로 윗줄 글자의 아랫부분이 같이 지워졌다 (스테이지 이름 위의 'OPERATION UR-5', 12-17).
    상자 밖으로 조금 나온 원문 획은 조각 가장자리까지 닿지 않거나 대부분이 상자 안이라 그대로 지운다.
    """
    n, labels, stats, _ = cv2.connectedComponentsWithStats(far.astype(np.uint8), connectivity=8)
    H, W = far.shape
    x, y, w, h, size = stats.T
    # 한 글자, 또는 글자끼리 붙어 길고 낮으면서 속이 빈 것 ('OPERATION'). 꽉 찬 것은 테두리 선
    letter = (w <= line_h) | ((h <= line_h * 0.5) & (size < w * h * 0.65))
    edge = ((y == 0) | (y + h == H)) & (x > 0) & letter & (size >= 4)
    x0, y0, x1, y1 = (max(0, v) for v in box)
    inside = np.bincount(labels[y0:y1, x0:x1].ravel(), minlength=n)
    other = edge & (inside < size * 0.2)
    other[0] = False
    for i in np.flatnonzero(other):
        # 얇은 글자는 가장자리 흐린 픽셀이 대부분이라, 글자색에 가장 가까운 쪽 픽셀로 견준다
        dist = np.abs(crop[labels == i].astype(np.int16) - np.array(fg, dtype=np.int16)).max(axis=1)
        other[i] = np.percentile(dist, 20) < 80
    for side in (y == 0, y + h == H):
        if (other & side).sum() < 2:
            other &= ~side
    return other[labels]


def text_color(bg, fg=None):
    """원문 글자색(fg)이 배경과 구별되면 그 색, 아니면 배경 밝기에 맞춰 흰색/검은색.

    예전에는 밝기 차이 90 이상만 원문 색을 써서, 밝은 회색 위 파란 날짜('25日后过期')가 검은색,
    어두운 바탕의 흐린 회색(누를 수 없는 '收取')이 흰색으로 바뀌었다. 밝기 차이가 작아도 색이 뚜렷이 다르면 원문 색.
    """
    if fg is not None:
        dist = sum((a - b) ** 2 for a, b in zip(fg, bg)) ** 0.5
        if abs(lum(fg) - lum(bg)) >= 45 or dist >= 110:
            return tuple(fg)
    return (255, 255, 255) if lum(bg) < 140 else (17, 17, 17)


def outline_for(fg, bg, size):
    """글자 둘레 그림자 (굵기 px, RGBA 색). 필요 없으면 None.

    글자색과 바탕이 RGB로 가까울 때만 (거리 110 미만, text_color와 같은 잣대). 예전에는 밝기 차(45 미만)만 봐서
    어두운 바탕의 빨강 '规程等级16'(235,1,35 / 37,28,35)처럼 색으로 뚜렷한 글자에도 2px 흰 테두리를 둘러 글자가 뭉개졌다.
    굵기는 크기에 비례해 1px 안팎(24px마다 1px). 색은 바탕 쪽으로 더 밀어낸 반투명 (글자가 바탕보다 밝으면 검정, 어두우면 흰색):
    예전처럼 어두운 바탕에 흰 테두리면 글자가 굵고 번져 보였다.
    """
    if sum((a - b) ** 2 for a, b in zip(fg, bg)) ** 0.5 >= 110:
        return None
    return max(1, round(size / 24)), ((0, 0, 0, 120) if lum(fg) >= lum(bg) else (255, 255, 255, 120))


def fit_item(it, font_for):
    """(글자 크기, 줄 목록): 오른쪽 빈 공간에 왼쪽으로 비켜설 수 있는 폭(room_l)까지 더해 맞춘다.

    room_l도 따로 넘긴다: 둘레 배경을 잰 항목(room_l 있음)은 짧은 라벨도 배경이 이어지는 만큼 넓힐 수 있다 (fit.layout).
    """
    aw, ah = it["avail"]
    room_l = it.get("room_l")
    return layout(it["ko"], it["box"], it["line_h"], aw + (room_l or 0), ah, font_for,
                  it.get("vertical", False), it.get("ink"), room_l=room_l, n_lines=it.get("n_lines"))


def place_x(it, tx, text_w):
    """글 왼쪽 x: 오른쪽 빈 공간(avail)을 넘으면 왼쪽으로 비켜선다 (오른쪽 맞춤 글: 메일 목록 날짜). room_l까지만."""
    x0 = it["box"][0]
    lo, hi = x0 - it.get("room_l", 0), x0 + it["avail"][0]
    if tx + text_w > hi:
        tx = hi - text_w
    return max(lo, tx)


def item_layer(it):
    """번역 상자 하나를 그린 (그림, 왼쪽 위 좌표, 덮은 자리). 덮은 자리는 오버레이 창 좌표."""
    x0, y0, x1, y1 = it["box"]
    bg = tuple(it["bg"])
    if it.get("how") in PANELS:
        return panel_layer(it)
    if not it["ko"]:  # 윗줄 번역에 포함된 줄바꿈 꼬리: 원문만 가림
        rect = (x0 - 2, y0 - 2, x1 + 2, y1 + 2)
        img = Image.new("RGBA", (rect[2] - rect[0], rect[3] - rect[1]), bg + (255,))
        return img, rect[:2], rect
    size, lines = fit_item(it, font)
    f = font(size)
    text_h = len(lines) * f.linespace
    ty = y0 + max(0, (y1 - y0 - text_h) // 2)
    text_w = max((f.measure(line) for line in lines), default=0)
    tx = place_x(it, x0, text_w)
    rect = (min(x0, tx) - PAD, min(y0, ty) - PAD, max(x1, tx + text_w) + PAD, max(y1, ty + text_h) + PAD)
    w, h = rect[2] - rect[0], rect[3] - rect[1]
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img, "RGBA")
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=min(RADIUS, h // 3), fill=bg + (255,))
    fg = text_color(bg, it.get("fg")) + (255,)
    for i, line in enumerate(lines):
        d.text((tx - rect[0], ty - rect[1] + i * f.linespace), line, font=f.font, fill=fg)
    return img, rect[:2], rect


def natural_layers(it):
    """자연스럽게 그리기: [(원문을 지운 배경 조각, 자리, 0), (한국어 글자, 자리, 1)] — 상자 없이 원문 글자색으로.

    배경 조각(층 0)을 모든 항목에서 먼저 그리고 글자(층 1)를 그 위에 그린다: 조각 가장자리가 이웃 번역의 글자를
    가리지 않게 ('현재' 조각이 바로 아래 '임무 완료' 윗부분을 지웠음).
    짧은 라벨(버튼·탭)은 원문 자리 가운데에, 긴 글은 원문 왼쪽에 맞춘다. 배경과 글자색이 비슷하면 얇은 그림자 (outline_for).
    """
    x0, y0, x1, y1 = it["box"]
    patch, (px, py) = it["patch"]
    out = [(patch, (x0 + px, y0 + py), 0)]
    ko = it["ko"]
    if not ko:  # 줄바꿈 꼬리: 원문만 지움
        return out
    size, lines = fit_item(it, natural_font)
    f = natural_font(size)
    text_h = len(lines) * f.linespace
    text_w = max((f.measure(line) for line in lines), default=0)
    ty = y0 + (y1 - y0 - text_h) // 2
    if len(lines) > 1 and text_h > y1 - y0:
        # 원문보다 줄이 늘어 아래 빈 공간(꼬리 줄 자리 등)으로 내려가는 글: 첫 줄을 원문 첫 줄에 맞추고 아래로
        # (가운데 맞춤이면 위 글자(스테이지 이름)를 덮었음)
        ty = y0 + (min(it["line_h"], y1 - y0) - f.linespace) // 2
    short = len(lines) == 1 and len(it["zh"]) <= 8 and not it.get("vertical") and text_w <= (x1 - x0) * 1.4
    tx = place_x(it, x0 + ((x1 - x0) - text_w) // 2 if short else x0, text_w)
    bg = tuple(it["bg"])
    fg = text_color(bg, it.get("fg"))
    o, edge = outline_for(fg, bg, size) or (0, None)
    img = Image.new("RGBA", (text_w + o * 2 + 2, text_h + o * 2 + 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(img, "RGBA")
    for i, line in enumerate(lines):
        pos = (o + (((text_w - f.measure(line)) // 2) if short else 0), o + i * f.linespace)
        d.text(pos, line, font=f.font, fill=fg + (255,), **({"stroke_width": o, "stroke_fill": edge} if o else {}))
    out.append((img, (tx - o, ty - o), 1))
    return out


def item_layers(it):
    """번역 항목 하나를 그린 층들 [(그림, 왼쪽 위 좌표, 층)]. 층 0 = 원문 지우기, 1 = 번역 상자·글자, 2 = 정보 패널.

    화면 전체를 그릴 때 층 번호 순서로 쌓는다 (같은 층 안에서는 넘겨준 순서).
    """
    if STYLE == "natural" and it.get("patch") is not None and it.get("how") not in PANELS:
        return natural_layers(it)
    img, pos, _ = item_layer(it)
    return [(img, pos, 2 if it.get("how") in PANELS else 1)]


def panel_layer(it):
    """정보 패널: [(글, 색)] 줄. 색은 (r, g, b) 또는 등급 숫자(RARITY_COLOR).

    자리: 기준 상자(it['box']) 바로 아래, 자리가 없으면 위. place='left'면 기준 상자 왼쪽 (스테이지 상세 칸 옆).
    """
    rows = it["rows"]
    size = int(max(14, min(26, it["line_h"] * 0.7)) * fit.SCALE)
    title, body = font(size, bold=True), font(size)
    width = max([title.measure(it["title"])] + [body.measure(t) for t, _ in rows]) + size * 2
    width = min(width, it["avail"][0])
    pad = size // 2
    h = title.linespace + len(rows) * body.linespace + pad * 3
    img = Image.new("RGBA", (int(width), int(h)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img, "RGBA")
    d.rounded_rectangle((0, 0, img.width - 1, img.height - 1), radius=RADIUS * 2, fill=(18, 20, 26, 238),
                        outline=(255, 255, 255, 40))
    d.text((size, pad), it["title"], font=title.font, fill=(255, 255, 255, 255))
    y = pad * 2 + title.linespace
    for text, color in rows:
        while body.measure(text) > width - size * 2 and len(text) > 4:
            text = text[:-2] + "…"
        rgb = tuple(color) if isinstance(color, (tuple, list)) else RARITY_COLOR.get(color, (220, 220, 220))
        d.text((size, y), text, font=body.font, fill=rgb + (255,))
        y += body.linespace
    sw, sh = it["screen"]
    bx0, by0, bx1, by1 = it["box"]
    gap = size // 2
    if it.get("place") == "left":
        x = max(10, bx0 - gap * 2 - img.width)
        top = max(10, min(by0, sh - img.height - 10))
    else:
        x = max(10, min(bx0, sw - img.width - 10))
        top = by1 + gap if by1 + gap + img.height <= sh - 10 else max(10, by0 - gap - img.height)
    return img, (x, top), (x, top, x + img.width, top + img.height)


def compose(size, layers):
    """[(그림, 좌표, 투명도 0~1)] → 창 크기 RGBA 그림."""
    canvas = Image.new("RGBA", size, (0, 0, 0, 0))
    for img, pos, alpha in layers:
        if alpha < 1:
            a = img.getchannel("A").point(lambda v: int(v * alpha))
            img = img.copy()
            img.putalpha(a)
        canvas.alpha_composite(img, dest=(int(pos[0]), int(pos[1])))
    return canvas


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
                                   wintypes.HANDLE, wintypes.DWORD]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wintypes.HDC]
user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.GetWindowLongW.restype = ctypes.c_long
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
user32.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                       ctypes.POINTER(wintypes.SIZE), wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                       wintypes.COLORREF, ctypes.POINTER(_BLENDFUNCTION), wintypes.DWORD]


class LayeredWindow:
    """WS_EX_LAYERED 창에 RGBA 그림을 올린다 (창 크기가 같으면 DIB를 다시 쓰고, 바뀌면 새로 만든다)."""

    def __init__(self, hwnd):
        self.hwnd = hwnd
        self.size = None
        self.mem = self.bmp = self.old = None
        self.bits = ctypes.c_void_p()
        self.failures = 0

    def _alloc(self, w, h):
        self.free()
        screen = user32.GetDC(None)
        self.mem = gdi32.CreateCompatibleDC(screen)
        user32.ReleaseDC(None, screen)
        bmi = _BITMAPINFOHEADER(ctypes.sizeof(_BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        self.bmp = gdi32.CreateDIBSection(self.mem, ctypes.byref(bmi), 0, ctypes.byref(self.bits), None, 0)
        self.old = gdi32.SelectObject(self.mem, self.bmp)
        self.size = (w, h)

    def push(self, img, x, y):
        w, h = img.size
        if self.size != (w, h):
            self._alloc(w, h)
        # UpdateLayeredWindow는 색에 투명도를 미리 곱한(premultiplied) BGRA를 받는다.
        # PIL의 'RGBa'(미리 곱한 RGBA)를 BGRa 순서로 꺼내면 한 번에 된다: 예전 numpy uint16 곱셈은 1920x1080에서
        # 44~114ms로 Tk 스레드를 멈췄고, 이것은 4~5배 빠르다. 완전 불투명·투명 픽셀은 바이트가 같고,
        # 반투명 픽셀은 PIL이 반올림해 예전(버림)과 1 차이까지 난다
        data = img.convert("RGBa").tobytes("raw", "BGRa")
        ctypes.memmove(self.bits, data, len(data))
        ok = self._update(x, y, w, h)
        if not ok:
            # 실패하면 창이 그림 대신 Tk 기본 회색 바탕으로 보여 게임을 통째로 가린다 (관리자 권한 실행에서 겪음).
            # WS_EX_LAYERED를 껐다 켜서 레이어 상태를 처음으로 되돌린 뒤 한 번 더 해 본다
            err = ctypes.get_last_error()
            style = user32.GetWindowLongW(self.hwnd, -20)
            user32.SetWindowLongW(self.hwnd, -20, style & ~0x80000)
            user32.SetWindowLongW(self.hwnd, -20, style | 0x80000)
            ok = self._update(x, y, w, h)
            self.failures += 1
            if self.failures <= 3:
                print(f"UpdateLayeredWindow 실패 (오류 {err}) → 레이어 초기화 후 {'성공' if ok else '또 실패 ' + str(ctypes.get_last_error())}",
                      flush=True)
        return bool(ok)

    def _update(self, x, y, w, h):
        screen = user32.GetDC(None)
        blend = _BLENDFUNCTION(0, 0, 255, 1)  # AC_SRC_OVER, AC_SRC_ALPHA
        ok = user32.UpdateLayeredWindow(self.hwnd, screen, ctypes.byref(wintypes.POINT(x, y)),
                                        ctypes.byref(wintypes.SIZE(w, h)), self.mem,
                                        ctypes.byref(wintypes.POINT(0, 0)), 0, ctypes.byref(blend), 2)  # ULW_ALPHA
        user32.ReleaseDC(None, screen)
        return ok

    def free(self):
        if self.mem:
            gdi32.SelectObject(self.mem, self.old)
            gdi32.DeleteObject(self.bmp)
            gdi32.DeleteDC(self.mem)
            self.mem = self.bmp = self.old = None
            self.size = None


def attach_patch(it, arr):
    """자연스럽게 그리기면 항목에 원문을 지운 배경 조각을 붙인다 (그 화면 arr에서). 정보 패널은 해당 없음."""
    if STYLE == "natural" and it.get("how") not in PANELS and "patch" not in it:
        it["patch"] = make_patch(arr, it["box"], it["bg"], it["line_h"], it.get("fg"))
    return it
