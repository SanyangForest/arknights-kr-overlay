"""직접 번역(extra/claude_*.tsv)에서 공식 용어와 어긋난 후보를 찾는다 (읽기만 함).

1) 괄호 용어: 원문의 <…>/【…】와 번역의 <…>/[…]를 순서대로 짝지어(개수·종류가 같은 줄만),
   원문 용어의 공식 번역(out/dict_zh_ko.tsv에서 출처가 i18n/excel/story/bracket인 것)과 다르면 후보.
2) 일관된 공식 용어: out/glossary.tsv 용어 중 공식 번역이 있고, 그 용어가 든 공식 문장의 --min-rate(기본 60%) 이상이
   그 번역을 쓰는 것. 우리 번역에 그 번역이 없는 줄이 있으면 후보 (띄어쓰기는 무시).
   '우리 표기'는 어긋난 줄들에 공통으로 많이 나오고 다른 데선 드문 낱말로 짐작한 것. 기본으로는 그런 낱말이 있고,
   그 낱말을 공식 문장(같은 용어가 든 것)이 --max-alt(기본 10%) 미만으로만 쓰는 용어만 보인다
   (엄마/어머니처럼 공식도 섞어 쓰는 말, 문맥 따라 풀어 쓴 말은 빼려고). --all이면 모두.
3) 한섭 헤드헌팅(배너) 이름 중 사전에 없는 것. 배너 ID가 서버마다 달라 build_dict가 짝짓지 못한다.
   여는 순서와 뜻으로 중섭 이름을 찾아 extra/override.tsv에 넣는다 (한정 배너는 LMTGSID가 두 서버에서 같음).

출력 열: 원문, 공식 번역 (공식 문장 비율), 우리 표기, 줄 수(사전에 실제로 쓰이는 줄/전체), 예시 파일:줄.
공식 번역 뒤의 *는 공식 문장 속 괄호 짝(build_dict의 bracket)에서 나온 것이라 덜 확실하다는 뜻.
'사전에 쓰이는 줄'은 지난 build_dict 결과(out/dict_zh_ko.tsv)에서 그 원문의 번역이 직접 번역(claude)인 줄.
고칠 땐 공식 문장을 확인한 뒤 unify_names.py RULES에 넣는다 (규칙은 공식 사용과 자체 대조됨).

사용법: python term_check.py [--min-rate 0.6] [--min-official 3] [--min-lines 1] [--max-alt 0.1] [--all] [--top 80] [--tsv 결과.tsv]
"""

import argparse
import bisect
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from tsvio import esc, unesc

ROOT = Path(__file__).parent
OFFICIAL = {"i18n", "excel", "story"}
HAN = re.compile(r"[一-鿿]")
TAG = re.compile(r"<[@$/][^<>]{0,40}>|</?color[^<>]{0,20}>|</>|</?[ib]>")
ZH_BR = re.compile(r"<([^<>]{1,30})>|【([^【】]{1,30})】")
KO_BR = re.compile(r"<([^<>]{1,30})>|\[([^\[\]]{1,30})\]")
QUOTES = "“”‘’「」『』'\" "
TOKEN = re.compile(r"[가-힣A-Za-z0-9][가-힣A-Za-z0-9\-·]*")
PARTICLE_END = re.compile(r"(으로|에서|에게|까지|부터|처럼|보다|이랑|이나|이라|이야|이에요|예요|입니다|이었|였|들|은|는|이|가|을|를|과|와|의|도|로|에|랑|만|야|여)$")


def read_rows(path):
    with open(path, encoding="utf-8", newline="") as f:
        lines = f.read().replace("\r\n", "\n").split("\n")
    for n, line in enumerate(lines[1:], 2):
        cols = line.split("\t")
        if len(cols) >= 2:
            yield n, unesc(cols[0]), unesc(cols[1])


def load_dict():
    """원문 → (번역, 출처 집합)."""
    out = {}
    with open(ROOT / "out/dict_zh_ko.tsv", encoding="utf-8", newline="") as f:
        next(f)
        for line in f:
            c = line.rstrip("\n").split("\t")
            if len(c) >= 4:
                out[unesc(c[0])] = (unesc(c[1]), set(c[3].split(",")))
    return out


def norm(s):
    """비교용: 띄어쓰기와 따옴표를 뺀다."""
    return re.sub(r"[\s'\"“”‘’「」『』]+", "", s)


def clean_term_ko(ko):
    return TAG.sub("", ko).strip().rstrip(".!?").strip()


def brackets(s, pattern):
    plain = TAG.sub("", s)
    return [(i, g.strip(QUOTES)) for m in pattern.finditer(plain) for i, g in enumerate(m.groups()) if g]


def guess_ours(kos, official_ko, corpus_df, n_corpus):
    """어긋난 줄 2개 이상·절반 이상에 나오고, 직접 번역 전체에서보다 20배 넘게 잦은 낱말 (조사를 뗀 것). 없으면 None."""
    df = Counter()
    for ko in kos:
        df.update({PARTICLE_END.sub("", t) for t in TOKEN.findall(ko)} - {""})
    best, score = None, 0.0
    off = norm(official_ko)
    for t, n in df.items():
        if n < max(2, len(kos) * 0.5) or len(t) < 2 or t in off:
            continue
        lift = (n / len(kos)) / ((1 + corpus_df.get(t, 0)) / n_corpus)
        if lift >= 20 and lift * n > score:
            best, score = t, lift * n
    return best


# 짝을 확인했지만 사전에 넣지 않는 한섭 배너: 万象伶仃은 통합 전략에도 있고 그쪽 공식 번역(외로운 만상)이 따로 있음
BANNER_SKIP = {"만상고독"}


def unused_banners(d):
    """한섭 gacha_table의 배너 이름 가운데 사전 번역으로 한 번도 안 쓰인 것 [(여는 날, 이름)]."""
    path = ROOT / "data/gamedata/kr/gamedata/excel/gacha_table.json"
    if not path.exists():
        return []
    used = {ko for ko, _ in d.values()} | BANNER_SKIP
    first = {}
    for p in json.loads(path.read_text(encoding="utf-8"))["gachaPoolClient"]:
        first.setdefault(p["gachaPoolName"], p["openTime"])
    return sorted((time.strftime("%Y-%m-%d", time.localtime(t)), ko) for ko, t in first.items() if ko not in used)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--min-rate", type=float, default=0.6, help="공식 문장 중 공식 번역을 쓰는 비율 하한")
    ap.add_argument("--min-official", type=int, default=3, help="용어가 든 공식 문장 수 하한")
    ap.add_argument("--min-lines", type=int, default=1, help="어긋난 우리 줄 수 하한")
    ap.add_argument("--max-alt", type=float, default=0.1, help="우리 표기를 공식 문장이 쓰는 비율 상한")
    ap.add_argument("--all", action="store_true", help="우리 표기를 짐작 못 한 것, 공식도 섞어 쓰는 것까지 모두")
    ap.add_argument("--top", type=int, default=80, help="화면에 보일 줄 수 (각 표)")
    ap.add_argument("--tsv", help="전체 결과를 이 TSV 파일로도 씀")
    a = ap.parse_args()

    d = load_dict()
    official_rows = [(zh, ko) for zh, (ko, src) in d.items() if src & OFFICIAL]
    ours = []  # (파일, 줄, zh, ko, 사전에 쓰임)
    for p in sorted((ROOT / "extra").glob("claude_*.tsv")):
        for n, zh, ko in read_rows(p):
            src = d.get(zh, (None, {"claude"}))[1]
            ours.append((p.name, n, zh, ko, src == {"claude"}))
    print(f"공식 문장 {len(official_rows):,}개, 직접 번역 {len(ours):,}줄")

    def off_term(z, bracket_ok=False):
        e = d.get(z)
        if e and e[1] & (OFFICIAL | ({"bracket"} if bracket_ok else set())):
            k = clean_term_ko(e[0])
            if k and not HAN.search(k):
                return k + ("" if e[1] & OFFICIAL else "*")
        return None

    # 1) 괄호 용어
    br = defaultdict(list)  # (zh, 공식, 우리) → [(파일, 줄, 쓰임)]
    for fn, n, zh, ko, eff in ours:
        zs, ks = brackets(zh, ZH_BR), brackets(ko, KO_BR)
        if not zs or len(zs) != len(ks) or [i for i, _ in zs] != [i for i, _ in ks]:
            continue
        for (_, z), (_, k) in zip(zs, ks):
            if not HAN.search(z):
                continue
            o = off_term(z, bracket_ok=True)
            if o and norm(o.rstrip("*")) != norm(k):
                br[(z, o, k)].append((fn, n, eff))

    # 2) 일관된 공식 용어
    terms = {}
    with open(ROOT / "out/glossary.tsv", encoding="utf-8", newline="") as f:
        next(f)
        for line in f:
            c = line.rstrip("\n").split("\t")
            z = unesc(c[0])
            if 2 <= len(z) <= 12 and HAN.search(z) and not re.search(r"[<>{}\n]", z):
                o = off_term(z)
                if o and len(o) <= 25:
                    terms[z] = o
    maxlen = max(map(len, terms))
    hits, misses = Counter(), defaultdict(list)
    for fn, n, zh, ko, eff in ours:
        found = []
        i = 0
        while i < len(zh):  # 긴 용어 우선, 겹치면 앞의 긴 것만
            for L in range(min(maxlen, len(zh) - i), 1, -1):
                if zh[i:i + L] in terms:
                    found.append(zh[i:i + L])
                    i += L
                    break
            else:
                i += 1
        kn = norm(ko)
        for t in set(found):
            if norm(terms[t]) in kn:
                hits[t] += 1
            else:
                misses[t].append((fn, n, eff, ko))
    cands = [t for t, m in misses.items() if len(m) >= a.min_lines]
    blob = "\0".join(z for z, _ in official_rows)
    starts = []
    pos = 0
    for z, _ in official_rows:
        starts.append(pos)
        pos += len(z) + 1
    rate = {}
    rows_of = {}
    for t in cands:
        rows = set()
        i = blob.find(t)
        while i >= 0:
            rows.add(bisect.bisect_right(starts, i) - 1)
            i = blob.find(t, i + 1)
        rows = [r for r in rows if official_rows[r][0] != t]  # 용어 자체 항목은 빼고 문장만
        if len(rows) < a.min_official:
            continue
        o = norm(terms[t])
        ok = sum(1 for r in rows if o in norm(official_rows[r][1]))
        if ok / len(rows) >= a.min_rate:
            rate[t] = (ok, len(rows))
            rows_of[t] = rows

    corpus_df = Counter()
    for _, _, _, ko, _ in ours:
        corpus_df.update({PARTICLE_END.sub("", t) for t in TOKEN.findall(ko)})
    table2 = []
    dropped = 0
    for t, (ok, n_off) in rate.items():
        m = misses[t]
        eff = sum(1 for x in m if x[2])
        guess = guess_ours([x[3] for x in m], terms[t], corpus_df, len(ours))
        alt = sum(1 for r in rows_of[t] if guess and guess in official_rows[r][1]) / n_off
        if not a.all and (not guess or alt >= a.max_alt):
            dropped += 1
            continue
        sample = next((x for x in m if x[2]), m[0])
        shown = f"{guess} (공식 {alt:.0%})" if guess else "?"
        table2.append((t, terms[t], ok, n_off, shown, eff, len(m), hits[t], f"{sample[0]}:{sample[1]}"))
    table2.sort(key=lambda r: (r[2] / r[3] < 0.85, -r[5], -r[6]))  # 공식이 85% 넘게 일관된 용어 먼저
    table1 = sorted(((z, o, k, sum(1 for x in v if x[2]), len(v), f"{v[0][0]}:{v[0][1]}") for (z, o, k), v in br.items()),
                    key=lambda r: (-r[3], -r[4]))

    print(f"\n[1] 괄호 용어가 공식 번역과 다름: {len(table1)}쌍, 사전에 쓰이는 줄 {sum(r[3] for r in table1)}")
    print("원문\t공식\t우리\t줄(쓰임/전체)\t예시")
    for z, o, k, eff, tot, ex in table1[:a.top]:
        print(f"{z}\t{o}\t{k}\t{eff}/{tot}\t{ex}")
    print(f"\n[2] 공식 일관 용어(≥{a.min_rate:.0%})를 안 쓴 줄: 용어 {len(table2)}개, 사전에 쓰이는 줄 {sum(r[5] for r in table2)}"
          f" (같은 줄이 여러 용어에 걸릴 수 있음)"
          + ("" if a.all else f". 공식도 섞어 쓰거나 우리 표기를 짐작 못 한 {dropped}개는 뺌 (--all로 보기)"))
    print("원문\t공식 (비율)\t우리 표기(추정)\t줄(쓰임/전체, 맞게 쓴 줄)\t예시")
    for t, o, ok, n_off, guess, eff, tot, hit, ex in table2[:a.top]:
        print(f"{t}\t{o} ({ok}/{n_off} {ok / n_off:.0%})\t{guess}\t{eff}/{tot}, 맞음 {hit}\t{ex}")
    missed = unused_banners(d)
    print(f"\n[3] 한섭 헤드헌팅 이름 중 사전에 없는 것: {len(missed)}개 (서버마다 ID가 달라 자동으로 짝지어지지 않음 → extra/override.tsv에 추가)")
    for opened, ko in missed:
        print(f"{opened}\t{ko}")
    if a.tsv:
        with open(a.tsv, "w", encoding="utf-8", newline="") as f:
            f.write("kind\tzh\tofficial\tofficial_rate\tours\teffective\tlines\tok_lines\tsample\n")
            for z, o, k, eff, tot, ex in table1:
                f.write(f"bracket\t{esc(z)}\t{esc(o)}\t\t{esc(k)}\t{eff}\t{tot}\t\t{ex}\n")
            for t, o, ok, n_off, guess, eff, tot, hit, ex in table2:
                f.write(f"term\t{esc(t)}\t{esc(o)}\t{ok}/{n_off}\t{esc(guess)}\t{eff}\t{tot}\t{hit}\t{ex}\n")
        print(f"\n전체 결과: {a.tsv}")


if __name__ == "__main__":
    main()
