"""OCR 결과(줄 단위)를 화면에 표시할 단위로 정리한다."""

import re

HAN = re.compile(r"[一-鿿]")

# 이 폭 이상인 줄 바로 아래 줄은 자동 줄바꿈된 같은 문장으로 본다 (대사창처럼 넓은 영역)
WRAP_MIN_RATIO = 0.3


def to_box(item):
    """OCR 사각형 → 감싸는 상자 + 글줄 높이(lh).

    긴 줄은 OCR 사각형이 살짝 기울어 잡혀 감싸는 상자가 실제 글자보다 훨씬 높아지므로,
    글자 크기를 정할 높이는 사각형 왼쪽·오른쪽 변 길이의 평균으로 잰다.
    세로로 쓴 짧은 글자(홈의 '干/员')는 상자 하나에 글자가 위아래로 놓이므로 높이를 글자 수로 나눈다.
    """
    box, text, score = item
    xs, ys = [p[0] for p in box], [p[1] for p in box]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    lh = (abs(box[3][1] - box[0][1]) + abs(box[2][1] - box[1][1])) / 2 if len(box) == 4 else y1 - y0
    n = len(text.strip())
    # 가로 두 글자는 높이가 폭의 절반쯤, 세로 두 글자는 두 배쯤이므로 1.3배로 가른다
    vertical = 2 <= n <= 6 and (y1 - y0) > 1.3 * (x1 - x0) and (y1 - y0) / n < (x1 - x0) * 1.5
    if vertical:
        lh = (y1 - y0) / n
    return {"x0": x0, "y0": y0, "x1": x1, "y1": y1, "text": text, "score": score,
            "lh": max(1.0, min(lh, y1 - y0)), "vertical": vertical}


def digits_touch(a, b):
    """a 끝과 b 앞이 둘 다 숫자인가 (이으면 '108' + '1.2倍' → '1081.2倍'처럼 다른 수가 됨)."""
    a, b = a.strip(), b.strip()
    return a[-1:].isdigit() and b[:1].isdigit()


def _join_same_line(boxes, can_continue):
    """OCR이 한 줄을 둘로 쪼갠 경우 (예: '新朋友、' + '老对头……') 이어 붙인다.

    같은 줄의 별개 UI 문구(예: '攻击564'와 '防御88')를 붙이지 않도록,
    이은 문장이 사전의 앞부분일 때만 붙인다.
    """
    if not can_continue:
        return boxes
    boxes = sorted(boxes, key=lambda b: (b["x0"], b["y0"]))
    out = []
    for b in boxes:
        h = b["y1"] - b["y0"]
        for m in out:
            # 숫자만 있는 조각(알림 개수 '39')을 옆 문구('5天')에 붙이면 '395天'처럼 숫자가 바뀜
            if not HAN.search(m["text"]) or m.get("vertical") or b.get("vertical"):
                continue
            # 숫자와 숫자가 맞닿으면 두 수가 한 수로 붙음: 사전 문장의 정확한 앞부분일 때만
            if digits_touch(m["text"], b["text"]) and not can_continue(m["text"] + b["text"], False):
                continue
            overlap = min(m["y1"], b["y1"]) - max(m["y0"], b["y0"])
            gap = b["x0"] - m["x1"]
            # OCR 상자는 옆 상자와 글자 반~한 개 정도 겹치기도 함 (위수 협의 설명 첫 줄 '…20层，' + '使自身及周围四'이
            # 12px(글자 0.7개) 겹쳐 잇지 못하고 문단 전체가 번역 없이 남았음). 이은 문장이 사전 앞부분일 때만 잇는다
            if overlap > 0.5 * min(h, m["y1"] - m["y0"]) and -h * 1.0 <= gap < h * 2 \
                    and can_continue(m["text"] + b["text"]):
                m["text"] += b["text"]
                # 겹친 조각은 뒤 조각 끝이 앞 조각 끝보다 왼쪽일 수 있다 (폰 joinRow처럼 큰 쪽)
                m["x1"], m["y0"], m["y1"] = max(m["x1"], b["x1"]), min(m["y0"], b["y0"]), max(m["y1"], b["y1"])
                m["lh"] = max(m["lh"], b["lh"])
                break
        else:
            out.append(dict(b))
    return out


def _reading_order(boxes):
    """위에서 아래로, 같은 줄(가운데 높이가 글자 반 높이 안)끼리는 왼쪽부터.

    y0만으로 줄 세우면 같은 줄의 오른쪽 조각이 1px 위에 있다고 먼저 처리돼, 왼쪽 조각이 붙기 전에 문단에서 떨어져 나갔음
    (위수 협의 효과 설명 셋째 줄 '员平均承担：' y0=302 / '【坚守】干员受到伤害时…' y0=301).
    """
    out, row, row_cy = [], [], 0.0
    for b in sorted(boxes, key=lambda b: (b["y0"], b["x0"])):
        cy = (b["y0"] + b["y1"]) / 2
        if row and abs(cy - row_cy) > 0.5 * min(b["lh"], row[0]["lh"]):
            out += sorted(row, key=lambda r: r["x0"])
            row = []
        if not row:
            row_cy = cy
        row.append(b)
    return out + sorted(row, key=lambda r: r["x0"])


def merge_lines(items, screen_w, can_continue=None, is_entry=None, known=None, is_noise=None):
    """줄바꿈된 같은 문장을 하나로 합친다.

    합치는 조건: 바로 아래 줄이고 (OCR 상자가 살짝 겹치는 것도 허용), 왼쪽 정렬과 글자 높이가 비슷하며,
      - 윗줄이 넓거나 (대사창 등), 또는
      - 두 줄을 이은 문장이 사전의 어떤 문장의 앞부분일 때 (좁은 설명 패널)
    메뉴 목록처럼 이어 붙여도 사전에 없는 짧은 줄들은 따로 둔다.
    가운데 정렬 말풍선의 짧은 끝줄('吗？')은 윗줄 폭 안에 있고 이은 문장이 사전에 있으면 합친다.
    is_entry가 있으면, 각각 사전에 그대로 있는 두 줄은 이은 문장이 사전에 없는 한 넓어도 합치지 않는다
    (배너의 '寻访现已开放' / '特定干员出率上升').
    known이 있으면, 합친 문장을 사전에서 못 찾을 때 찾을 수 있는 가장 긴 앞부분까지만 잇고 나머지 줄은 다시 합쳐 본다
    (스탯 표의 '生命上限 1888' 아래 '攻击'처럼 이어 붙이면 둘 다 번역을 못 하는 경우).
    is_noise: 아이콘+숫자 잡음 줄('区835') 판정. 없으면 사전 쪽(can_continue가 있을 때) matcher의 것을 쓴다.
    """
    if is_noise is None and can_continue is not None:
        from matcher import Matcher
        is_noise = Matcher.is_noise
    boxes = _reading_order(_join_same_line([to_box(i) for i in items], can_continue))
    return _merge_boxes(boxes, screen_w, can_continue, is_entry, known, is_noise)


# 잘못 이은 문단을 되돌릴 때 남길 앞부분 후보: 가장 긴 PREFIX_LONGEST개와, 그보다 짧으면 문장이 끝나는 곳에서 끊긴 것만,
# 모두 PREFIX_TRIES개까지. 모든 앞부분을 찾아보고 남은 줄로 다시 되풀이하면 사전에 없는 넓은 줄 20개에 찾기 190번(8초)이
# 들었다 (12-12 검토). 문장 끝에서만 찾으면 안 됨: 사전 문장의 앞부분도 '찾힘'이라, 합친 스테이지 설명의 앞부분이
# 문장 가운데('…额外技力恢复')에서 끝나는 것을 남겨야 했다 (녹화 56·424)
SENT_END = "。！？!?…」』”；;"
PREFIX_LONGEST = 8
PREFIX_TRIES = 12
# 앞부분으로 못 찾으면 위 줄을 이만큼까지 떼어 본다: 따로인 줄(다른 항목)이 문단 위에 붙은 것 (녹화 424)
LEAD_MAX = 3


def _snap(m):
    """합치는 중인 문단의 지금 모습 (사전에서 못 찾으면 이 앞부분으로 되돌림)."""
    return {k: (list(v) if k in ("parts", "lhs") else v) for k, v in m.items() if k != "snaps"}


def _merge_boxes(boxes, screen_w, can_continue, is_entry, known, is_noise):
    """merge_lines의 몸통: 읽는 순서로 놓인 상자들을 문단으로 합친다."""
    merged = []
    for b in boxes:
        lh = b["lh"]
        cy = (b["y0"] + b["y1"]) / 2
        # 아이콘+숫자 잡음 줄은 위아래 어느 쪽으로도 잇지 않는다 (번역할 글이 아님)
        b_noise = bool(is_noise and is_noise(b["text"]))
        for m in merged:
            # 세로쓰기 글자(홈의 '干/员')는 그 자체로 완결: 아래 머리글('招募')과 이어 '干员招募'로 만들지 않음.
            # 한자가 없는 줄은 위아래 어느 쪽이든 잇지 않음 (배너 아래 개수 'x1', 이벤트 상점의 개수 '108' 아래
            # '1.2倍声望&龙门币'를 이어 '1081.2배'가 나왔음)
            if (m.get("vertical") or b.get("vertical") or not HAN.search(b["text"]) or not HAN.search(m["text"])
                    or b_noise or m.get("noise")):
                continue
            # 숫자와 숫자가 맞닿는 합침은 이은 문장이 사전 문장의 '정확한' 앞부분일 때만
            if digits_touch(m["text"], b["text"]) and not (can_continue and can_continue(m["text"] + b["text"], False)):
                continue
            last_w = m["last_x1"] - m["x0"]
            last_lh = m["last_lh"]
            ratio = lh / max(last_lh, 1)
            # 줄 사이는 상자 끝이 아니라 줄 가운데 간격과 글줄 높이로 판단한다.
            # 긴 줄은 OCR 상자가 기울어 실제 글자보다 두 배 높게 잡혀 위아래 상자가 크게 겹치기 때문 (말풍선)
            dy = cy - m["last_cy"]
            unit = min(lh, last_lh)
            # 여러 줄 문단의 마지막 줄을 OCR이 둘로 쪼갠 오른쪽 조각: 이은 문장이 사전 앞부분일 때만 그 줄에 잇는다
            # (한 줄짜리는 _join_same_line이 이미 봄. 문단 중간 줄 조각은 그 줄만으로는 사전 앞부분이 아니라 못 이었음)
            gap = b["x0"] - m["last_x1"]
            if (m["n_lines"] > 1 and abs(dy) < 0.5 * unit and -unit <= gap < unit * 2 and 0.7 < ratio < 1.45
                    and can_continue and can_continue(m["text"] + b["text"])):
                m["text"] += b["text"]
                m["x1"], m["y1"] = max(m["x1"], b["x1"]), max(m["y1"], b["y1"])
                m["last_x1"] = b["x1"]
                m["parts"].append(b)
                m["snaps"].append(_snap(m))
                break
            below = 0.6 * unit <= dy <= 2.2 * max(lh, last_lh)
            if not below:
                continue
            left_aligned = abs(m["x0"] - b["x0"]) < unit * 0.8
            # 짧은 끝줄은 글자 높이가 비슷하고, 이은 문장이 사전 문장의 '정확한' 앞부분일 때만
            # (비슷한 문장까지 허용하면 말풍선 옆 '好友'·배너 '月卡'까지 꼬리로 붙음)
            short_tail = (len(b["text"]) <= 3 and m["x0"] <= (b["x0"] + b["x1"]) / 2 <= m["x1"]
                          and 0.6 < ratio < 1.6 and can_continue and can_continue(m["text"] + b["text"], False))
            joined_known = can_continue and can_continue(m["text"] + b["text"])
            # 각각 사전에 그대로 있는 두 줄(대사 기록의 화자별 대사 '两点之间，直线最短。' / '没错。')은
            # 이은 문장이 사전 문장의 '정확한' 앞부분일 때만 잇는다 (비슷한 문장이 있다고 잇지 않음)
            if joined_known and is_entry and is_entry(m["text"]) and is_entry(b["text"])                     and not can_continue(m["text"] + b["text"], False):
                joined_known = False
            # 가운데 정렬된 여러 줄(통합 전략 이벤트 설명, 오퍼레이터 대사): 윗줄과 가운데가 같고 이은 문장이 사전에 있으면 합침
            centered = (abs(m["last_cx"] - (b["x0"] + b["x1"]) / 2) < unit * 2 and 0.7 < ratio < 1.45
                        and joined_known)
            if not (left_aligned or short_tail or centered):
                continue
            # 짧은 마지막 줄은 OCR 상자가 크게 잡히기도 하므로, 사전 근거가 있으면 높이 차이를 더 허용
            wide = last_w >= screen_w * WRAP_MIN_RATIO and 0.7 < ratio < 1.45
            # 넓은 줄 아래라도, 아랫줄이 사전에 그대로 있는 별개 문구이고 이은 문장은 사전에 없으면 합치지 않음
            # (말풍선 아래의 배너 '博览群书组合包', 배너 두 줄 '寻访现已开放' / '特定干员出率上升')
            if wide and is_entry and is_entry(b["text"]) and not joined_known:
                wide = False
            if wide or short_tail or centered or (0.6 < ratio < 1.7 and joined_known):
                m["text"] += b["text"]
                m["x0"], m["x1"], m["y1"] = min(m["x0"], b["x0"]), max(m["x1"], b["x1"]), b["y1"]
                m["last_y0"], m["last_x1"], m["last_cy"], m["last_lh"] = b["y0"], b["x1"], cy, lh
                m["last_cx"] = (b["x0"] + b["x1"]) / 2
                # 글줄 높이는 여러 줄의 가운데값: OCR이 가끔 두 줄을 한 상자로 잡아 한 줄만 두 배로 나옴
                m["lhs"].append(lh)
                m["line_h"] = sorted(m["lhs"])[len(m["lhs"]) // 2]
                m["n_lines"] += 1
                m["vertical"] = False
                m["parts"].append(b)
                m["snaps"].append(_snap(m))
                break
        else:
            merged.append({**b, "last_y0": b["y0"], "last_x1": b["x1"], "last_cy": cy, "last_lh": lh,
                           "last_cx": (b["x0"] + b["x1"]) / 2, "line_h": lh, "lhs": [lh], "n_lines": 1, "parts": [b],
                           "noise": b_noise, "snaps": []})
    if known:
        out = []
        for m in merged:
            if len(m["parts"]) == 1 or known(m["text"]):
                out.append(m)
                continue
            # 이은 문장을 사전에서 못 찾음: 찾을 수 있는 가장 긴 앞부분(문장 끝에서 끊긴 것)까지만 잇고, 남은 줄은 다시 합쳐 본다.
            # 예전에는 모든 줄을 낱낱이 되돌려, 맞게 이은 앞부분까지 잃었다 (스테이지 설명 '所以趁早出发吧…于你。我方单位…'을
            # 한 글자씩 그리는 중에 조각 몇 개가 덜 그려져 이은 문장 전체는 못 찾고, 첫 줄만 남았음)
            cands = [sn for i, sn in enumerate(reversed(m["snaps"][:-1]))
                     if i < PREFIX_LONGEST or sn["text"].rstrip()[-1:] in SENT_END]
            keep = next((sn for sn in cands[:PREFIX_TRIES] if known(sn["text"])), None)
            parts = m["parts"]
            if keep:
                out.append(keep)
                out.extend(_merge_boxes(parts[len(keep["parts"]):], screen_w, can_continue, is_entry, known, is_noise))
                continue
            # 위에 따로인 줄이 붙었을 수 있다 (위수 협의 설명: '携带装备的…'·'<每叠加25层>…' 두 줄 아래 '<在场6名…' 문단이
            # 붙어 통째로는 못 찾았음, 녹화 424): 위 줄 1~LEAD_MAX개를 떼고 남은 줄 전체가 찾히면 그것만 다시 합친다
            lead = next((j for j in range(1, min(LEAD_MAX, len(parts) - 2) + 1)
                         if known("".join(p["text"] for p in parts[j:]))), None)
            out.extend({**b, "line_h": b["lh"], "n_lines": 1} for b in parts[:lead or len(parts)])
            if lead:
                out.extend(_merge_boxes(parts[lead:], screen_w, can_continue, is_entry, known, is_noise))
        merged = out
    for m in merged:
        m.pop("snaps", None)
    return merged
