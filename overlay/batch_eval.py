"""녹화한 화면들을 오버레이와 같은 순서(Worker.analyze → render.fit_item·item_layers)로 돌려 글자 크기·배치 통계를 낸다.

예전에는 따로 흉내 낸 공식(OCR 줄 높이 0.72배, PilFont)으로 재서 실제 오버레이가 그리는 크기와 달랐다.
이제 Worker(offline=True).analyze에 캐시한 OCR 결과를 끼우고, 그 항목을 render가 실제로 그리는 글꼴로 잰다.
그래서 fit.py·render.py를 고치기 전 사본(--code)과 고친 뒤 코드를 같은 잣대로 견줄 수 있다 (게임 없이).

OCR 결과는 frame_XXXX.ocr.json(녹화 폴더 안, 없으면 --ocr-cache 폴더)에 캐시한다. --cached-only면 캐시가 있는 화면만.
번역 못 한 글은 overlay_missing.tsv에 적지 않고 보고서에만 모은다 (Worker.note_missing을 바꿔 끼움).
박사 이름(settings.json nickname)은 보고서·출력에서 <박사>로 가린다.

출력 (--out, 기본 <첫 기록 폴더>_eval/):
  report.md     맨 위에 크기·배치 지표, 그 아래 살펴볼 글, 방식별 개수, 번역 못 한 글, 말줄임·작은 글씨 목록
  metrics.json  지표 숫자 (--compare로 다른 실행과 견줄 때 씀)
  rows.json     항목별 기록 (박사 이름 가림)
  render/*.png  --render N이면 N장마다 1장, 번역을 덮어 그린 화면 (빨간 테두리 = 번역 못 함). 밖으로 보내지 않는다

사용법: python batch_eval.py <사전 json> <기록 폴더>... [--step N] [--cached-only] [--ocr-cache DIR] [--out DIR]
                             [--render N] [--code DIR] [--compare metrics.json] [--watch 角色管理,陨星]
"""

import argparse
import json
import queue
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

WATCH = "角色管理,陨星,酒神,霜叶,规程等级,博物馆"
SMALL_PX = 14      # 이보다 작은 글꼴은 읽기 힘듦 (지표: 14px 미만 비율)
ROW_SPREAD = 1.2   # 같은 줄·같은 원문 높이 라벨끼리 글꼴 크기 최대/최소가 이 배를 넘으면 들쭉날쭉
INK_VALID = 1.05   # 잰 원문 높이가 줄 높이의 이 배를 넘으면 여러 줄을 통째로 잰 것: 높이 비교에서 뺌


def pct(v, p):
    return float(np.percentile(v, p)) if len(v) else float("nan")


def ocr_result(engine, frame, cache_dir, cached_only):
    """그 화면의 RapidOCR 결과 [[상자, 글, 점수]]. 캐시가 없으면 읽어서 캐시에 적는다 (cached_only면 None)."""
    caches = [frame.with_suffix(".ocr.json")]
    if cache_dir:
        caches.append(cache_dir / frame.parent.name / (frame.stem + ".ocr.json"))
    for c in caches:
        if c.exists():
            return json.loads(c.read_text(encoding="utf-8"))
    if cached_only:
        return None
    result = engine(np.asarray(Image.open(frame).convert("RGB")))[0] or []
    data = [[[[float(v) for v in p] for p in box], text, float(score)] for box, text, score in result]
    out = caches[-1]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def text_rect(layers):
    """번역 글자 층(1)의 실제 잉크 범위 (오버레이 창 좌표). 글자가 없으면 None."""
    rect = None
    for img, pos, z in layers:
        if z != 1:
            continue
        bb = img.getchannel("A").getbbox()
        if not bb:
            continue
        r = (pos[0] + bb[0], pos[1] + bb[1], pos[0] + bb[2], pos[1] + bb[3])
        rect = r if rect is None else (min(rect[0], r[0]), min(rect[1], r[1]), max(rect[2], r[2]), max(rect[3], r[3]))
    return rect


def area(b):
    return max(0, b[2] - b[0]) * max(0, b[3] - b[1])


def overlap(a, b):
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def row_spreads(rows, per_ink=False, tol=0.2):
    """같은 화면, 같은 줄(가운데 높이 차 < 줄 높이 0.25), 원문 높이가 tol 안인 한 줄 라벨 3개 이상 묶음의 글꼴 최대/최소.

    그리기 점검(q2)과 같은 묶음 규칙(tol 0.2): 같은 크기 원문끼리 한국어 크기가 얼마나 들쭉날쭉한지 본다.
    다만 원문 높이 20% 차이까지 한 묶음이라 원문을 그대로 따라도 1.2를 넘을 수 있다 (작전 화면의 '输出'과 '召唤物'은
    실제로 글꼴이 다름). 그래서 tol 0.1(정말 같은 크기 원문)과, per_ink(글꼴 대신 '글꼴/원문 높이'의 최대/최소)도 함께 본다.
    """
    by = defaultdict(list)
    for r in rows:
        if r["n_lines"] == 1 and r["ink"]:
            by[r["frame"]].append(r)
    spreads = []
    for f, rs in by.items():
        rs.sort(key=lambda r: (r["box"][1] + r["box"][3]) / 2)
        used = set()
        for i, a in enumerate(rs):
            if i in used:
                continue
            ca = (a["box"][1] + a["box"][3]) / 2
            grp = [j for j, b in enumerate(rs) if abs((b["box"][1] + b["box"][3]) / 2 - ca) < 0.25 * a["line_h"]
                   and abs(b["ink"] - a["ink"]) <= tol * a["ink"] and abs(b["line_h"] - a["line_h"]) <= 0.5 * a["line_h"]]
            if len(grp) >= 3:
                used |= set(grp)
                sizes = [rs[j]["size"] / (rs[j]["ink"] if per_ink else 1) for j in grp]
                spreads.append((max(sizes) / min(sizes), f, [(rs[j]["zh"][:8], rs[j]["size"]) for j in grp]))
    return sorted(spreads, key=lambda s: -s[0])


def text_clashes(rows, grow=0):
    """같은 화면에서 번역 글끼리 겹치는 쌍 수 (글 잉크 범위를 grow px 넓혀 작은 쪽 넓이의 10% 넘게 겹치면).

    grow=3이면 3px 안으로 붙은 것까지 ('콘트레일' 끝과 왼쪽으로 비켜선 '그레이 더 라이트닝베어러'가 맞붙음).
    """
    by = defaultdict(list)
    for r in rows:
        if r["rect"]:
            x0, y0, x1, y1 = r["rect"]
            by[r["frame"]].append((x0 - grow, y0, x1 + grow, y1))
    n = 0
    for rects in by.values():
        for i, a in enumerate(rects):
            for b in rects[i + 1:]:
                if overlap(a, b) > 0.1 * min(area(a), area(b)):
                    n += 1
    return n


def summarize(rows):
    """보고서 맨 위 지표 {이름: 값}. 가로 글(세로쓰기 홈 메뉴 제외), 번역이 있는 항목만."""
    hor = [r for r in rows if not r["vertical"]]
    ratio = [r["ko_h"] / r["zh_h"] for r in hor if r["zh_h"]]
    sizes = [r["size"] for r in hor]
    multi = [r["size"] / r["line_h"] for r in hor if r["n_lines"] > 1]
    spreads = row_spreads(hor)
    labels = [r for r in hor if r["label"]]
    return {
        "항목 수 (가로)": len(hor),
        "한글/원문 높이 중앙값": pct(ratio, 50),
        "한글/원문 높이 10분위": pct(ratio, 10),
        "한글/원문 높이 90분위": pct(ratio, 90),
        "한글/원문 높이 평균": float(np.mean(ratio)) if ratio else float("nan"),
        "높이 비교한 항목 수 (원문 높이 잰 것)": len(ratio),
        "글꼴 평균 px": float(np.mean(sizes)) if sizes else float("nan"),
        "원래 크기(base) 대비 중앙값": pct([r["size"] / r["base"] for r in hor], 50),
        "base의 0.85배 미만으로 줄어든 항목": sum(r["size"] < r["base"] * 0.85 for r in hor),
        "같은 줄 라벨 묶음 수": len(spreads),
        f"같은 줄 라벨 최대/최소 > {ROW_SPREAD}": sum(s[0] > ROW_SPREAD for s in spreads),
        "같은 줄 라벨 묶음 수 (원문 높이 10% 안)": len(row_spreads(hor, tol=0.1)),
        f"같은 줄 라벨 최대/최소 > {ROW_SPREAD} (원문 높이 10% 안)": sum(s[0] > ROW_SPREAD for s in row_spreads(hor, tol=0.1)),
        f"같은 줄 라벨 (글꼴/원문 높이) 최대/최소 > {ROW_SPREAD}": sum(s[0] > ROW_SPREAD for s in row_spreads(hor, True)),
        f"글꼴 {SMALL_PX}px 미만 비율": sum(s < SMALL_PX for s in sizes) / max(1, len(sizes)),
        "말줄임 수": sum(r["ellipsis"] for r in hor),
        "라벨 낱말 중간 줄바꿈 수": sum(r["word_split"] for r in labels),
        "여러 줄 항목 수": len(multi),
        "여러 줄 항목 글꼴/줄높이 중앙값": pct(multi, 50),
        "화면 밖으로 나간 글": sum(r["off"] for r in rows),
        "다른 OCR 줄을 20% 넘게 덮은 글": sum(r["cover"] > 0.2 for r in rows),
        "번역 글끼리 겹친 쌍": text_clashes(rows),
        "번역 글끼리 3px 안으로 붙은 쌍": text_clashes(rows, 3),
        "테두리 붙은 항목": sum(bool(r["outline"]) for r in rows),
    }


def fmt(v):
    return f"{v:.3f}" if isinstance(v, float) else str(v)


def compare_table(before, after, names=("전", "후")):
    lines = [f"| 지표 | {names[0]} | {names[1]} |", "|---|---:|---:|"]
    for k in after:
        lines.append(f"| {k} | {fmt(before.get(k, ''))} | {fmt(after[k])} |")
    return lines


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("dict_path")
    ap.add_argument("folders", nargs="+", help="기록 폴더. '폴더@N'이면 그 폴더만 N장마다 1장")
    ap.add_argument("--step", type=int, default=1, help="N장마다 1장만 (녹화가 길 때)")
    ap.add_argument("--cached-only", action="store_true", help="OCR 캐시(.ocr.json)가 있는 화면만")
    ap.add_argument("--ocr-cache", type=Path, help="녹화 폴더 밖에 OCR 캐시를 둘 곳 (녹화 폴더를 건드리지 않게)")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--render", type=int, default=0, help="점검용 그림을 N장마다 1장 그림 (0=안 그림)")
    ap.add_argument("--style", choices=("natural", "box"), default="natural", help="그리는 방식 (render.STYLE)")
    ap.add_argument("--code", type=Path, help="fit.py·render.py를 이 폴더 것으로 바꿔 돌림 (고치기 전 사본과 비교)")
    ap.add_argument("--compare", type=Path, help="다른 실행의 metrics.json: 전/후 표를 함께 냄")
    ap.add_argument("--watch", default=WATCH, help="보고서에 따로 보일 원문 (쉼표로)")
    args = ap.parse_args()

    if args.code:  # 고치기 전 사본이 먼저 잡히게 (overlay.py가 import하는 fit도 같은 것)
        sys.path.insert(0, str(args.code.resolve()))
    import fit
    import render
    from matcher import HAN
    from matcher import Matcher
    from overlay import Worker

    render.STYLE = args.style
    matcher = Matcher(args.dict_path)
    nick = matcher.nickname

    def mask(s):
        s = str(s)
        return s.replace(nick, "<박사>") if nick else s

    worker = Worker(None, matcher, queue.Queue(), offline=True)
    engine = worker.ocr
    missing, missing_where = Counter(), {}

    def note_missing(text, screen):  # overlay_missing.tsv를 건드리지 않음
        if len(HAN.findall(text)) >= 2:
            missing[mask(text)] += 1
            missing_where.setdefault(mask(text), cur["frame"])

    worker.note_missing = note_missing
    cur = {"frame": ""}
    specs = [(Path(f.rsplit("@", 1)[0]), int(f.rsplit("@", 1)[1])) if "@" in f else (Path(f), args.step) for f in args.folders]
    out = args.out or specs[0][0].with_name(specs[0][0].name + "_eval")
    out.mkdir(parents=True, exist_ok=True)
    if args.render:
        (out / "render").mkdir(exist_ok=True)

    def outline(fg, bg, size):
        if hasattr(render, "outline_for"):
            return render.outline_for(fg, bg, size)
        return 2 if abs(render.lum(fg) - render.lum(bg)) < 45 else 0  # 고치기 전 규칙

    rows, how_count, n_frames = [], Counter(), 0
    for folder, step in specs:
        frames = sorted(folder.glob("frame_*.png"))[::max(1, step)]
        for idx, frame in enumerate(frames):
            data = ocr_result(engine, frame, args.ocr_cache, args.cached_only)
            if data is None:
                continue
            n_frames += 1
            cur["frame"] = f"{folder.name}/{frame.stem}"
            img = Image.open(frame).convert("RGB")
            arr = np.asarray(img)
            W, H = img.size
            worker.ocr = lambda _arr, d=data: (d or None, None)
            items, lines = worker.analyze(arr, W, H)
            line_boxes = [tuple(int(v) for v in (m["x0"], m["y0"], m["x1"], m["y1"])) for m in lines]
            for i, it in enumerate(items):
                how_count[it["how"]] += 1
                if it["how"] in render.PANELS or not it["ko"]:
                    continue
                render.attach_patch(it, arr)
                natural = render.STYLE == "natural" and it.get("patch") is not None
                font_for = render.natural_font if natural else render.font
                size, ko_lines = render.fit_item(it, font_for)
                base = fit.base_size(it["line_h"], font_for, it.get("ink"))
                rect = text_rect(render.item_layers(it))
                x0, y0, x1, y1 = it["box"]
                n_lines = max(1, round((y1 - y0) / max(it["line_h"], 1)))
                ink = it.get("ink")
                ko = it["ko"]
                ell = any(line.endswith("…") for line in ko_lines) and not ko.endswith("…")
                fg = render.text_color(tuple(it["bg"]), it.get("fg"))
                # 번역 글이 다른 OCR 줄(자기 줄·자기 꼬리 줄 말고)을 20% 넘게 덮음: 옆 글·아이콘 위로 넘친 것
                own = [it["box"]] + [t["box"] for t in items if t.get("root_i") == i]
                cover = max((overlap(rect, b) / max(1, area(b)) for b in line_boxes
                             if rect and not any(overlap(b, o) > 0.5 * area(b) for o in own)), default=0.0)
                rows.append({
                    "frame": cur["frame"], "how": it["how"], "zh": mask(it["zh"]), "ko": mask(ko), "box": list(it["box"]),
                    "line_h": it["line_h"], "ink": ink, "avail": list(it["avail"]), "room_l": it.get("room_l"),
                    "vertical": bool(it.get("vertical")), "n_lines": n_lines, "label": n_lines == 1 and x1 - x0 < 400,
                    "base": base, "size": size, "lines": [mask(t) for t in ko_lines],
                    "ko_h": font_for(size).ink_ratio * size,
                    "zh_h": ink if ink and ink <= it["line_h"] * INK_VALID else None,
                    "ellipsis": ell,
                    # 낱말 중간에서 줄이 바뀜 ('메테오라/이트'): 줄을 띄어쓰기로 이은 낱말이 원래 낱말과 다르면
                    "word_split": not ell and " ".join(ko_lines).split() != ko.split(),
                    "rect": list(rect) if rect else None,
                    "cover": cover,
                    "off": bool(rect) and (rect[0] < 0 or rect[1] < 0 or rect[2] > W or rect[3] > H),
                    "bg": list(it["bg"]), "fg": list(fg), "outline": outline(fg, tuple(it["bg"]), size),
                })
            if args.render and idx % args.render == 0:
                from replay import draw
                shot = draw(img, items)
                d = ImageDraw.Draw(shot)
                drawn = {tuple(it["box"]) for it in items}
                for m in lines:
                    box = tuple(int(v) for v in (m["x0"], m["y0"], m["x1"], m["y1"]))
                    if box not in drawn and HAN.search(m["text"]) and not matcher.is_noise(m["text"]):
                        d.rectangle(box, outline=(255, 40, 40), width=2)
                shot.save(out / "render" / f"{folder.name}_{frame.name}")
            print(f"\r{folder.name} {idx + 1}/{len(frames)}", end="", flush=True)
        print()

    metrics = summarize(rows)
    (out / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "rows.json").write_text(json.dumps(rows, ensure_ascii=False, indent=0, default=float), encoding="utf-8")
    code = str(args.code) if args.code else "현재 코드"
    rep = [f"# 기록 점검: {', '.join(args.folders)} ({n_frames}장, {code}, {args.style})", "",
           "## 크기·배치 지표", ""]
    if args.compare and args.compare.exists():
        rep += compare_table(json.loads(args.compare.read_text(encoding="utf-8")), metrics, ("비교", "이번"))
    else:
        rep += ["| 지표 | 값 |", "|---|---:|"] + [f"| {k} | {fmt(v)} |" for k, v in metrics.items()]
    hor = [r for r in rows if not r["vertical"]]
    watch = [w for w in args.watch.split(",") if w]
    rep += ["", "## 살펴볼 글 (base = 원문 높이에 맞춘 크기)", "", "| 화면 | 원문 | 줄 | 크기/base | 줄 높이·원문 높이 |", "|---|---|---|---:|---:|"]
    seen = set()
    for r in hor:
        if any(w in r["zh"] for w in watch) and (r["zh"], tuple(r["lines"]), r["size"]) not in seen:
            seen.add((r["zh"], tuple(r["lines"]), r["size"]))
            rep.append(f"| {r['frame']} | {r['zh'][:16]} | {' / '.join(r['lines'])} | {r['size']}/{r['base']} "
                       f"({r['size'] / r['base']:.2f}) | {r['line_h']}·{r['ink']} |")
    rep += ["", f"## 같은 줄 라벨 크기가 가장 들쭉날쭉한 곳 (최대/최소 > {ROW_SPREAD})", ""]
    rep += [f"- {s:.2f} {f}: " + ", ".join(f"{z} {px}px" for z, px in g) for s, f, g in row_spreads(hor)[:15] if s > ROW_SPREAD]
    rep += ["", "## 방식별 항목 수", "", "| 방식 | 개수 |", "|---|---:|"] + [f"| {k} | {v:,} |" for k, v in how_count.most_common()]
    rep += ["", f"## 번역 못 한 글 (고유 {len(missing):,}개, 많이 나온 순)", "", "| 횟수 | 글 | 처음 나온 화면 |", "|---:|---|---|"]
    rep += [f"| {n} | {t} | {missing_where[t]} |" for t, n in missing.most_common(150)]
    ell = Counter((r["zh"], r["ko"]) for r in hor if r["ellipsis"])
    rep += ["", f"## 말줄임된 번역 (고유 {len(ell):,}개)", "", "| 원문 | 전체 번역 |", "|---|---|"]
    rep += [f"| {z} | {k} |" for (z, k), _ in ell.most_common(60)]
    small = Counter((r["zh"], " / ".join(r["lines"]), r["size"], r["base"]) for r in hor if r["size"] < SMALL_PX)
    rep += ["", f"## {SMALL_PX}px 미만 글 (고유 {len(small):,}개)", "", "| 원문 | 그린 줄 | 크기/base |", "|---|---|---:|"]
    rep += [f"| {z} | {t} | {s}/{b} |" for (z, t, s, b), _ in small.most_common(60)]
    split = Counter((r["zh"], " / ".join(r["lines"])) for r in hor if r["label"] and r["word_split"])
    rep += ["", f"## 낱말 중간에서 줄이 바뀐 라벨 (고유 {len(split):,}개)", "", "| 원문 | 그린 줄 |", "|---|---|"]
    rep += [f"| {z} | {t} |" for (z, t), _ in split.most_common(40)]
    (out / "report.md").write_text("\n".join(rep) + "\n", encoding="utf-8")
    print("\n".join(rep[:rep.index("## 방식별 항목 수")]))
    print(f"→ {out / 'report.md'}")


if __name__ == "__main__":
    main()
