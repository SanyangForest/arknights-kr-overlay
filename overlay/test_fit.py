"""글자 크기·배치(fit.py)·그리기(render.py) 시험. pytest 없이 직접 실행한다.

  .venv\\Scripts\\python.exe overlay\\test_fit.py

12-12 그리기 점검에서 찾은 문제를 기대값으로 담았다 (녹화 화면의 실제 상자·여유 폭 그대로):
같은 크기 원문인데 OCR 상자 높이 따라 크기가 들쭉날쭉, 긴 한국어 이름이 1.6배 폭 제한으로 작아짐('메테오라/이트'),
여러 줄 글이 1.4배로 넘침, 화면 끝에서 잘림, 어두운 바탕 빨강 글자의 흰 테두리, 느린 미리 곱하기.
게임·오버레이 창은 띄우지 않는다 (LayeredWindow는 메모리 DIB만 만들고 UpdateLayeredWindow는 부르지 않음).
실패가 하나라도 있으면 종료 코드 1.
"""

import ctypes
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

import fit  # noqa: E402
import render  # noqa: E402

FAILS = []
nf = render.natural_font


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ← {detail}" if detail else ""))
    if not ok:
        FAILS.append(name)


def item(ko, box, line_h, ink, avail, room_l):
    return {"ko": ko, "box": box, "line_h": line_h, "ink": ink, "avail": avail, "room_l": room_l}


def one_line_near_base(name, it):
    size, lines = render.fit_item(it, nf)
    base = fit.base_size(it["line_h"], nf, it["ink"])
    check(f"{name}: 한 줄, 원래 크기의 0.85배 이상", len(lines) == 1 and size >= base * 0.85, f"{size}/{base} {lines}")


# 1. 크기 기준: 잰 원문 높이 (OCR 상자 높이가 달라도 같은 원문이면 같은 크기)
check("같은 원문 높이 15px, 줄 높이 27·22 → 같은 크기",
      fit.base_size(27, nf, 15.0) == fit.base_size(22, nf, 15.0),
      f"{fit.base_size(27, nf, 15.0)} vs {fit.base_size(22, nf, 15.0)}")
h = nf(fit.base_size(24, nf, 15.0)).ink_ratio * fit.base_size(24, nf, 15.0)
check("한글 높이 = 원문 높이의 1.0~1.15배", 1.0 <= h / 15.0 <= 1.15, f"{h / 15.0:.2f}")
check("여러 줄을 통째로 잰 높이(줄 높이 1.05배 넘음)는 버리고 어림값",
      fit.base_size(30, nf, 60.0, multi=True) == fit.base_size(30, nf, None), f"{fit.base_size(30, nf, 60.0, multi=True)}")
check("한 줄 항목은 잰 값이 1.05배를 넘어도 크기가 뛰지 않음 (0.95배·1.1배가 같은 크기)",
      fit.base_size(30, nf, 28.5) == fit.base_size(30, nf, 33.0),
      f"{fit.base_size(30, nf, 28.5)} vs {fit.base_size(30, nf, 33.0)}")
check("작은 원문(9px)도 최소 판독 크기 14px부터", fit.base_size(22, nf, 9.0) == fit.READ_MIN, f"{fit.base_size(22, nf, 9.0)}")
old = fit.SCALE
fit.SCALE = 1.2
scaled = fit.base_size(24, nf, 15.0)
fit.SCALE = old
check("설정 '글자 크기'는 맨 끝에 곱함", abs(scaled - fit.base_size(24, nf, 15.0) * 1.2) <= 1, f"{scaled}")
fit.SCALE = 0.8
scaled = fit.base_size(22, nf, 9.0)
fit.SCALE = old
check("글자 크기를 줄이면 최소 판독 크기에도 곱함 (설정이 되돌려지지 않게)", scaled == round(fit.READ_MIN * 0.8), f"{scaled}")

# 2. 짧은 라벨: 배경이 이어지는 만큼 넓히고, 낱말을 자르지 않음 (녹화 화면의 상자·여유 폭)
one_line_near_base("陨星 → 메테오라이트 (app 0181)", item("메테오라이트", (647, 745, 687, 769), 24, 15.0, (107, 25), 1))
one_line_near_base("霜叶 → 프로스트리프 (app 0301)", item("프로스트리프", (401, 416, 443, 444), 24, 14.0, (102, 36), 69))
one_line_near_base("角色管理 → 오퍼레이터 관리 (session4 0029)", item("오퍼레이터 관리", (1382, 542, 1450, 569), 27, 15.0, (222, 32), 11))
one_line_near_base("酒神 → 트라고디아 (session13 0445)", item("트라고디아", (433, 800, 484, 830), 30, 19.0, (55, 31), 104))
it = item("블레미샤인", (485, 744, 526, 768), 24, 14.0, (41, 26), 2)
size, lines = render.fit_item(it, nf)
base = fit.base_size(24, nf, 14.0)
check("자리가 없는 한 낱말은 0.6배 아래에서야 글자 단위로 나눔", len(lines) == 1 or size < base * 0.6, f"{size}/{base} {lines}")
size, lines = fit.layout("오퍼레이터 관리", (1382, 542, 1450, 569), 27, 233, 32, nf, ink=15.0)  # room_l 모름(debug_render)
check("둘레 배경을 안 잰 라벨은 예전처럼 1.6배 폭까지", max(nf(size).measure(t) for t in lines) <= 68 * 1.6, f"{size} {lines}")
# 촘촘한 이름 목록: 왼쪽 여유는 반만 (왼쪽 이웃 '콘트레일' 번역과 맞붙지 않게)
it = item("그레이 더 라이트닝베어러", (697, 419, 782, 441), 22, 14.0, (123, 33), 48)
size, lines = render.fit_item(it, nf)
w = max(nf(size).measure(t) for t in lines)
check("왼쪽 여유(room_l)는 반까지만 씀", w <= 123 + 48 / 2 + 1, f"폭 {w}, 한도 {123 + 24}")

# 3. 원래 자리 안 폭은 쓸 수 있는 폭을 넘지 않음 (화면 오른쪽 끝 '폴리비전 박물관: 진화'가 8px 잘렸음)
it = item("폴리비전 박물관: 진화", (1381, 242, 1594, 296), 43, None, (213, 54), 0)
size, lines = render.fit_item(it, nf)
w = max(nf(size).measure(t) for t in lines)
check("화면 끝 라벨이 쓸 수 있는 폭 안", w <= 213, f"폭 {w} {lines}")

# 4. 여러 줄 블록: 통째로 잰 높이로 키우지 않고, 높이 여유를 넘는 줄 수는 받지 않음
it = item("첫째 줄 설명 문장입니다 둘째 줄 설명 문장입니다 셋째 줄", (100, 100, 400, 190), 30, 88.0, (300, 90), 0)
size, lines = render.fit_item(it, nf)
check("여러 줄 글이 높이 여유 안 (1.05배)", len(lines) * nf(size).linespace <= 90 * 1.05, f"{size}px {len(lines)}줄")
check("여러 줄 글 글꼴/줄 높이 ≤ 0.85", size / 30 <= 0.85, f"{size / 30:.2f}")

# 5. 글자 둘레 그림자: 색으로 뚜렷하면 없음
check("빨강(235,1,35) / 어두운 바탕(37,28,35): 테두리 없음", render.outline_for((235, 1, 35), (37, 28, 35), 20) is None)
o = render.outline_for((112, 112, 112), (50, 50, 50), 20)
check("회색 / 어두운 회색: 1px 반투명 검은 그림자", o == (1, (0, 0, 0, 120)), f"{o}")
arr = np.zeros((60, 300, 3), np.uint8)
arr[:] = (37, 28, 35)
it = {"ko": "규정 등급 16", "zh": "规程等级16", "box": (10, 10, 130, 38), "line_h": 28, "ink": 14.0, "avail": (201, 33),
      "room_l": 13, "bg": (37, 28, 35), "fg": (235, 1, 35), "how": "exact"}
render.STYLE = "natural"
render.attach_patch(it, arr)
txt = [im for im, _, z in render.item_layers(it) if z == 1][0]
a = np.asarray(txt)
check("빨강 글자 층에 흰 픽셀 없음", int(((a[..., :3].min(axis=2) > 200) & (a[..., 3] > 0)).sum()) == 0)

# 6. LayeredWindow.push: PIL 미리 곱하기 (화면에는 올리지 않음)
lw = render.LayeredWindow(0)
lw._update = lambda x, y, w, h: True
img = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
for i in range(25):
    d.rectangle((50 + i * 60, 50 + i * 30, 300 + i * 60, 90 + i * 30), fill=(200, 100, 50, 255))
d.text((100, 900), "반투명 가장자리 글자", font=nf(40).font, fill=(250, 250, 250, 255))
lw.push(img, 0, 0)
got = np.frombuffer(ctypes.string_at(lw.bits, 1920 * 1080 * 4), np.uint8).astype(np.int16)
src = np.asarray(img, dtype=np.uint16)
ref = np.empty((1080, 1920, 4), np.uint16)
ref[..., :3] = src[..., 2::-1] * src[..., 3:4] // 255
ref[..., 3] = src[..., 3]
ref = ref.reshape(-1).astype(np.int16)
alpha = np.repeat(src[..., 3].reshape(-1), 4)
full = (alpha == 0) | (alpha == 255)
check("push: 불투명·투명 픽셀은 옛 numpy 방식과 바이트가 같음", np.array_equal(got[full], ref[full]))
check("push: 반투명 픽셀은 1 차이 안 (반올림)", int(np.abs(got - ref).max()) <= 1)
ts = []
for _ in range(7):
    t = time.perf_counter()
    lw.push(img, 0, 0)
    ts.append(time.perf_counter() - t)
lw.free()
check("push 1920x1080 ≤ 20ms", np.median(ts) * 1000 <= 20, f"{np.median(ts) * 1000:.1f}ms")

print(f"\n{'모두 통과' if not FAILS else f'실패 {len(FAILS)}개'}")
sys.exit(1 if FAILS else 0)
