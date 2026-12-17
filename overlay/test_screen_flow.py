"""PC 화면 처리 확인: 상자 관리(Overlay), 화면 전환 판단(Worker._detect_change), 화면 기억(memory.py), 스토리 단추.

게임·오버레이 창 없이 돈다 (Tk 창을 만들지 않고 Overlay의 상자 관리만 씀). 기억은 임시 폴더만 쓰고, 그림은 저장하지 않는다.
python -m pytest test_screen_flow.py 또는 python test_screen_flow.py (걸린 시간도 출력)
"""

import io
import queue
import sys
import tempfile
import time
import types
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import memory as M
import overlay as ov
import read_sched

FONT = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 28)
SIZE = (1280, 800)
GEOM = (0, 0) + SIZE


def frame(texts, bg=(60, 70, 90), dim=1.0):
    img = Image.new("RGB", SIZE, bg)
    d = ImageDraw.Draw(img)
    for (x, y), t in texts:
        d.text((x, y), t, font=FONT, fill=(235, 235, 235))
    return (np.asarray(img).astype(np.float32) * dim).clip(0, 255).astype(np.uint8)


def gray_of(a):
    return cv2.cvtColor(a, cv2.COLOR_RGB2GRAY)


def bbox(x, y, t):
    l, tp, r, b = FONT.getbbox(t)
    return (x + l - 2, y + tp - 2, x + r + 2, y + b + 2)


def item(zh, box, ko, how="exact"):
    return {"key": ov.normalize(zh), "box": box, "line_h": box[3] - box[1], "vertical": False, "zh": zh,
            "how": how, "ko": ko, "full_zh": zh, "bg": (60, 70, 90), "fg": (235, 235, 235), "ink": None}


def make_overlay(memory=None):
    """Tk 창 없이 상자 관리만 쓰는 Overlay."""
    o = ov.Overlay.__new__(ov.Overlay)
    o.shown_items, o.next_id, o.geometry = {}, 0, GEOM
    o.memory, o.visible, o.last_clear, o.draw_lat = memory, True, 0.0, []
    o.log, o.trace_lines = io.StringIO(), []
    o.trace = o.trace_lines.append
    o.root = types.SimpleNamespace(geometry=lambda *a: None)
    o.worker = types.SimpleNamespace(motion=np.zeros((108, 192), np.float32))
    o.last_img = None
    return o


def entry(it, crop, born=1.0, added=1.0, hits=3):
    return {"item": it, "misses": 0, "born": born, "added": added, "hits": hits, "crop": crop}


def thumb_of(a):
    return np.asarray(Image.fromarray(gray_of(a)).resize((192, 108)), dtype=np.float32)


def make_worker():
    w = ov.Worker.__new__(ov.Worker)
    w.out, w.prev_thumb, w.last_thumb, w.last_cap = queue.Queue(), None, None, 0.0
    w.motion = np.zeros((108, 192), np.float32)
    w.sched, w.cleared, w.stats = read_sched.ReadScheduler(), False, ov.Worker._new_stats()
    w.last_motion_log = time.time() + 1e9  # '움직이는 부분' 출력 끔
    return w


def test_memory_box_judged_by_same_frame_ocr():
    """기억으로 띄운 상자는 같은 화면(t_cap)의 OCR 결과로 판단된다: 팝업 글에 70% 덮이면 지워짐."""
    o = make_overlay()
    f = frame([((438, 430), "合成玉"), ((233, 420), "桌腿、扶手、坐垫，什么都有")])
    g = gray_of(f)
    a, b = bbox(438, 430, "合成玉"), bbox(233, 420, "桌腿、扶手、坐垫，什么都有")
    mem = item("合成玉", a, "합성옥")
    mem["mem_crop"] = ov.crop_of(g, a)
    t_cap = time.time()
    o.screen_event("fast", (GEOM, [mem], f, g, t_cap))
    e = next(iter(o.shown_items.values()))
    assert e["added"] == t_cap and "mem_crop" not in e["item"]
    time.sleep(0.01)
    o.screen_event("result", (GEOM, [item("桌腿、扶手、坐垫，什么都有", b, "책상 다리…")], 1, f, None, t_cap, g))
    assert [x["item"]["zh"] for x in o.shown_items.values()] == ["桌腿、扶手、坐垫，什么都有"]


def test_memory_box_kept_when_glyph_present():
    """OCR이 못 읽어도 기억한 글자 그림이 그대로 보이면 남는다."""
    o = make_overlay()
    f = frame([((587, 140), "今日配给")])
    g = gray_of(f)
    bx = bbox(587, 140, "今日配给")
    mem = item("今日配给", bx, "오늘의 보급")
    mem["mem_crop"] = ov.crop_of(g, bx)
    t_cap = time.time()
    o.screen_event("fast", (GEOM, [mem], f, g, t_cap))
    o.screen_event("result", (GEOM, [], 1, f, None, t_cap, g))
    assert len(o.shown_items) == 1


LABELS = [((900, 100), "基建"), ((900, 200), "干员"), ((900, 300), "采购中心"), ((900, 400), "仓库")]
BANNER = ((54, 690), "礼包限时上架")


def test_partial_clear_keeps_other_boxes():
    """배너 자리만 크게 바뀌면 그 자리 상자만 지우고 나머지는 born까지 그대로. 화면 대부분이 바뀌면 모두 지움."""
    w = make_worker()
    f1 = frame(LABELS + [BANNER])
    f2 = f1.copy()
    f2[380:800, 0:820] = (200, 170, 60)  # 왼쪽 아래(배너 자리)만 다른 그림
    w._detect_change(thumb_of(f1), 1.0)
    w.motion[0:20, 150:190] = 0.5        # 배너와 먼 자리의 움직임 기억
    while not w.out.empty():
        w.out.get()
    # 전환은 처음 본 캡처에서 바로 알리고(OCR은 바뀌는 중이라 미룸), 다음 캡처에 그대로면 그때 읽음
    assert w._detect_change(thumb_of(f2), 2.0) == (None, True) and w.stats["why"]["부분 전환"] == 1
    kind, (t, _prev, mask) = w.out.get()
    assert kind == "clear" and mask is not None and 0 < mask.mean() < ov.SCENE_FRACTION
    assert w.motion[0:20, 150:190].min() > 0.4 and w.motion[mask].max() == 0  # 바뀐 칸만 다시 배움

    o = make_overlay()
    g1 = gray_of(f1)
    for k, ((x, y), text) in enumerate(LABELS + [BANNER]):
        b = bbox(x, y, text)
        o.shown_items[k + 1] = entry(item(text, b, f"ko{k}"), ov.crop_of(g1, b), born=0.5 + k)
    born = {k: e["born"] for k, e in o.shown_items.items()}
    o.screen_event("clear", (time.time(), 1.0, mask))
    assert sorted(e["item"]["zh"] for e in o.shown_items.values()) == sorted(t for _, t in LABELS)
    assert all(e["born"] == born[k] for k, e in o.shown_items.items())

    assert w._detect_change(thumb_of(f2), 2.2)[0] == "변화" and w.out.empty()
    assert w._detect_change(thumb_of(np.full_like(f1, 30)), 3.0) == (None, True)
    assert w.out.get()[1][2] is None  # 표시 없음 = 모두 지움
    o.screen_event("clear", (time.time(), 2.0, None))
    assert not o.shown_items


def test_late_result_does_not_survive_clear():
    """인식이 길어 앞 화면(t1)의 결과를 다음 화면(t2)의 전환 알림과 같이 처리해도, 앞 화면 상자는 그 전환에서 지워진다.

    (검토에서 찾은 경합: 새 상자의 added를 처리 시각으로 두어 clear(t2)·fast(t2)·result(t2)를 모두 빠져나가 0.3~0.6초 남았음)
    """
    o = make_overlay()
    f = frame([((600, 300), "开始行动")])
    g = gray_of(f)
    t1 = time.time()
    t2 = t1 + 0.25
    time.sleep(0.3)  # 처리 시각이 t2보다 늦게
    o.screen_event("result", (GEOM, [item("开始行动", bbox(600, 300, "开始行动"), "작전 개시")], 1, f, None, t1, g))
    assert len(o.shown_items) == 1 and next(iter(o.shown_items.values()))["added"] == t1
    o.screen_event("clear", (t2, t1, None))
    assert not o.shown_items


def _run_sched(states, dt=0.2):
    """states: 캡처마다 화면 번호 (같은 번호 = 픽셀까지 같은 화면). 읽은 시각 목록.
    dirty = 마지막으로 읽은 화면과 다름, moving = 바로 앞 캡처와 다름 (처음 캡처는 비교할 것이 없어 멈춘 것으로)."""
    s, reads, read_state, prev = read_sched.ReadScheduler(), [], None, None
    for i, st in enumerate(states):
        t = round(i * dt, 3)
        if s.decide(t, st != read_state, prev is not None and st != prev):
            reads.append(t)
            read_state = st
        prev = st
    return s, reads


def test_settle_waits_for_typewriter():
    """글자가 한 자씩 그려지는 1초 동안은 읽지 않고, 멈춘 첫 캡처에서 한 번 읽는다 (덜 그려진 조각을 번역하지 않음)."""
    _, reads = _run_sched([0, 0, 0, 1, 2, 3, 4, 5, 5, 5, 5])
    assert reads == [0.0, 1.6], reads  # 처음 화면, 그리고 다 그려진 뒤 첫 캡처에서만


def test_settle_bounded_on_busy_screen():
    """쉬지 않고 바뀌는 화면(전투)도 1초마다는 읽지만, 캡처마다 읽지는 않는다."""
    _, reads = _run_sched(list(range(30)))
    gaps = [round(b - a, 3) for a, b in zip(reads, reads[1:])]
    assert reads and all(read_sched.READ_EVERY <= g <= read_sched.READ_EVERY + 0.2 for g in gaps), reads


def test_still_screen_read_every_second():
    """가만히 있는 화면도 1초마다 다시 읽는다 (작은 글이 바뀐 것은 화면 비교로 못 잡을 수 있음)."""
    _, reads = _run_sched([0] * 26)
    assert [round(b - a, 1) for a, b in zip(reads, reads[1:])] == [1.0] * 5, reads


def _run_clicks(clicks, moving=True, dirty=True, n=40, dt=0.1):
    """clicks: 클릭한 때(초). 캡처 n장 동안 읽은 (시각, 까닭). 0초에 이미 한 번 읽은 것으로 시작."""
    s, reads, clicks = read_sched.ReadScheduler(), [], list(clicks)
    assert s.decide(0.0, True, False) == "변화"
    for i in range(1, n):
        t = round(i * dt, 3)
        while clicks and clicks[0] <= t:
            s.on_click(clicks.pop(0))
        why = s.decide(t, dirty, moving)
        if why:
            reads.append((t, why))
    return reads


def test_click_reads_sooner_on_busy_screen():
    """쉬지 않고 바뀌는 화면에서 클릭하면 1초를 기다리지 않고 0.2초 안에 읽기 시작하고, 잠시 자주 읽다가 1초 간격으로 돌아간다."""
    reads = _run_clicks([1.45])
    after = [t for t, _ in reads if t > 1.45]
    assert 1.45 + read_sched.CLICK_FIRST <= after[0] <= 1.45 + 0.2, reads
    assert 4 <= len([t for t in after if t <= 1.45 + read_sched.CLICK_WINDOW]) <= 6, reads
    late = [t for t in after if t > 1.45 + read_sched.CLICK_WINDOW]
    assert late and all(b - a >= read_sched.READ_EVERY - 0.01 for a, b in zip(late, late[1:])), reads


def test_fast_clicking_does_not_starve_reads():
    """대사를 넘기듯 0.2초마다 계속 클릭해도 1초 안에는 읽는다 (클릭이 읽기를 끝없이 미루지 않게)."""
    for every in (0.05, 0.2):  # 0.05초마다 = CLICK_FIRST가 지나기 전에 또 클릭
        reads = [0.0] + [t for t, _ in _run_clicks([every * k for k in range(1, 80)])]
        assert len(reads) >= 3 and max(b - a for a, b in zip(reads, reads[1:])) <= read_sched.READ_EVERY + 0.2, reads


def test_rereads_once_after_mid_change_read():
    """바뀌는 중에 읽은 뒤 아주 조금만 더 바뀌고 멈추면 (글 끝 한 글자) 한 번 더 읽고, 그 뒤로는 강제 간격까지 쉰다."""
    s = read_sched.ReadScheduler()
    assert s.decide(0.0, True, False) == "변화"
    assert s.decide(0.2, True, True) is None and s.decide(1.2, True, True) == "안 멈춤"
    assert s.decide(1.4, False, True) is None
    assert s.decide(1.6, False, False) == "변화"
    assert s.decide(1.8, False, False) is None and s.decide(2.0, False, False) is None


def test_click_rereads_still_screen_once():
    """화면 비교로는 안 바뀐 것 같아도 클릭하면 한 번은 다시 읽는다 (한 번뿐)."""
    reads = _run_clicks([0.5], moving=False, dirty=False, n=14)
    assert [w for _, w in reads] == ["클릭"] and reads[0][0] <= 0.9, reads


def test_click_wakes_worker():
    """클릭하면 다음 캡처까지 쉬던 일꾼이 바로 깨고, 잠시 더 자주 찍는다."""
    w = make_worker()
    w.interval, w.wake = 0.2, __import__("threading").Event()
    assert w._rest() == 0.2
    w.on_click()
    assert w.wake.is_set() and w._rest() == read_sched.CLICK_POLL
    w.sched.click_at -= read_sched.CLICK_WINDOW + 0.1
    assert w._rest() == 0.2


def test_click_watch():
    """게임 위에서 왼쪽 버튼을 뗀 순간만 클릭으로 센다."""
    seq, on = [], [True]
    c = ov.ClickWatch(state=lambda vk: seq.pop(0))
    seq[:] = [0x8001, 0x8000, 0, 0]
    assert [c.poll(lambda: on[0]) for _ in range(4)] == [False, False, True, False]
    seq[:] = [1, 0]          # 두 번 보는 사이 짧게 눌렀다 뗌
    assert [c.poll(lambda: on[0]) for _ in range(2)] == [True, False]
    on[0] = False            # 다른 창을 클릭
    seq[:] = [-32767, 0]
    assert [c.poll(lambda: on[0]) for _ in range(2)] == [False, False]


def test_battle_cards_not_read_as_letter():
    """전투 배치 카드의 메딕 아이콘·코스트를 '来信'(편지)으로 읽은 줄만 빼고, 다른 화면의 진짜 '来信'은 둔다."""
    from screens import drop_icon_misreads
    q = lambda y: [(0, y), (60, y), (60, y + 30), (0, y + 30)]
    cards = [(q(673), t, 0.9) for t in ("来信", "来信M信A信", "N信", "信", "来信入", "信来信", "来信-", "来信18")]
    rest = [(q(631), "剩余可放置角色：0", 0.9), (q(720), "接管作战", 0.9), (q(300), "来信", 0.9), (q(700), "信赖提升", 0.9)]
    assert drop_icon_misreads(cards + rest, 800) == rest
    story = [(q(673), "来信", 0.9), (q(100), "剧情回顾", 0.9)]
    assert drop_icon_misreads(story, 800) == story


def test_clear_stars_not_read_as_burning():
    """스테이지 정보의 클리어 별 셋을 '燃燃烧'으로 읽은 줄은 빼고 (번역 '연소'가 별을 덮었음), 진짜 '燃烧'은 둔다."""
    from screens import drop_icon_misreads
    q = [(1009, 81), (1191, 81), (1191, 155), (1009, 155)]
    stars = [(q, t, 0.9) for t in ("燃燃烧", "燃燃燃", "燃烦烦", "燃燃燃燃", "燃燃")]
    real = [(q, t, 0.9) for t in ("燃烧", "燃烧损伤", "注目礼")]
    assert drop_icon_misreads(stars + real, 800) == real


def _dim_button(dim):
    a = np.full((800, 1280, 3), (0, 150, 220), np.uint8)
    im = Image.fromarray(a)
    ImageDraw.Draw(im).text((600, 300), "开始行动", font=FONT, fill=(255, 255, 255))
    return (np.asarray(im).astype(np.float32) * dim).astype(np.uint8)


def _leftover(entry, f):
    """번역 상자의 원문 지운 조각에 남은 원문 글자 픽셀 비율 (f의 글자 = 흰색)."""
    patch, (ox, oy) = entry["item"]["patch"]
    p = np.asarray(patch)[:, :, :3].astype(int)
    return (p.min(axis=2) > 150).mean()


def test_memory_box_uses_colors_of_current_screen():
    """어둡게 깔린 화면에서 배운 글도 지금 화면의 색으로 원문을 지우고 글자색을 맞춘다 ('작전 개시' 버튼)."""
    bx = bbox(600, 300, "开始行动")
    dark, f = _dim_button(0.45), _dim_button(1.0)
    mem = {**item("开始行动", bx, "작전 개시"), "bg": (0, 67, 99), "fg": (114, 114, 114), "mem_crop": ov.crop_of(gray_of(dark), bx)}
    o = make_overlay()
    o.screen_event("fast", (GEOM, [mem], f, gray_of(f), time.time()))
    e = next(iter(o.shown_items.values()))
    assert e["item"]["bg"] == (0, 150, 220) and min(e["item"]["fg"]) > 230, (e["item"]["bg"], e["item"]["fg"])
    assert _leftover(e, f) < 0.01, _leftover(e, f)


def test_reread_fixes_colors_after_fade_in():
    """나타나는 중(어두울 때)에 띄운 상자는 밝아진 뒤 다시 읽을 때 원문 지운 조각과 글자색을 고친다. 색이 그대로면 손대지 않는다."""
    bx = bbox(600, 300, "开始行动")
    o = make_overlay()
    for k, dim in enumerate((0.45, 1.0, 1.0)):
        f = _dim_button(dim)
        it = ov.recolor(item("开始行动", bx, "작전 개시"), f)
        o.screen_event("result", (GEOM, [it], 1, f, None, time.time(), gray_of(f)))
        e = next(iter(o.shown_items.values()))
        if k == 1:
            fixed = e["item"]
            assert fixed["bg"] == (0, 150, 220) and _leftover(e, f) < 0.01, (fixed["bg"], _leftover(e, f))
    assert e["item"] is fixed and sum("색 고침" in x for x in o.trace_lines) == 1, o.trace_lines


def test_erasing_keeps_line_above():
    """원문을 지울 때 바로 윗줄 글자('OPERATION UR-5')의 아랫부분까지 지우지 않고, 원문은 모두 지운다."""
    import render
    img = Image.new("RGB", SIZE, (20, 24, 27))
    d = ImageDraw.Draw(img)
    d.text((600, 300), "注目礼", font=FONT, fill=(250, 250, 250))
    x0, y0, x1, y1 = bx = bbox(600, 300, "注目礼")
    top = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 18)
    b = top.getbbox("UR-5 1102")[3]
    d.text((600, y0 - 2 - b), "UR-5 1102", font=top, fill=(250, 250, 250))  # 아랫줄 상자 2px 위까지
    a = np.asarray(img)
    patch, (ox, oy) = render.make_patch(a, bx, (20, 24, 27), y1 - y0, (250, 250, 250))
    out = img.convert("RGBA")
    out.alpha_composite(patch, (x0 + ox, y0 + oy))
    out = np.asarray(out.convert("RGB")).astype(int)
    assert np.abs(out[:y0] - a[:y0].astype(int)).max() < 40, "윗줄이 지워짐"
    assert out[y0:y1, x0:x1].max() < 80, "원문이 남음"


def test_blinking_text_does_not_recolor_every_read():
    """깜빡이는 글('生产中')은 읽을 때마다 색이 달라도 번역을 매번 다시 칠하지 않는다. 바뀐 색이 이어지면 그때 맞춘다."""
    bx = bbox(600, 300, "开始行动")
    o = make_overlay()

    def read(dim):
        f = _dim_button(dim)
        o.screen_event("result", (GEOM, [ov.recolor(item("开始行动", bx, "작전 개시"), f)], 1, f, None, time.time(), gray_of(f)))
        return sum("색 고침" in x for x in o.trace_lines)
    for k in range(8):
        n = read((1.0, 0.6, 0.35)[k % 3])
    assert n == 1, o.trace_lines
    read(0.35)
    assert read(0.35) == 2, o.trace_lines


def test_worker_settles_typewriter_and_clears_once():
    """글자가 한 자씩 그려지는 동안(0.2초마다 한 자) OCR을 미루고 다 그려진 뒤 첫 캡처에서 한 번 읽는다.
    화면 전환은 처음 본 캡처에서 한 번만 알리고, 전환 효과가 이어지는 동안 다시 알리지 않는다."""
    w = make_worker()
    text = "所以趁早出发吧。趁变成无趣的大人前"
    base = frame(LABELS)
    t, reads = 0.0, []
    assert w._detect_change(thumb_of(base), t)[0] is not None  # 처음 화면
    w.out.queue.clear()
    for n in range(1, len(text) + 1):
        t += 0.2
        why, dirty = w._detect_change(thumb_of(frame(LABELS + [((100, 500), text[:n])])), t)
        if why:
            reads.append((round(t, 1), n))
    for _ in range(3):  # 다 그려진 뒤 그대로
        t += 0.2
        why, _ = w._detect_change(thumb_of(frame(LABELS + [((100, 500), text)])), t)
        if why:
            reads.append((round(t, 1), len(text)))
    # 그리는 동안은 1초가 지날 때마다만, 다 그려진 뒤에는 첫 캡처에서 온전한 글로 한 번
    partial = [r for r in reads if r[1] < len(text)]
    assert reads[-1][1] == len(text) and len([r for r in reads if r[1] == len(text)]) == 1, reads
    assert len(partial) <= 3, reads  # 예전에는 그려지는 캡처마다(17번) 읽음
    assert all(k != "clear" for k, _ in list(w.out.queue)), "글자가 그려지는 것은 화면 전환이 아님"

    # 화면 전환 효과(0.6초 동안 밝아짐): 알림은 처음 한 번, OCR은 멈춘 뒤 한 번
    w.out.queue.clear()
    nxt = frame([((300, 300), "开始行动")], bg=(160, 40, 40))
    whys = []
    for k, dim in enumerate((0.25, 0.5, 0.75, 1.0, 1.0)):
        t += 0.2
        whys.append(w._detect_change(thumb_of((nxt.astype(np.float32) * dim).astype(np.uint8)), t)[0])
    clears = [p for k, p in list(w.out.queue) if k == "clear"]
    assert len(clears) == 1 and clears[0][2] is None, clears
    assert whys == [None, None, None, None, "변화"], whys


def test_came_back_without_fade():
    """지운 뒤 COME_BACK초 안에 같은 글이 같은 자리로 돌아오면 born=0 (투명에서 다시 시작하지 않음)."""
    f = frame([((587, 140), "今日配给")])
    g = gray_of(f)
    bx = bbox(587, 140, "今日配给")
    o = make_overlay()
    o.shown_items[1] = entry(item("今日配给", bx, "오늘의 보급"), ov.crop_of(g, bx))
    o.next_id = 1
    t = time.time()
    o.screen_event("clear", (t, t - 0.6, None))
    mem = item("今日配给", (bx[0] + 4, bx[1], bx[2] + 4, bx[3]), "오늘의 보급")
    mem["mem_crop"] = ov.crop_of(g, bx)
    o.screen_event("fast", (GEOM, [mem], f, g, t + 0.2))
    assert next(iter(o.shown_items.values()))["born"] == 0.0
    for gone in ((time.time() - ov.COME_BACK - 0.5, bx), (time.time() - 0.3, (bx[0] + 80, bx[1], bx[2] + 80, bx[3]))):
        o = make_overlay()
        o.recent_gone = [(gone[0], "今日配给", gone[1])]
        o.screen_event("result", (GEOM, [item("今日配给", bx, "오늘의 보급")], 1, f, None, time.time(), g))
        assert next(iter(o.shown_items.values()))["born"] > 0  # 오래전이거나 다른 자리면 보통처럼 서서히


def test_fragment_grows_to_full_text():
    """조각('想夜')으로 먼저 띄운 상자는 온전한 글('惊奇幻想夜')을 한 번 읽자마자 넓은 상자로 바뀐다."""
    full = frame([((70, 655), "惊奇幻想夜")])
    g = gray_of(full)
    fb = bbox(70, 655, "惊奇幻想夜")
    frag_box = (int(fb[0] + (fb[2] - fb[0]) * 3 / 5), fb[1], fb[2], fb[3])
    for frag_ko in ("경이로운 환상의 밤", "환상의 밤"):  # 같은 번역 / 다른 번역(짧은 글 두 번 규칙)
        o = make_overlay()
        o.shown_items[1] = entry(item("想夜", frag_box, frag_ko, "screen"), ov.crop_of(g, frag_box), hits=1)
        o.next_id = 1
        o.screen_event("result", (GEOM, [item("惊奇幻想夜", fb, "경이로운 환상의 밤")], 1, full, None, time.time(), g))
        boxes = [(e["item"]["box"], e["born"]) for e in o.shown_items.values()]
        assert boxes == [(fb, 0.0)], (frag_ko, boxes, o.trace_lines)


def test_icon_toggle_keeps_wide_box():
    """OCR이 옆 아이콘을 넣었다 뺐다 하면('⏰5天' / '5天') 넓은 상자에서 흔들리지 않는다."""
    f = frame([((300, 300), "5天")])
    g = gray_of(f)
    small = bbox(300, 300, "5天")
    big = (small[0] - 24, small[1], small[2], small[3])
    o = make_overlay()
    o.shown_items[1] = entry(item("⏰5天", big, "5일"), ov.crop_of(g, big), hits=2)
    o.next_id = 1
    for zh, b in (("5天", small), ("⏰5天", big), ("5天", small)):
        o.screen_event("result", (GEOM, [item(zh, b, "5일")], 1, f, None, time.time(), g))
        assert len(o.shown_items) == 1 and o.shown_items[1]["item"]["box"] == big


def test_memory_contrast_and_nickname():
    """팝업 뒤로 어두워진 글은 기억으로 띄우지 않고, 박사 이름이 든 글은 배우지 않으며 불러올 때 버린다."""
    with tempfile.TemporaryDirectory() as d:
        folder, M.FOLDER = M.FOLDER, Path(d)
        try:
            m = M.ScreenMemory("TestDoctor")
            m.use_size(SIZE)
            f = frame([((587, 140), "今日配给")])
            g = gray_of(f)
            bx = bbox(587, 140, "今日配给")
            assert m.learn(item("今日配给", bx, "오늘의 보급"), M.crop_of(g, bx), M.fingerprint(g)) is not None
            assert len(m.lookup(g)) == 1
            assert len(m.lookup(gray_of(frame([((587, 140), "今日配给")], dim=0.85)))) == 1
            assert not m.lookup(gray_of(frame([((587, 140), "今日配给")], dim=0.6)))
            named = item("TestDoctor博士", bbox(100, 500, "TestDoctor博士"), "TestDoctor 박사")
            assert m.learn(named, M.crop_of(g, bx), M.fingerprint(g)) is None
            # 예전 기억 파일에 이름이 든 글이 있었다면: 이름을 아는 상태로 불러오면 버려진다
            m.nick = ""
            assert m.learn(named, M.crop_of(g, bx), M.fingerprint(g)) is not None
            m.save()
            m2 = M.ScreenMemory("TestDoctor")
            m2.use_size(SIZE)
            assert len(m2.entries) == 1 and not any(M.has_name(e["item"], m2.nick) for e in m2.entries)
            assert m2.by_key and len(m2.lookup(g)) == 1
        finally:
            M.FOLDER = folder


def test_story_button_rule():
    """스토리 단추는 오른쪽 위의 10자 이하 단추 모양 글만. '自动'이 든 안내문은 아님."""
    W, H = SIZE

    def line(t, x0, y0, x1, y1):
        return {"text": t, "x0": x0, "y0": y0, "x1": x1, "y1": y1}
    assert not ov.story_ui([line("14:08后同盟将自动销毁", 900, 20, 1250, 60)], W, H)
    assert not ov.story_ui([line("自动回复", 1000, 20, 1100, 50)], W, H)
    assert not ov.story_ui([line("跳过", 300, 20, 360, 50)], W, H)
    assert ov.story_ui([line("自动 OFF", 1000, 20, 1100, 50), line("跳过", 1150, 20, 1230, 50)], W, H)
    assert ov.story_ui([line("自动>>跳过", 1000, 20, 1230, 50)], W, H)


def big_memory(folder, entries=4400, scenes=1500):
    """실제 기억 파일 크기쯤 되는 가짜 기억 (글 4,400개, 장면 1,500개)."""
    rng = np.random.default_rng(0)
    m = M.ScreenMemory()
    m.size = SIZE
    m.scenes = [{"fp": rng.random((27, 48), dtype=np.float32) * 255, "ids": set(), "used": 0.0} for _ in range(scenes)]
    crop = (rng.random((30, 70)) * 255).astype(np.uint8)
    for i in range(entries):
        it = item(f"假{i}", (i % 1000, i % 700, i % 1000 + 70, i % 700 + 30), f"가짜{i}")
        m.entries.append({"item": it, "crop": crop, "scene": i % scenes, "seen": 0.0})
        m.scenes[i % scenes]["ids"].add(i)
    m._reindex()
    return m


def test_learn_and_save_cost(report=None):
    """다시 읽힌 상자 20개를 기억을 켠 채 합쳐도 30ms 안, maybe_save는 20ms 안에 돌아온다 (예전 160~250ms, 0.5초)."""
    with tempfile.TemporaryDirectory() as d:
        folder, M.FOLDER = M.FOLDER, Path(d)
        try:
            m = big_memory(d)
            o = make_overlay(m)
            g = (np.random.default_rng(1).random((SIZE[1], SIZE[0])) * 255).astype(np.uint8)
            img = np.stack([g] * 3, -1)
            its = [item(f"测试{chr(0x4e00 + k)}", (40 + k % 4 * 300, 40 + k // 4 * 140, 160 + k % 4 * 300, 70 + k // 4 * 140),
                        f"시험{k}") for k in range(20)]
            o.update_items(GEOM, [dict(x) for x in its], 0, img, None, time.time())
            times = []
            for _ in range(3):
                t = time.perf_counter()
                o.update_items(GEOM, [dict(x) for x in its], 0, img, None, time.time())
                times.append((time.perf_counter() - t) * 1000)
            m.dirty, m.saved_at = True, 0.0
            t = time.perf_counter()
            m.maybe_save()
            save_ms = (time.perf_counter() - t) * 1000
            m.saving.join()
            if report:
                report(f"update_items 20개 (처음 배움 {times[0]:.1f}ms, 그 뒤 {times[1]:.1f}ms), maybe_save {save_ms:.1f}ms")
            assert max(times) <= 30 and save_ms <= 20, (times, save_ms)
            assert (Path(d) / "1280x800.pkl.gz").exists()
        finally:
            M.FOLDER = folder


def test_hotkeys_only_when_game_in_front():
    """F9·F10은 게임이 맨 앞일 때 누른 순간만 (0.2: 다른 프로그램에서 F10을 눌러도 앱이 꺼졌음)."""
    seq = []  # 매 poll에서 F10 키 상태 (0x8000 = 눌려 있음, 1 = 앞서 본 뒤 눌렸음)
    hk = ov.HotKeys((ov.VK_F10,), state=lambda vk: seq.pop(0))
    seq[:] = [0x8001]
    assert hk.poll(False) == set()           # 브라우저에서 누름: 무시
    seq[:] = [0x8000]
    assert hk.poll(True) == set()            # 누른 채로 게임으로 돌아옴: 새로 누른 게 아님
    seq[:] = [0]
    assert hk.poll(True) == set()            # 뗌
    seq[:] = [0x8001]
    assert hk.poll(True) == {ov.VK_F10}      # 게임에서 누름
    seq[:] = [0x8000]
    assert hk.poll(True) == set()            # 누르고 있는 동안 한 번만
    seq[:] = [0]
    hk.poll(True)
    seq[:] = [1]
    assert hk.poll(True) == {ov.VK_F10}      # 두 번 보는 사이 짧게 눌렀다 뗌
    seq[:] = [-32767]                        # GetAsyncKeyState는 부호 있는 short (0x8001)
    hk.down[ov.VK_F10] = False
    assert hk.poll(True) == {ov.VK_F10}


def test_cover_ratio_counts_overlap_once():
    """게임을 덮은 창이 여럿이면 겹친 부분은 한 번만 센다 (최대화한 창 두 개가 덮어도 1)."""
    assert ov.cover_of([], 1280, 800) is None
    full = (0, 0, 1280, 800)
    assert ov.cover_of([full, full], 1280, 800) == ((full, full), 1.0)
    assert abs(ov.cover_of([(0, 0, 640, 800), (320, 0, 640, 800)], 1280, 800)[1] - 0.5) < 0.02


def test_window_above_game_is_seen_when_not_foreground():
    """맨 앞 창이 아니어도 게임보다 위에 쌓여 덮은 창을 찾고, 클릭이 지나가는 창(오버레이)은 세지 않는다."""
    import tkinter as tk
    import win32con
    import win32gui
    roots = []

    def window(geom):
        r = tk.Tk()
        r.overrideredirect(True)
        r.geometry(geom)
        r.update()
        roots.append(r)
        return int(r.wm_frame(), 16) or r.winfo_id()
    try:
        game, over = window("400x300+60+60"), window("400x400+260+40")
        flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE
        win32gui.SetWindowPos(game, win32con.HWND_TOPMOST, 0, 0, 0, 0, flags)
        win32gui.SetWindowPos(over, win32con.HWND_TOPMOST, 0, 0, 0, 0, flags)
        real, ov.user32 = ov.user32, types.SimpleNamespace(GetForegroundWindow=lambda: 0, GetWindow=ov.user32.GetWindow,
                                                              GetClientRect=ov.user32.GetClientRect,
                                                              ClientToScreen=ov.user32.ClientToScreen)
        try:
            ov._cover_cache = (None, 0.0, None)
            rects, ratio = ov.window_cover(game)
            assert any(abs(r[0] - 200) <= 2 and r[2] == 400 for r in rects) and ratio >= 0.45, (rects, ratio)
            ex = win32gui.GetWindowLong(over, win32con.GWL_EXSTYLE)
            win32gui.SetWindowLong(over, win32con.GWL_EXSTYLE, ex | win32con.WS_EX_LAYERED | win32con.WS_EX_TRANSPARENT)
            ov._cover_cache = (None, 0.0, None)
            found = ov.window_cover(game)
            assert not found or not any(abs(r[0] - 200) <= 2 and r[2] == 400 for r in found[0]), found
        finally:
            ov.user32 = real
    finally:
        for r in roots:
            r.destroy()


def test_tick_survives_error_then_quits():
    """화면 반영 중 예외가 나도 tick은 계속 돌아 트레이 종료·F10이 듣는다 (0.2: 예외 하나로 끌 수도 없게 멈춤)."""
    import win32gui
    o = make_overlay()
    after, destroyed, saved = [], [], []
    o.root = types.SimpleNamespace(after=lambda ms, fn: after.append(ms), destroy=lambda: destroyed.append(1))
    o.game = win32gui.GetDesktopWindow()  # 있는 창 (게임 종료로 보지 않게)
    o.stop, o.exit_reason, o.tick_errors = __import__("threading").Event(), None, 0
    o.always, o.push_broken, o.shown, o.cover = False, False, True, None
    o.settings_checked = time.time() + 1e9
    o.events = queue.Queue()
    o.worker = types.SimpleNamespace(running=True, vocab=types.SimpleNamespace(save=lambda: saved.append("vocab")))
    o.log, o.trace_log = io.StringIO(), io.StringIO()
    keys = [0]
    o.hotkeys = ov.HotKeys((ov.VK_F9, ov.VK_F10), state=lambda vk: keys[0] if vk == ov.VK_F10 else 0)
    o.clicks = ov.ClickWatch(state=lambda vk: 0)

    def boom(kind, payload):
        raise RuntimeError("시험용 예외")
    o.screen_event = boom
    real = ov.is_game_foreground, ov.game_active
    ov.is_game_foreground = ov.game_active = lambda *a: True
    try:
        o.events.put(("result", None))
        err = io.StringIO()
        old, sys.stderr = sys.stderr, err
        try:
            o.tick()
        finally:
            sys.stderr = old
        assert o.tick_errors == 1 and after == [30] and not destroyed, (o.tick_errors, after)
        keys[0] = 0x8001  # 다음 tick에 F10
        o.tick()
        assert o.exit_reason == "F10" and destroyed == [1] and after == [30] and saved == ["vocab"]
        assert o.worker.running is False
    finally:
        ov.is_game_foreground, ov.game_active = real


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn(print) if name == "test_learn_and_save_cost" else fn()
                print(f"통과 {name}")
            except AssertionError as e:
                failed += 1
                print(f"실패 {name}: {e}")
    sys.exit(1 if failed else 0)
