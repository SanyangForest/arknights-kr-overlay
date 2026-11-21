"""위수 협의 도우미 (out/garrison.html): 이번 판 금지 맹약을 넣으면 할 만한 조합을 골라 주는 한 장짜리 페이지

  자료  data/aksweep/        github.com/dazauzai/ak-sweep (MIT) — bilibili 작성자 조합 76개, 오퍼레이터·맹약 명단,
                             중첩 분석(SWEEP_INDEX), 맹약·전략 아이콘, 오퍼레이터 얼굴. 다시 받을 때는 사용자 허락 먼저.
        extra/garrison_ko.json  조합 한국어 번역 + 작성자가 밝힌 '할 수 있는 조건'(cond)
        extra/garrison_meta.json 최고 난이도 근거(웹 조사): 나라별 판정, 조합별 혼자 N20/4인 종극 근거·비추
        out/dict_zh_ko.json     이름 번역 (없으면 한국 서버 캐릭터 표의 공식 이름)
        data/gamedata           맹약 이름 확인용 (V3_1 bondInfoDict)
  화면  garrison/template.html 에 데이터를 넣어 out/garrison.html 로 쓴다.
  판정은 ak-sweep의 '本局禁用' 규칙을 옮긴 것: 오퍼레이터는 핵심 맹약이 있으면 그게 전부 금지될 때,
  없으면 부가 맹약이 전부 금지될 때 빠진다. 밴 스크린샷 인식도 ak-sweep 코드(MIT)를 옮김.

  python build_garrison.py
"""

import base64
import io
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SW = ROOT / "data" / "aksweep"
TEMPLATE = ROOT / "garrison" / "template.html"
OUT = ROOT / "out" / "garrison.html"

# 대조표에 없거나 표기를 맞춘 이름 (게임 한국어판 위수 협의 표기 우선)
NAME_FIX = {
    "Mechanist": "메카니스트",
    "暴躁铁皮": "거대하고 못생긴 것",
    "大丑": "거대하고 못생긴 것",
    "奶羊": "에이야퍄들라 더 크비트 아스카",
    "追随者们": "추종자들",
}
WHEN_KO = {
    "停在二本（2-8回合）": "2레벨 유지 (2~8라운드)",
    "1-5回合": "1~5라운드",
    "约4/5回合": "4~5라운드쯤",
    "6/7回合，三本": "6~7라운드, 3레벨",
    "8/9回合，四本": "8~9라운드, 4레벨",
    "约 1–9/10 回合": "1~9/10라운드쯤",
    "10 回合升本": "10라운드에 레벨업",
    "1–4 回合，速三": "1~4라운드, 빠르게 3레벨",
    "停在三本": "3레벨 유지",
}
HAN = re.compile(r"[一-鿿]")
# 라운드 수입(기본값): LBEILC/StrongholdAssistant data/round_income.json (Apache-2.0)의 default. 8라운드부터는 추정값
ROUND_INCOME = [4, 5, 6, 7, 8, 9, 10, 11, 11, 11, 11, 11, 11, 11, 11]

# ---- 단계 → 대략 라운드 (게임 옆에서 '지금 라운드' 표시용, 어림값) ----
_CN = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
_N = r"[0-9一二三四五六七八九十]+"
R_LV = {1: (1, 1), 2: (2, 3), 3: (4, 6), 4: (7, 9), 5: (10, 12), 6: (13, 15)}   # 본(레벨) → 라운드 기본값


def _num(x):
    if x.isdigit():
        return int(x)
    if x.startswith("十"):
        return 10 + (_CN.get(x[1:], 0) if len(x) > 1 else 0)
    if "十" in x:
        a, b = x.split("十")
        return _CN[a] * 10 + (_CN.get(b, 0) if b else 0)
    return _CN.get(x, 0)


def stage_rounds(label, when=""):
    """단계 이름(중국어 원문)에서 대략 라운드 [시작, 끝]. 때와 상관없는 묶음(중첩 카드·부가 맹약 등)은 None."""
    t = (label or "") + " " + (when or "")
    if "号位" in t:
        return None
    lv = r"[一二三四五六1-6]"
    m = re.search(rf"({_N})\s*[–\-~～到至/／]\s*({_N})\s*回合", t)
    if m:
        return [_num(m.group(1)), _num(m.group(2))]
    m = re.search(rf"({_N})\s*[、，,]\s*({_N})\s*回合", t)
    if m:
        return [_num(m.group(1)), _num(m.group(2))]
    m = re.search(rf"第?\s*({_N})\s*回合\s*起", t)
    if m:
        return [_num(m.group(1)), 15]
    m = re.search(rf"({_N})\s*回合\s*前", t)
    if m:
        end = max(1, _num(m.group(1)) - 1)
        lvm = re.search(rf"({lv})\s*(?=本|阶)", t)
        return [min(R_LV[_num(lvm.group(1))][0], end), end] if lvm else [1, end]
    m = re.search(rf"前\s*({_N})\s*回合", t)
    if m:
        return [1, _num(m.group(1))]
    m = re.search(rf"第\s*({_N})\s*回合\s*到", t)
    if m:
        a = _num(m.group(1))
        return [a, a + 4]
    m = re.search(rf"(?:第\s*)?({_N})\s*回合", t)
    if m:
        a = _num(m.group(1))
        return [a, a]
    m = re.search(rf"({lv})\s*(?:到|～|~|–|-|、|，|碰)\s*({lv})\s*(?:本|阶)?", t)
    if m and re.search(r"本|阶|碰", t):
        a, b = _num(m.group(1)), _num(m.group(2))
        return [R_LV[min(a, b)][0], R_LV[max(a, b)][1]]
    lvs = [_num(x) for x in re.findall(rf"({lv})\s*(?=本|阶)", t)]
    if lvs:
        lo = 1 if re.search(r"开局|低本|前\s*[一二三四五六]\s*本|到\s*[一二三四五六]\s*本", t) else min(lvs)
        if "后" in t and re.search(r"升\s*[一二三四五六]\s*本\s*后", t):
            return [R_LV[max(lvs)][0], 15]
        return [R_LV[lo][0], R_LV[max(lvs)][1]]
    if re.search(r"前中期", t):
        return [1, 9]
    if re.search(r"前期|开局|低本|最先", t):
        return [1, 6]
    if re.search(r"中后期", t):
        return [8, 12]
    if re.search(r"中期", t):
        return [6, 10]
    if re.search(r"后期|成型|大成|结局|最终|终端|boss|BOSS|通关|究极|打\s*boss", t):
        return [11, 15]
    if re.search(r"道中", t):
        return [4, 12]
    return None


# 갈아타기·막혔을 때 문장 고르기 (번역문 기준)
PIVOT_STRONG = re.compile(r"안 나오면|안 오면|못 찾으면|못 잡으면|계속 안|안 와도|안 나와도|돌아가|변경|포기|억지로|갈아|전환|대신")
PIVOT_WEAK = re.compile(r"없으면|안 나왔|없을 때")


def load_js(name, var=None):
    s = (SW / name).read_text(encoding="utf-8")
    i = s.index(var) if var else 0
    j = s.index("{", i)
    return json.JSONDecoder().raw_decode(s[j:])[0]


def data_uri(path, size=None, quality=80):
    raw = path.read_bytes()
    if size:
        from PIL import Image
        im = Image.open(io.BytesIO(raw))
        im.thumbnail((size, size), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "WEBP", quality=quality, method=6)
        raw = buf.getvalue()
    return "data:image/webp;base64," + base64.b64encode(raw).decode()


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    builds_js = load_js("builds.js")
    data = load_js("data.js")
    ext = load_js("externals.js")
    index = load_js("index.js", "SWEEP_INDEX")
    ko = json.loads((ROOT / "out" / "dict_zh_ko.json").read_text(encoding="utf-8"))
    tr_path = ROOT / "extra" / "garrison_ko.json"
    tr = json.loads(tr_path.read_text(encoding="utf-8")) if tr_path.exists() else {"builds": {}}
    meta_path = ROOT / "extra" / "garrison_meta.json"
    meta_tr = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    game = ROOT / "data" / "gamedata"
    act = json.loads((game / "cn/gamedata/excel/activity_table.json").read_text(encoding="utf-8"))
    chars = json.loads((game / "cn/gamedata/excel/character_table.json").read_text(encoding="utf-8"))
    krp = game / "kr/gamedata/excel/character_table.json"
    kr = json.loads(krp.read_text(encoding="utf-8")) if krp.exists() else {}
    modes = act["activity"]["AUTOCHESS"]
    act_id = sorted(modes)[-1]
    version = sorted(modes[act_id])[-1]
    ac = modes[act_id][version]

    id_of = {}
    for cid, c in chars.items():
        id_of.setdefault(c.get("name"), cid)

    def name_ko(zh):
        bare = zh.strip("“”\"'")
        if bare in NAME_FIX:
            return NAME_FIX[bare]
        v = ko.get(zh) or ko.get(zh.strip("“”\"'"))
        if not v and id_of.get(zh) in kr:
            v = kr[id_of[zh]].get("name")
        return (v or zh).strip("'")

    # 맹약: ak-sweep 명단을 게임 데이터와 맞춰 봄
    game_bonds = {b["name"] for b in ac["bondInfoDict"].values()}
    bonds = []
    for b in data["bonds"]:
        if b["name"] not in game_bonds:
            print("  게임 데이터에 없는 맹약:", b["name"])
        icon = SW / b["icon"] if b.get("icon") else None
        bonds.append({"zh": b["name"], "ko": name_ko(b["name"]), "kind": b["kind"], "need": b.get("need"),
                      "n": len(b.get("membersFromDb") or b.get("members") or []),
                      "icon": data_uri(icon) if icon and icon.exists() else ""})
    missing_bonds = game_bonds - {b["zh"] for b in bonds}
    if missing_bonds:
        print("  ak-sweep에 없는 맹약(새 시즌?):", ", ".join(sorted(missing_bonds)))

    # 조합에 나오는 이름
    used = set()
    for b in builds_js["builds"]:
        for st in b["stages"] + (b.get("extras") or []):
            used.update(st.get("ops") or [])
            used.update(st.get("bench") or [])
            for e in st.get("equip") or []:
                if e.get("op"):
                    used.add(e["op"])
        used.update(b.get("carry") or [])

    avatars, av_index = [], {}

    def avatar(path):
        if not path:
            return -1
        if path not in av_index:
            p = SW / path
            if not p.exists():
                return -1
            av_index[path] = len(avatars)
            avatars.append(data_uri(p, 64, 78))
        return av_index[path]

    ops = {}
    for o in data["operators"]:
        ops[o["name"]] = {"ko": name_ko(o["name"]), "t": o["tier"], "b": o["bonds"],
                          "a": avatar(o.get("avatar")) if o["name"] in used else -1}
    exts = {}
    for o in ext["operators"]:
        if o["name"] in ops:
            continue
        exts[o["name"]] = {"ko": name_ko(o["name"]), "b": o["bonds"],
                           "a": avatar(o.get("avatar")) if o["name"] in used else -1}
    unknown = sorted(n for n in used if n not in ops and n not in exts)
    if unknown:
        print("  명단에 없는 이름(장비·특수):", ", ".join(unknown))

    # 상점 비용(티어)이 게임 데이터와 다른지
    tier_game = {}
    for s in ac["charShopChessDatas"].values():
        zh = chars.get(s["charId"], {}).get("name")
        if zh:
            tier_game[zh] = s["chessLevel"]
    diff = [f"{n}({o['t']}→{tier_game[n]})" for n, o in ops.items() if n in tier_game and tier_game[n] != o["t"]]
    if diff:
        print("  티어가 다른 오퍼레이터:", ", ".join(diff))

    # 중첩 핵심: ak-sweep buildStack 의 cores (keyFor / bondSources.key)
    meta = index.get("ops", {})
    src = index.get("bondSources", {})

    def stack_cores(b, names):
        skip = set(b.get("stackSkip") or [])
        cores = []
        for bond in b.get("bonds") or []:
            if bond in skip:
                continue
            for r in src.get(bond, []):
                n = r["op"]
                if n in names and n not in cores and (r.get("key") or bond in (meta.get(n, {}).get("keyFor") or [])):
                    cores.append(n)
        return cores

    # 자체 편성(외원) 추천 문장: 오퍼레이터 이름 근처의 '五阶/六阶'로 넣을 칸을 읽음
    DIY_NONE = re.compile(r"自选编队[（(]?外援[)）]?什么都不选|不需要自选编队|不要带自选编队|五阶自选位不建议放外援")

    def diy_info(b, names):
        text = json.dumps(b, ensure_ascii=False)
        used = [n for n in names if n in exts and n not in ops]
        out_ops = []
        for n in used:
            m = (re.search(re.escape(n) + r"[^。；;\"]{0,14}?([五六])阶", text)
                 or re.search(r"([五六])阶[^。；;\"]{0,10}?" + re.escape(n), text))
            out_ops.append({"n": n, "t": (5 if m.group(1) == "五" else 6) if m else 0})
        none = bool(DIY_NONE.search(text))
        opt = any("可不带" in (st.get("label") or "") for st in (b.get("stages") or []) + (b.get("extras") or [])
                  if set((st.get("ops") or [])) & set(used))
        return {"ops": out_ops, "none": none, "opt": opt} if out_ops or none else None

    def pivots(x):
        keys = set(x["carry"]) | set(x["cores"])
        key_ko = [name_ko(n) for n in keys]
        lines = list(x["notes"]) + ([x["pinned"]] if x["pinned"] else []) + list(x["shop"])
        for st in x["stages"] + x["extras"]:
            lines += st["notes"]
        scored = []
        for i, ln in enumerate(lines):
            if len(ln) > 170 or "스킬" in ln:
                continue
            sc = (3 if PIVOT_STRONG.search(ln) else 0) + (1 if PIVOT_WEAK.search(ln) else 0)
            if sc == 0:
                continue
            sc += 2 if any(k and k in ln for k in key_ko) else 0
            sc += 1 if re.search(r"\d+\s*(라운드|레벨)", ln) else 0
            scored.append((-sc, i, ln))
        scored.sort()
        seen, res = set(), []
        for sc, i, ln in scored:
            if -sc < 3 or ln in seen:
                continue
            seen.add(ln)
            res.append(ln)
            if len(res) == 4:
                break
        return res

    band_icon = {}
    builds, untranslated = [], []
    # 한 영상에 조합 여러 개(한 장 정리 영상 등)면 즐겨찾기를 조합 수로 나눠 순위에 씀
    per_video = {}
    for b in builds_js["builds"]:
        v = (b.get("source") or {}).get("bvid") or b.get("bvid") or b["id"]
        per_video[v] = per_video.get(v, 0) + 1
    for b in builds_js["builds"]:
        t = tr["builds"].get(b["id"])
        if not t:
            untranslated.append(b["id"])
            t = {}

        def pick(seq, i, key=None):
            seq = seq or []
            if i >= len(seq):
                return None
            v = seq[i]
            return v.get(key) if key and isinstance(v, dict) else v

        def stages(key):
            out = []
            for i, st in enumerate(b.get(key) or []):
                ts = pick(t.get(key), i) or {}
                out.append({
                    "label": ts.get("label") or st.get("label") or "",
                    "short": ts.get("short") or st.get("short") or "",
                    "comp": ts.get("comp") or st.get("comp") or "",
                    "when": WHEN_KO.get(st.get("when"), st.get("when") or ""),
                    "r": stage_rounds(st.get("label"), st.get("when")),
                    "ops": st.get("ops") or [], "bench": st.get("bench") or [],
                    "equip": [{"op": e.get("op") or "", "items": [name_ko(x) for x in e.get("items") or []]}
                              for e in st.get("equip") or []],
                    "notes": ts.get("notes") or st.get("notes") or [],
                })
            return out

        strategies = []
        for i, s in enumerate(b["strategies"]):
            if s.get("icon") and s["name"] not in band_icon:
                p = SW / s["icon"]
                band_icon[s["name"]] = data_uri(p, 56, 80) if p.exists() else ""
            strategies.append({"zh": s["name"], "ko": name_ko(s["name"]),
                               "note": pick(t.get("strategies"), i) or s.get("note") or ""})
        names = set()
        for st in b["stages"] + (b.get("extras") or []):
            names.update(st.get("ops") or [])
            names.update(st.get("bench") or [])
        ordered = []
        for st in b["stages"] + (b.get("extras") or []):
            for n in (st.get("ops") or []) + (st.get("bench") or []):
                if n not in ordered:
                    ordered.append(n)
        for n in b.get("carry") or []:
            if n not in ordered:
                ordered.append(n)
        src_info = b.get("source") or {}
        vid = src_info.get("bvid") or b.get("bvid") or b["id"]
        builds.append({
            "id": b["id"], "title": t.get("title") or b["name"], "summary": t.get("summary") or b["summary"],
            "take": t.get("takeLabel") or b.get("takeLabel") or "", "pinned": t.get("pinned") or b.get("pinned") or "",
            "bonds": b["bonds"], "carry": b.get("carry") or [], "strategies": strategies,
            "shop": t.get("shop") or b["shop"], "notes": t.get("notes") or b.get("notes") or [],
            "stages": stages("stages"), "extras": stages("extras"),
            "cores": stack_cores(b, names), "noFinal": bool(b.get("noFinal")), "cond": t.get("cond"),
            "diy": diy_info(b, ordered),
            "src": {"author": src_info.get("author", ""), "bvid": src_info.get("bvid") or b.get("bvid", ""),
                    "title": src_info.get("title", ""), "date": (src_info.get("published") or "")[:10],
                    "fav": src_info.get("fav") or 0, "play": src_info.get("play") or 0,
                    "n": per_video[vid], "share": round((src_info.get("fav") or 0) / per_video[vid])},
        })
    for x in builds:
        x["pivots"] = pivots(x)
    diy_tier = {}
    for x in builds:
        for o in (x["diy"] or {}).get("ops", []):
            if o["t"]:
                diy_tier.setdefault(o["n"], {}).setdefault(o["t"], 0)
                diy_tier[o["n"]][o["t"]] += 1
    diy_tier = {n: max(c, key=c.get) for n, c in diy_tier.items()}
    left = [x["id"] for x in builds if HAN.search(json.dumps({k: x[k] for k in ("title", "summary", "shop", "notes")},
                                                               ensure_ascii=False))]
    groups = [{"id": g["id"], "takes": g["takes"]} for g in builds_js["groups"]]
    in_group = {t for g in groups for t in g["takes"]}
    groups += [{"id": x["id"], "takes": [x["id"]]} for x in builds if x["id"] not in in_group]

    # 레벨업 기본 가격(게임 데이터 shopLevelDataDict, 1→2 … 5→6)
    lvp = {m: [v[str(k)]["initialUpgradePrice"] for k in range(1, 6)] for m, v in ac["shopLevelDataDict"].items()}
    econ = {"price": {"solo": lvp.get("mode_single_20"), "multi": lvp.get("mode_multi_abyss"), "low": lvp.get("mode_multi_funny")},
            "income": ROUND_INCOME}
    # 전략 고르기 목록: 조합에 나오는 전략만, 많이 쓰이는 순
    strat_n, strat_first = {}, {}
    for x in builds:
        for i, s in enumerate(x["strategies"]):
            strat_n[s["zh"]] = strat_n.get(s["zh"], 0) + 1
            if i == 0:
                strat_first[s["zh"]] = strat_first.get(s["zh"], 0) + 1
    strat_ko = {s["zh"]: s["ko"] for x in builds for s in x["strategies"]}
    strats = [{"zh": z, "ko": strat_ko[z], "n": n, "first": strat_first.get(z, 0)}
              for z, n in sorted(strat_n.items(), key=lambda kv: (-strat_first.get(kv[0], 0), -kv[1]))]
    ids = {x["id"] for x in builds}
    for bid in (meta_tr.get("builds") or {}):
        if bid not in ids:
            print("  garrison_meta.json에 없는 조합 id:", bid)

    stats = sorted({(b.get("source") or {}).get("statsAsOf", "") for b in builds_js["builds"]} - {""})
    out = {
        "game": f"{act_id} {version}",
        "statsAsOf": stats[-1] if stats else "",
        "aksweep": (SW / "VERSION").read_text(encoding="utf-8").strip() if (SW / "VERSION").exists() else "",
        "bonds": bonds, "ops": ops, "ext": exts, "avatars": avatars, "bands": band_icon,
        "builds": builds, "groups": groups, "strats": strats, "diyTier": diy_tier, "econ": econ,
        "meta": {"asOf": meta_tr.get("asOf", ""), "nations": meta_tr.get("nations") or {}, "builds": meta_tr.get("builds") or {}},
        "fixedBans": [{"label": "낮은 난이도(표준·극속·규정 1~4)", "bonds": g["bonds"]}
                      for g in (ext.get("rules") or {}).get("fixedBans") or []],
    }
    html = TEMPLATE.read_text(encoding="utf-8")
    payload = json.dumps(out, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = html.replace("/*__GARRISON_DATA__*/null", payload)
    # 단독 파일(브라우저·앱 WebView)은 문서 틀을 씌우고, Artifact용은 틀 없이 (게시할 때 틀이 씌워짐)
    OUT.write_text('<!doctype html>\n<html lang="ko"><head><meta charset="utf-8">\n'
                   '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">\n'
                   '<style>[hidden]{display:none!important}body{margin:0}img{max-width:100%}</style>\n'
                   + html + "\n</html>\n", encoding="utf-8")
    (OUT.parent / "garrison_artifact.html").write_text(html, encoding="utf-8")
    print(f"위수 협의 도우미 {act_id} {version}: 맹약 {len(bonds)}, 오퍼레이터 {len(ops)}+{len(exts)}, "
          f"조합 {len(builds)} (계열 {len(groups)}), 얼굴 {len(avatars)} → {OUT.relative_to(ROOT)} "
          f"({OUT.stat().st_size // 1024} KB)")
    if untranslated:
        print(f"  번역 없는 조합 {len(untranslated)}개:", ", ".join(untranslated[:8]), "…" if len(untranslated) > 8 else "")
    if left:
        print(f"  중국어가 남은 조합 {len(left)}개:", ", ".join(left[:8]))


if __name__ == "__main__":
    main()
