"""병렬 번역용 묶음(JSON)을 만든다.

  names  : 새 고유명사(glossary_new.tsv) → chunks/names_XX.json
  content: 번역 필요 문장(untranslated.tsv) → chunks/content_XXX.json
           스토리는 파일 안의 대사 순서와 화자를 유지하고, 데이터 표는 표별로 묶는다.

각 묶음에는 그 안에 나오는 공식 용어(glossary.tsv)와 확정된 새 고유명사(extra/claude_names*.tsv)를 붙인다.
원문에 공식 번역이 있으면 우리가 정했던 이름보다 공식을 쓰고, 짧은 일반어 잡음(中的→명중 등)은 빼며,
세계관 핵심 용어(CORE_TERMS: 源石, 天灾, 感染者…)는 개수 제한과 상관없이 붙인다.
번역 결과는 같은 이름의 .out.partNN.jsonl({"id", "ko"} 한 줄씩)로 받는다.
이미 만든 묶음에 있는 원문은 진행 중이어도 다시 넣지 않는다.

사용법:
  python prep_chunks.py names   <공개 데이터 경로> [--parts 2]
  python prep_chunks.py content <공개 데이터 경로> [--chars 30000]
"""

import argparse
import bisect
import csv
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

from build_dict import HAN, NON_SCRIPT_FILES, story_tokens
from tsvio import unesc

ROOT = Path(__file__).parent
OUT = ROOT / "chunks"
OFFICIAL_SOURCES = {"i18n", "excel", "story"}

# 묶음에 원문이 있으면 개수 제한과 상관없이 늘 붙이는 세계관 핵심 용어. 번역은 공식 문장에서 잰 표기 (2026-12-12,
# 원문에 그 용어가 든 공식 문장 중 이 번역이 나온 비율이 모두 89% 이상). 용어집 값을 그대로 쓰지 않는 것은
# 整合运动처럼 용어집에는 화자 이름('리유니온 멤버')으로 들어 있는 경우가 있어서.
CORE_TERMS = {
    "源石": "오리지늄", "源石技艺": "오리지늄 아츠", "源石虫": "원석충", "天灾": "재앙", "天灾信使": "재앙정보전달자",
    "感染者": "감염자", "矿石病": "광석병", "整合运动": "리유니온", "罗德岛": "로도스 아일랜드", "博士": "박사",
    "干员": "오퍼레이터", "术师": "캐스터", "移动城市": "이동도시", "近卫局": "근위국", "莱茵生命": "라인 랩",
    "企鹅物流": "펭귄 로지스틱스", "深海猎人": "어비설 헌터스", "海嗣": "시본", "邪魔": "데몬", "坍缩体": "붕괴체",
    "乌萨斯": "우르수스", "炎国": "염국", "维多利亚": "빅토리아", "卡兹戴尔": "카즈델", "萨卡兹": "살카즈", "龙门": "용문",
    "莱塔尼亚": "라이타니엔", "拉特兰": "라테라노", "哥伦比亚": "컬럼비아", "伊比利亚": "이베리아", "阿戈尔": "에기르",
    "萨尔贡": "사르곤", "叙拉古": "시라쿠사", "雷姆必拓": "림 빌리턴", "谢拉格": "쉐라그", "卡西米尔": "카시미어",
    "米诺斯": "미노스", "玻利瓦尔": "볼리바르", "萨米": "사미", "东国": "극동",
    "萨科塔": "산크타", "菲林": "필라인", "佩洛": "페로", "沃尔珀": "불포", "黎博利": "리베리", "阿达克利斯": "아다크리스",
    "卡普里尼": "카프리니", "瓦伊凡": "와이번", "杜林": "두린", "库兰塔": "쿠란타",
}

# 짧은 일반어 잡음: 용어집의 中的→명중, 好的→완료, 算了→'아냐, 됐어'처럼 스킨·통합 전략·생息演算 제목에서 온 짧은 말.
# 그 원문이 든 공식 문장(NOISE_MIN개 이상) 중 그 번역을 쓰는 비율이 NOISE_RATE 미만이면 뺀다.
# 잰 값: 中的 0.00, 好的 0.00, 算了 0.01, 医生(Doc) 0.02, 时代(에포크) 0.07, 一天(하루) 0.24 / 双月(Iana) 0.37, 暴雨 0.51, 源石 0.89
NOISE_MAX_LEN = 4
NOISE_MIN = 5
NOISE_RATE = 0.3

def read_tsv(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))


def already_done():
    """extra/의 번역과 이미 만든 묶음(진행 중 포함)에 있는 원문."""
    done = set()
    for tsv in (ROOT / "extra").glob("*.tsv"):
        done |= {unesc(r["zh"]) for r in read_tsv(tsv)}
    for src in OUT.glob("*.json"):
        done |= {it["zh"] for it in json.loads(src.read_text(encoding="utf-8"))["items"]}
    return done


class NoiseCheck:
    """짧은 용어의 번역을 공식 문장이 거의 안 쓰면 일반어 잡음으로 본다 (NOISE_* 참고). 결과는 캐시."""

    def __init__(self, sentences):
        self.rows = sentences
        self.blob = "\0".join(zh for zh, _ in sentences)
        self.starts, pos = [], 0
        for zh, _ in sentences:
            self.starts.append(pos)
            pos += len(zh) + 1
        self.cache = {}

    def generic(self, zh, ko):
        if len(zh) > NOISE_MAX_LEN:
            return False
        if (zh, ko) not in self.cache:
            rows, i = set(), self.blob.find(zh)
            while i >= 0:
                rows.add(bisect.bisect_right(self.starts, i) - 1)
                i = self.blob.find(zh, i + 1)
            rows = [r for r in rows if self.rows[r][0] != zh]  # 용어 자체 항목은 빼고 문장만
            k = re.sub(r"\s+", "", re.sub(r"<[^<>]*>", "", ko)).rstrip(".!?")
            hit = sum(1 for r in rows if k in re.sub(r"\s+", "", self.rows[r][1]))
            self.cache[(zh, ko)] = len(rows) >= NOISE_MIN and hit / len(rows) < NOISE_RATE
        return self.cache[(zh, ko)]


def load_glossary():
    """(우선 이름 목록, 용어집 목록, 잡음 판정). 목록은 긴 용어 우선.

    우선 이름(term_rules.tsv, 커뮤니티 표기, 확정된 새 고유명사)은 개수 제한 없이 모두 붙이고,
    용어집(out/glossary.tsv)은 제한 안에서 붙인다. 짧은 이름이 긴 용어에 밀려 빠지지 않도록.
    원문에 공식 번역(out/dict_zh_ko.tsv 출처 i18n/excel/story)이 있으면 우선 이름보다 공식을 쓴다
    (KR 공식 > 나무위키 > 아카라이브 > 직접 번역. 예전 묶음의 宝巫迦 '바우카'가 공식 '호후카'를 덮던 일).
    """
    official, sentences = {}, []
    with open(ROOT / "out/dict_zh_ko.tsv", encoding="utf-8", newline="") as f:
        next(f)
        for line in f:
            c = line.rstrip("\n").split("\t")
            if len(c) >= 4 and not OFFICIAL_SOURCES.isdisjoint(c[3].split(",")):
                zh, ko = unesc(c[0]), unesc(c[1])
                sentences.append((zh, ko))
                if len(zh) <= 30 and ko.strip() and not HAN.search(ko):
                    official[zh] = ko
    names, stale = {}, 0
    for r in read_tsv(ROOT / "term_rules.tsv"):
        names[unesc(r["zh"])] = unesc(r["ko"])
    for pattern in ("community_*.tsv", "claude_names*.tsv", "claude_batch*.tsv"):
        for tsv in sorted((ROOT / "extra").glob(pattern)):
            for r in read_tsv(tsv):
                names.setdefault(unesc(r["zh"]), unesc(r["ko"]))
    noise = NoiseCheck(sentences)
    for zh in names:
        # 공식 번역이 짧은 일반어 잡음이면(渠道 → 건물 이름 '수로') 바꾸지 않는다
        if zh in official and official[zh] != names[zh] and not noise.generic(zh, official[zh]):
            names[zh] = official[zh]
            stale += 1
    terms = {}
    for r in read_tsv(ROOT / "out/glossary.tsv"):
        zh = unesc(r["zh"])
        if len(zh) >= 2 and r["ko"] and zh not in names:
            terms[zh] = unesc(r["ko"])
    print(f"용어집: 우선 이름 {len(names):,}개 (공식 번역으로 바꾼 예전 표기 {stale}개), 용어 {len(terms):,}개", file=sys.stderr)
    by_len = lambda d: sorted(d.items(), key=lambda x: -len(x[0]))  # noqa: E731
    return by_len(names), by_len(terms), noise


def chunk_glossary(texts, glossary, limit=250):
    names, official, noise = glossary
    blob = "\n".join(texts)
    found, seen = [], set()

    def add(zh, ko):
        seen.add(zh)
        found.append({"zh": zh, "ko": ko})

    # 우선 이름에는 잡음 판정을 쓰지 않는다: 우리가 정한 인물 이름(西蒙 '사이먼')은 다른 공식 인물(시몬)과 원문이 겹칠 수 있음.
    # 한 글자 항목(皮, 角, 星…)만 뺀다 (온갖 낱말 안에 들어 있어서)
    for zh, ko in names:
        if len(zh) >= 2 and zh in blob:
            add(zh, ko)
    for zh, ko in CORE_TERMS.items():  # 제한과 상관없이
        if zh in blob and zh not in seen:
            add(zh, ko)
    n = 0
    for zh, ko in official:
        if n >= limit:
            break
        if zh in blob and zh not in seen and not noise.generic(zh, ko):
            add(zh, ko)
            n += 1
    return found


def write_chunk(name, kind, items, glossary, limit):
    for i, it in enumerate(items, 1):
        it["id"] = i
    payload = {"kind": kind, "items": items, "glossary": chunk_glossary([x["zh"] for x in items], glossary, limit)}
    (OUT / name).write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def make_names(parts):
    done = already_done()
    rows = [r for r in read_tsv(ROOT / "out/glossary_new.tsv") if unesc(r["zh"]) not in done]
    OUT.mkdir(exist_ok=True)
    glossary = load_glossary()
    size = (len(rows) + parts - 1) // parts
    first = len(list(OUT.glob("names_*.json"))) + 1
    for n, start in enumerate(range(0, len(rows), size), first):
        items = [{"zh": unesc(r["zh"]), "context": r["kinds"]} for r in rows[start:start + size]]
        write_chunk(f"names_{n:02d}.json", "names", items, glossary, 400)
        print(f"names_{n:02d}.json: {len(items)}개")


def make_content(data_root, max_chars):
    done = already_done()
    todo = {}
    for r in read_tsv(ROOT / "out/untranslated.tsv"):
        zh = unesc(r["zh"])
        if zh not in done and HAN.search(zh):
            todo[zh] = r["locations"]

    # 1) 스토리: 파일 순서대로, 직전 화자 포함
    groups = defaultdict(list)
    placed = set()
    story_dir = Path(data_root) / "cn/gamedata/story"
    for f in sorted(story_dir.rglob("*.txt")):
        if f.name in NON_SCRIPT_FILES:
            continue
        rel = f.relative_to(story_dir).as_posix()
        group = "story/" + "/".join(rel.split("/")[:2])
        speaker = ""
        for _, texts in story_tokens(f.read_text(encoding="utf-8-sig")):
            for kind, t in texts:
                if kind == "name":
                    speaker = t
                    continue
                if t in todo and t not in placed:
                    groups[group].append({"zh": t, "speaker": speaker, "file": rel})
                    placed.add(t)
    # 2) 데이터 표 등: 첫 위치별
    for zh, locs in todo.items():
        if zh not in placed:
            first = locs.split(",")[0]
            groups[first if first.startswith("excel/") else "misc"].append({"zh": zh, "file": first})
            placed.add(zh)

    # 3) 묶음으로 자르기 (최근 이벤트 스토리부터)
    OUT.mkdir(exist_ok=True)
    glossary = load_glossary()
    order = sorted(groups, key=lambda g: (not g.startswith("story/activities"), g))
    chunks, cur, cur_chars = [], [], 0
    for group in order:
        for item in groups[group]:
            n = len(item["zh"])
            if cur and cur_chars + n > max_chars:
                chunks.append(cur)
                cur, cur_chars = [], 0
            cur.append(item)
            cur_chars += n
    if cur:
        chunks.append(cur)
    start = len(list(OUT.glob("content_*.json"))) + 1
    for n, items in enumerate(chunks, start):
        write_chunk(f"content_{n:03d}.json", "content", items, glossary, 250)
    total = sum(len(x["zh"]) for c in chunks for x in c)
    print(f"묶음 {len(chunks)}개 (content_{start:03d}~), 문장 {sum(len(c) for c in chunks):,}개, {total:,}자")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["names", "content"])
    ap.add_argument("data_root")
    ap.add_argument("--chars", type=int, default=30000)
    ap.add_argument("--parts", type=int, default=2)
    args = ap.parse_args()
    if args.mode == "names":
        make_names(args.parts)
    else:
        make_content(args.data_root, args.chars)


if __name__ == "__main__":
    main()
