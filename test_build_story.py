"""build_story.py 파일 id 시험: 파일이 늘거나 빠져도 지난번 파일의 id가 그대로인지 (가짜 스토리 몇 개로, 인터넷·out/ 안 씀).

  python test_build_story.py              id 이어받기 + overlay/story.py가 띄엄띄엄인 id로도 위치를 잡는지
  python test_build_story.py --published  tmp/published의 두 PC 묶음으로 패치 크기 비교 (예전 번호 vs 고정 id, 몇 분 걸림)
      [--old tmp/published/pc-202611162117.db] [--new tmp/published/pc-202612032129.db]

--published: 새 묶음의 files·units를 build_story.FileIds(옛 묶음의 path → id)로 다시 번호 매긴 사본을 만들어,
옛 묶음과의 패치(mobile/make_patch.py)를 예전 번호 그대로인 패치와 크기·바뀐 줄 수·적용 시간을 비교한다.
사본은 임시 폴더에만 만들고 tmp/published·out/은 읽기만 한다.
"""

import gzip
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "overlay"))
sys.path.insert(0, str(ROOT / "mobile"))

import build_story  # noqa: E402

PY = sys.executable

# 대사 (KR은 같은 자리에 한국어). 파일마다 다른 대사여야 스토리 위치를 그 파일로 잡는다
LINES = {
    "a/level_01": ["欢迎回来，博士，今天的天气很好。", "我们先去看看罗德岛的仓库吧。"],
    "a/level_02": ["这次行动的目标是切城附近的废墟。", "请注意整合运动的动向。"],
    "a/level_03": ["感染者的问题还没有得到解决。", "我们必须继续前进。"],
    "a/level_04": ["凯尔希医生正在等你的报告。", "报告请尽快提交。"],
    "b/level_01": ["龙门近卫局的人已经到了。", "他们想和你谈谈。"],
    "c/x": ["阿米娅正在训练室里练习源石技艺。", "她看起来很认真。"],
    "d/y": ["炎国的使者带来了一封很长的信件。", "信上写着很多奇怪的事情。"],
}


def write_story(root, key, region="cn"):
    p = root / region / "gamedata" / "story" / f"{key}.txt"
    p.parent.mkdir(parents=True, exist_ok=True)
    zh = LINES[key]
    if region == "cn":
        text = f'[Dialog]\n[name="阿米娅"]{zh[0]}\n{zh[1]}\n'
    else:
        text = f'[Dialog]\n[name="아미야"]{key} 한국어 첫 줄\n{key} 한국어 둘째 줄\n'
    p.write_text(text, encoding="utf-8")


def add(root, *keys):
    for k in keys:
        write_story(root, k, "cn")
        write_story(root, k, "kr")


def remove(root, key):
    for region in ("cn", "kr"):
        (root / region / "gamedata" / "story" / f"{key}.txt").unlink()


def build(root, out, *extra):
    r = subprocess.run([PY, str(ROOT / "build_story.py"), str(root), "--out", str(out), *extra], cwd=ROOT,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def ids(db):
    c = sqlite3.connect(db)
    try:
        return dict(c.execute("SELECT path, id FROM files"))
    finally:
        c.close()


def units(db):
    c = sqlite3.connect(db)
    try:
        return set(c.execute("SELECT f.path, u.idx, u.norm, u.ko FROM units u JOIN files f ON f.id = u.file"))
    finally:
        c.close()


def unit_keys(db):
    c = sqlite3.connect(db)
    try:
        return set(c.execute("SELECT file, idx, norm FROM units"))
    finally:
        c.close()


def test_stable_ids():
    with tempfile.TemporaryDirectory(prefix="akkr_story_test_") as td:
        td = Path(td)
        root, out = td / "gamedata", td / "out"
        out.mkdir()
        (out / "dict_zh_ko.json").write_text("{}", encoding="utf-8")
        add(root, "a/level_02", "a/level_04", "b/level_01")
        # 대본이 아닌 파일과 [uc]info 요약은 빠짐
        (root / "cn/gamedata/story/avg_segment_report.txt").write_text("统计报告的内容不是剧本。", encoding="utf-8")
        (root / "cn/gamedata/story/[uc]info/x.txt").parent.mkdir(parents=True)
        (root / "cn/gamedata/story/[uc]info/x.txt").write_text("这是一个故事的简介内容。", encoding="utf-8")

        # 1) 처음: 지난번 것이 없으면 1부터 경로 순서
        log = build(root, out)
        first = ids(out / "story.db")
        assert first == {"a/level_02": 1, "a/level_04": 2, "b/level_01": 3}, first
        assert "1부터 새로 매김" in log, log
        u1 = unit_keys(out / "story.db")

        # 2) 앞쪽에 파일이 늘어도 지난번 id 그대로, 새 파일은 가장 큰 id 뒤로 (경로 순서)
        add(root, "a/level_01", "a/level_03", "c/x")
        log = build(root, out)
        second = ids(out / "story.db")
        assert {k: second[k] for k in first} == first, second
        assert {k: second[k] for k in ("a/level_01", "a/level_03", "c/x")} == {"a/level_01": 4, "a/level_03": 5, "c/x": 6}, second
        assert "지난번 것 3개 그대로, 새로 3개" in log, log
        # 옛 파일의 units 줄(기본 키 file, idx)이 하나도 바뀌지 않음 → 패치에는 새 파일 줄만
        u2 = unit_keys(out / "story.db")
        assert u1 <= u2, "옛 파일의 units 줄이 바뀜"
        assert {f for f, _, _ in u2 - u1} == {4, 5, 6}

        # 3) 파일이 빠져도 나머지 id 그대로, 새 파일은 지난번 가장 큰 id 뒤로
        remove(root, "a/level_04")
        add(root, "d/y")
        log = build(root, out)
        third = ids(out / "story.db")
        expect = {k: v for k, v in second.items() if k != "a/level_04"} | {"d/y": 7}
        assert third == expect, third
        assert "빠진 파일 1개" in log, log

        # 4) 새 출력 폴더라도 --ids-from(story.db 또는 pc.db)로 이어받음
        out2 = td / "out2"
        out2.mkdir()
        shutil.copyfile(out / "dict_zh_ko.json", out2 / "dict_zh_ko.json")
        build(root, out2, "--ids-from", str(out / "story.db"))
        assert ids(out2 / "story.db") == third
        assert units(out2 / "story.db") == units(out / "story.db")

        # 5) 읽는 쪽: overlay/story.py는 띄엄띄엄인 id(2가 빠짐, 7)로도 위치를 잡고 다음 대사를 꺼냄
        from story import Story
        s = Story(out / "story.db")
        got = s.observe({0: LINES["d/y"][0]}, story_ui=True)
        assert s.file == 7 and s.info[0] == "d/y", (s.file, s.info)
        assert got[0]["ko"] == "d/y 한국어 첫 줄", got
        got = s.observe({0: LINES["d/y"][1]}, story_ui=True)
        assert got[0]["unit"] == (7, 1) and got[0]["ko"] == "d/y 한국어 둘째 줄", got
        s.db.close()
    print("test_stable_ids: OK")


# ---------------------------------------------------------------- 올린 PC 묶음으로 패치 크기 비교

def remap(src, dst, old_ids):
    """src(pc.db)의 사본 dst에서 files.id·units.file을 FileIds(old_ids)로 다시 매긴다 (표 구조·다른 표는 그대로)."""
    shutil.copyfile(src, dst)
    c = sqlite3.connect(dst, isolation_level=None)
    try:
        sql = dict(c.execute("SELECT name, sql FROM sqlite_master WHERE name IN ('files', 'units', 'units_norm')"))
        fids = build_story.FileIds(old_ids)
        cur = dict(c.execute("SELECT path, id FROM files"))
        mapping = [(cur[p], fids.get(p)) for p in sorted(cur)]  # build_story처럼 경로 순서로 새 id
        c.execute("BEGIN")
        c.execute("CREATE TEMP TABLE m (old INTEGER PRIMARY KEY, new INTEGER)")
        c.executemany("INSERT INTO m VALUES (?, ?)", mapping)
        c.execute("ALTER TABLE files RENAME TO files_old")
        c.execute("ALTER TABLE units RENAME TO units_old")
        c.execute(sql["files"])
        c.execute(sql["units"])
        c.execute("INSERT INTO files SELECT m.new, path, code, title, title_ko, tag, tag_ko "
                  "FROM files_old JOIN m ON m.old = files_old.id ORDER BY 1")
        c.execute("INSERT INTO units SELECT m.new, idx, grp, kind, name, name_ko, norm, ko "
                  "FROM units_old JOIN m ON m.old = units_old.file ORDER BY 1, 2")
        c.execute("DROP TABLE units_old")
        c.execute("DROP TABLE files_old")
        c.execute(sql["units_norm"])
        c.execute("COMMIT")
        c.execute("VACUUM")
        return {p: n for (p, _), (_, n) in zip(sorted(cur.items()), mapping)}
    finally:
        c.close()


def patch_size(old, new, work, name):
    import make_patch
    raw, gzp = work / f"{name}.db", work / f"{name}.db.gz"
    t = time.time()
    stats = make_patch.make_patch(old, new, raw)
    make_patch.gz(raw, gzp)
    made = time.time() - t
    # 적용해 보고 new와 같은지 (publish_update.py와 같은 확인) + 적용 시간
    check = work / f"{name}_check.db"
    shutil.copyfile(old, check)
    t = time.time()
    make_patch.apply_patch(check, raw)
    applied = time.time() - t
    diffs = make_patch.same_db(check, new)
    assert not diffs, diffs
    check.unlink()
    changed = {k: v for k, v in stats.items() if k != "content_changed" and v != (0, 0)}
    return {"gz": gzp.stat().st_size, "raw": raw.stat().st_size, "changed": changed, "make_s": made, "apply_s": applied}


def test_published(old, new):
    old, new = Path(old), Path(new)
    for p in (old, new):
        assert p.exists(), f"{p} 없음"
    with tempfile.TemporaryDirectory(prefix="akkr_story_pub_", dir=ROOT / "tmp") as td:
        work = Path(td)
        old_ids = build_story.previous_ids(old)
        new_ids = build_story.previous_ids(new)
        moved = sum(1 for p in old_ids if p in new_ids and new_ids[p] != old_ids[p])
        print(f"예전 번호: 옛 묶음 파일 {len(old_ids)}개 중 id가 바뀐 것 {moved}개, 새 파일 {len(new_ids.keys() - old_ids.keys())}개")
        before = patch_size(old, new, work, "before")
        print(f"예전 번호 패치: {before['gz']:,} 바이트 (압축 전 {before['raw']:,}), 바뀐 표 {before['changed']}, "
              f"만들기 {before['make_s']:.0f}초, 적용 {before['apply_s']:.1f}초", flush=True)
        stable = work / "new_stable.db"
        got = remap(new, stable, old_ids)
        assert all(got[p] == old_ids[p] for p in old_ids if p in got), "옛 파일 id가 바뀜"
        # 다시 매긴 사본은 id 말고는 새 묶음과 같은 내용
        c = sqlite3.connect(":memory:")
        c.execute("ATTACH ? AS a", (str(new),))
        c.execute("ATTACH ? AS b", (str(stable),))
        q = "SELECT f.path, u.idx, u.grp, u.kind, u.name, u.name_ko, u.norm, u.ko FROM {s}.units u JOIN {s}.files f ON f.id = u.file"
        for x, y in (("a", "b"), ("b", "a")):
            n = c.execute(f"SELECT count(*) FROM ({q.format(s=x)} EXCEPT {q.format(s=y)})").fetchone()[0]
            assert n == 0, f"{x}에만 있는 units {n}줄"
        c.close()
        after = patch_size(old, stable, work, "after")
        print(f"고정 id 패치: {after['gz']:,} 바이트 (압축 전 {after['raw']:,}), 바뀐 표 {after['changed']}, "
              f"만들기 {after['make_s']:.0f}초, 적용 {after['apply_s']:.1f}초", flush=True)
        print(f"패치 크기 {before['gz'] / 1e6:.1f}MB → {after['gz'] / 1e6:.1f}MB ({after['gz'] / before['gz'] * 100:.0f}%)")
        with gzip.open(work / "after.db.gz") as g:
            g.read(16)  # 압축 파일이 멀쩡한지만
    print("test_published: OK")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if "--published" in sys.argv:
        a = sys.argv
        old = a[a.index("--old") + 1] if "--old" in a else ROOT / "tmp/published/pc-202611162117.db"
        new = a[a.index("--new") + 1] if "--new" in a else ROOT / "tmp/published/pc-202612032129.db"
        test_published(old, new)
    else:
        test_stable_ids()
