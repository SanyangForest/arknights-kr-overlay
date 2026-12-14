"""스토리 대본 색인: 중국 서버 스토리 파일을 대사 순서대로 펼쳐 한국어와 함께 out/story.db(SQLite)에 넣는다.

오버레이의 스토리 따라가기(overlay/story.py)가 쓴다. 화면 대사 한두 줄로 어느 스토리의 몇 번째 대사인지 찾은 뒤,
다음 대사들은 이 순서대로 공식 한국어 대본에서 꺼내 보여 준다 (줄바꿈·글자 하나씩 나오기·OCR 오독에 흔들리지 않음).

  units(file, idx, grp, kind, name, name_ko, norm, ko)
    idx  : 파일 안에서 화면에 나오는 글의 순서 (선택지는 하나씩 따로, 같은 grp)
    kind : dialog(화자 있는 대사) / narration / subtitle / sticker / decision / multiline / ...
    norm : 중국어를 story.core로 바꾼 것 (normalize + 앞뒤 문장부호 뗌, 찾기용 색인)
    ko   : 한국어 (한국 서버 파일과 같은 자리 → 없으면 사전 out/dict_zh_ko.json)
  files(id, path, code, title, title_ko, tag, tag_ko)  : 스토리 다시보기 표(story_review_table)의 이름

파일 id는 판이 바뀌어도 그대로 둔다: 지난번 결과(<out>/story.db, 없으면 마지막으로 올린 tmp/published/pc-*.db)의
path → id를 다시 쓰고, 새 파일만 지난번 가장 큰 id 뒤에 경로 순서로 붙인다. 예전처럼 정렬 순서로 번호를 매기면
파일 하나가 늘 때마다 뒤 파일 id가 모두 밀려 units(기본 키 file, idx)가 통째로 바뀌고, PC 사전 패치가 수십 MB가 된다.
id는 띄엄띄엄일 수 있다 (읽는 쪽 overlay/story.py는 id를 키로만 씀).

사용법: python build_story.py <ArknightsGamedata 경로> [--out out] [--ids-from 지난번.db]
  --ids-from: path → id를 가져올 SQLite (files 표가 있는 story.db 또는 pc.db). 주지 않으면 위의 기본 순서
"""

import argparse
import difflib
import json
import sqlite3
import sys
import time
from pathlib import Path

from build_dict import NON_SCRIPT_FILES, needs_translation, story_tokens

sys.path.insert(0, str(Path(__file__).resolve().parent / "overlay"))
from matcher import TAG  # noqa: E402
from story import core  # noqa: E402

ROOT = Path(__file__).resolve().parent
PUBLISHED = ROOT / "tmp" / "published"   # publish_update.py가 지난번에 올린 pc-<판>.db를 남겨 두는 곳


def previous_ids(path):
    """SQLite(story.db 또는 pc.db)의 files 표 path → id. 없거나 읽지 못하면 None."""
    path = Path(path)
    if not path.is_file():
        return None
    try:
        db = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            return dict(db.execute("SELECT path, id FROM files"))
        finally:
            db.close()
    except sqlite3.Error as e:
        print(f"경고: {path}에서 파일 id를 읽지 못함 ({e})", flush=True)
        return None


def id_sources(out, ids_from=None):
    """파일 id를 이어받을 곳 후보 (앞의 것부터): --ids-from, 지난번 결과, 마지막으로 올린 PC 묶음.
    올린 PC 묶음은 기본 출력(out/)일 때만 본다 (다른 곳에 시험 삼아 만들 때 섞이지 않게)."""
    if ids_from:
        return [Path(ids_from)]
    srcs = [Path(out) / "story.db"]
    if Path(out).resolve() == (ROOT / "out").resolve():
        srcs += sorted(PUBLISHED.glob("pc-*.db"), key=lambda p: p.name)[-1:]  # pc-<yyyyMMddHHmm>.db: 이름 순 = 판 순
    return srcs


class FileIds:
    """스토리 파일 path → id. 지난번 id는 그대로, 새 path는 지난번 가장 큰 id 뒤로 (불린 순서대로)."""

    def __init__(self, prev=None):
        self.ids = dict(prev or {})
        self.prev = set(self.ids)
        self.next = max(self.ids.values(), default=0) + 1

    def get(self, path):
        if path not in self.ids:
            self.ids[path], self.next = self.next, self.next + 1
        return self.ids[path]


def review_titles(root, dict_ko=None):
    """스토리 파일 경로 → (코드, 중국어 제목, 한국어 제목, 태그, 한국어 태그).
    한국 서버에 아직 없는 스토리(CN 전용)는 이벤트 이름·스토리 이름·태그를 사전(dict_ko)으로 옮긴다.
    12-13까지는 비워 둬서 CN 전용 126편이 한국어 제목 없이 나갔다 (그 이름들은 이미 사전에 모두 있었음)."""
    dict_ko = dict_ko or {}
    def load(region):
        p = root / region / "gamedata/excel/story_review_table.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    cn, kr = load("cn"), load("kr")
    kr_info = {u["storyId"]: (g, u) for g, v in kr.items() for u in v.get("infoUnlockDatas", [])}
    out = {}
    for gid, v in cn.items():
        for u in v.get("infoUnlockDatas", []):
            if not u.get("storyTxt"):
                continue
            kg, ku = kr_info.get(u["storyId"], (None, {}))
            title = f"{v.get('name') or ''} {u.get('storyName') or ''}".strip()
            if ku:
                title_ko = f"{(kr.get(kg) or {}).get('name') or ''} {ku.get('storyName') or ''}".strip()
                tag_ko = ku.get("avgTag") or ""
            else:
                parts = [dict_ko.get(x) for x in (v.get("name") or "", u.get("storyName") or "") if x]
                title_ko = " ".join(parts) if parts and all(parts) else ""
                tag_ko = dict_ko.get(u.get("avgTag") or "", "")
            out[u["storyTxt"]] = (u.get("storyCode") or "", title, title_ko, u.get("avgTag") or "", tag_ko)
    return out


def units_of(zh_tok, ko_tok, dict_ko):
    """CN 파일 토큰을 화면 글 단위로 펼친다. 한국어는 같은 자리의 KR 토큰, 없으면 사전."""
    pair = {}
    if ko_tok is not None:
        sm = difflib.SequenceMatcher(None, [t[0] for t in zh_tok], [t[0] for t in ko_tok], autojunk=False)
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op == "equal":
                for i, j in zip(range(i1, i2), range(j1, j2)):
                    pair[i] = ko_tok[j][1]
    out = []
    grp = 0
    for i, (kind_key, texts) in enumerate(zh_tok):
        if not texts:
            continue
        kind = kind_key.split(":")[1] if kind_key.startswith("TEXT:") else kind_key
        kt = pair.get(i)
        if kt is not None and len(kt) != len(texts):
            kt = None
        name = name_ko = ""
        for j, (field, z) in enumerate(texts):
            if field == "name" and kind in ("dialog", "multiline"):
                name, name_ko = z, (kt[j][1] if kt else dict_ko.get(z, ""))
        grp += 1
        for j, (field, z) in enumerate(texts):
            if field == "name" and kind in ("dialog", "multiline"):
                continue
            if not needs_translation(z):
                continue
            ko = kt[j][1] if kt else dict_ko.get(z, "")
            if not ko:
                ko = dict_ko.get(z.strip(), "")
            out.append((grp, kind, name, name_ko, z, ko))
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--out", default="out")
    ap.add_argument("--ids-from", default=None)
    a = ap.parse_args()
    root, out = Path(a.root), Path(a.out)
    t0 = time.time()
    prev, src = None, None
    for src in id_sources(out, a.ids_from):
        prev = previous_ids(src)
        if prev is not None:
            break
    if prev is None:
        print("경고: 지난번 파일 id가 없어 1부터 새로 매김 (다음 PC 사전 패치가 커짐)", flush=True)
    ids = FileIds(prev)
    dict_ko = json.loads((out / "dict_zh_ko.json").read_text(encoding="utf-8"))
    titles = review_titles(root, dict_ko)
    tmp = out / "story.db.tmp"
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    db.executescript("""
        CREATE TABLE files(id INTEGER PRIMARY KEY, path TEXT, code TEXT, title TEXT, title_ko TEXT, tag TEXT, tag_ko TEXT);
        CREATE TABLE units(file INTEGER, idx INTEGER, grp INTEGER, kind TEXT, name TEXT, name_ko TEXT, norm TEXT, ko TEXT,
                           PRIMARY KEY(file, idx)) WITHOUT ROWID;
    """)
    cn_dir, kr_dir = root / "cn/gamedata/story", root / "kr/gamedata/story"
    n_files = n_units = n_missing = 0
    used = []
    for cn_file in sorted(cn_dir.rglob("*.txt")):
        rel = cn_file.relative_to(cn_dir).as_posix()
        if cn_file.name in NON_SCRIPT_FILES or rel.startswith("[uc]info/"):
            continue
        kr_file = kr_dir / rel
        zh_tok = story_tokens(cn_file.read_text(encoding="utf-8-sig"))
        ko_tok = story_tokens(kr_file.read_text(encoding="utf-8-sig")) if kr_file.exists() else None
        rows = []
        for idx, (grp, kind, name, name_ko, z, ko) in enumerate(units_of(zh_tok, ko_tok, dict_ko)):
            norm = core(z)
            if not norm:
                continue
            n_missing += not ko
            rows.append((idx, grp, kind, core(name), TAG.sub("", name_ko), norm, ko))
        if not rows:
            continue
        key = rel[:-4]
        fid = ids.get(key)
        used.append(key)
        rows = [(fid, *r) for r in rows]
        code, title, title_ko, tag, tag_ko = titles.get(key, ("", "", "", "", ""))
        db.execute("INSERT INTO files VALUES (?,?,?,?,?,?,?)", (fid, key, code, title, title_ko, tag, tag_ko))
        db.executemany("INSERT INTO units VALUES (?,?,?,?,?,?,?,?)", rows)
        n_files += 1
        n_units += len(rows)
    db.execute("CREATE INDEX units_norm ON units(norm)")
    db.commit()
    db.execute("VACUUM")
    db.close()
    final = out / "story.db"
    try:
        tmp.replace(final)
    except PermissionError:
        # 켜 둔 오버레이(개발판)가 out/story.db를 열고 있으면 윈도우에서 바꿀 수 없다. 예전에는 여기서 오류로 끝나
        # story.db.tmp만 남았음 (12-12). 새 색인은 그대로 두고 할 일을 알린다
        print(f"{final}을 오버레이가 쓰는 중이라 바꾸지 못함: 오버레이를 끈 뒤 {tmp.name}을 {final.name}으로 바꾸거나 "
              f"이 스크립트를 다시 돌리세요", flush=True)
        sys.exit(2)
    new = [k for k in used if k not in ids.prev]
    gone = len(ids.prev - set(used))
    print(f"파일 id: 지난번 것 {len(used) - len(new)}개 그대로, 새로 {len(new)}개, 빠진 파일 {gone}개"
          + (f" (이어받은 곳 {src})" if prev is not None else ""), flush=True)
    print(f"스토리 {n_files}개 파일, 글 {n_units:,}줄 (한국어 없음 {n_missing:,}) → {final} "
          f"{final.stat().st_size / 1e6:.0f}MB, {time.time() - t0:.0f}초")


if __name__ == "__main__":
    main()
