"""PC 자동 업데이트(updater.py)·앱 업데이트 스레드(overlay_app.pyw) 시험. 인터넷 없이 임시 폴더와 로컬 HTTP 서버로.

  python test_updater.py

가짜 pc.db 세 판(v1→v2→v3)과 그 사이 패치를 mobile/make_patch.py로 만들어 127.0.0.1 서버에 올리고,
  - 패치 길: 패치만 받음 / 패치 sha256이 다르거나 적용이 실패하면 전체로 / 패치가 전체의 절반보다 크면 처음부터 전체
    (전체 묶음이 옛 판일 때 그 뒤 패치는 어차피 받으므로 빼고 비교) / 전체까지 깨지면 예외 / 디스크 공간 부족
  - 게임이 켜져 있으면(defer) update.json만 보고 받지 않음, 받는 중에 켜지면 멈춤
  - apply_pending: 망가진 파일만 지우고, pc.db가 잠겨 있으면(WinError 5) 남겨 두었다가 풀리면 적용,
    앞 프로세스가 끝나기를 기다린 뒤 적용 (다시 켜기)
  - 앱 업데이트 스레드: 게임이 켜져 있으면 미루고 게임이 꺼진 뒤 받기, '업데이트 확인' 메뉴, 종료
진짜 out/·overlay/의 pc.db·설정·로그는 건드리지 않는다 (paths.USER·datastore.PCDB를 임시 폴더로 바꿈).
"""

import hashlib
import http.server
import importlib.machinery
import importlib.util
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "mobile"))

import datastore  # noqa: E402
import dbpatch  # noqa: E402
import make_patch  # noqa: E402
import paths  # noqa: E402
import updater  # noqa: E402

REAL_USER = Path(paths.USER).resolve()
TMP = Path(tempfile.mkdtemp(prefix="akkr_updater_test_"))
SRV, DATA, USER = TMP / "srv", TMP / "data", TMP / "user"
for d in (SRV, DATA, USER):
    d.mkdir()
# 진짜 파일 대신 임시 폴더 (아래 시험은 모두 이것만 씀)
paths.USER = USER
datastore.PCDB = DATA / "pc.db"
updater.PENDING = DATA / "pc.db.new"
assert Path(paths.USER).resolve() != REAL_USER

V1, V2, V3 = "202601010000", "202601020000", "202601030000"
REQUESTS = []


def make_db(path, version):
    """pc.db 비슷한 작은 SQLite (판마다 dict·units 일부가 다름)."""
    n = int(version[-6:-4])  # 01, 02, 03
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT) WITHOUT ROWID;
        CREATE TABLE dict (zh TEXT PRIMARY KEY, ko TEXT NOT NULL) WITHOUT ROWID;
        CREATE TABLE units(file INTEGER, idx INTEGER, norm TEXT, ko TEXT, PRIMARY KEY(file, idx)) WITHOUT ROWID;
    """)
    c.execute("INSERT INTO meta VALUES ('dict_version', ?)", (version,))
    # 판마다 같은 큰 몫 (전체 묶음이 패치보다 훨씬 크게: 실제 pc.db처럼)
    c.executemany("INSERT INTO dict VALUES (?, ?)", [(f"same{i}", hashlib.sha256(str(i).encode()).hexdigest() * 4)
                                                     for i in range(3000)])
    c.executemany("INSERT INTO dict VALUES (?, ?)", [(f"zh{i}", f"ko{i}" + ("*" * n if i % 5 == 0 else "")) for i in range(300 + n * 10)])
    c.executemany("INSERT INTO units VALUES (?, ?, ?, ?)", [(f, i, f"n{f}-{i}", f"k{f}-{i}-{n if f == n else 0}")
                                                            for f in range(1, 4 + n) for i in range(20)])
    c.commit()
    c.close()


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def setup_files():
    dbs = {}
    for v in (V1, V2, V3):
        dbs[v] = TMP / f"pc-{v}.db"
        make_db(dbs[v], v)
    for a, b in ((V1, V2), (V2, V3)):
        raw = TMP / f"p-{a}-{b}.db"
        make_patch.make_patch(dbs[a], dbs[b], raw)
        dbpatch.gz(raw, SRV / f"p-{a}-{b}.gz")
    # 적용하면 줄 수 확인에서 실패하는 패치 (sha256은 맞음)
    bad = TMP / "p-bad.db"
    shutil.copyfile(TMP / f"p-{V2}-{V3}.db", bad)
    c = sqlite3.connect(bad)
    c.execute("UPDATE patch_info SET v = '1' WHERE k = 'rows:dict'")
    c.commit()
    c.close()
    dbpatch.gz(bad, SRV / f"p-{V2}-{V3}-bad.gz")
    for v in (V2, V3):
        dbpatch.gz(dbs[v], SRV / f"full-{v}.gz")
    return dbs


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(SRV), **k)

    def log_message(self, *a):
        pass

    def do_GET(self):
        REQUESTS.append(self.path.lstrip("/"))
        super().do_GET()


SERVER = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=SERVER.serve_forever, daemon=True).start()
BASE_URL = f"http://127.0.0.1:{SERVER.server_address[1]}"
updater.UPDATE_URL = f"{BASE_URL}/update.json"


def entry(name, **over):
    p = SRV / name
    e = {"url": f"{BASE_URL}/{name}", "sha256": sha(p), "size": p.stat().st_size}
    e.update(over)
    return e


def manifest(patches, full, version=V3):
    (SRV / "update.json").write_text(json.dumps({"format": 1, "pc": {"version": version, "full": full, "patches": patches}}),
                                     encoding="utf-8")


def patch_entry(a, b, name=None, **over):
    return {"from": a, "to": b, **entry(name or f"p-{a}-{b}.gz", **over)}


def full_entry(v, **over):
    return entry(f"full-{v}.gz", version=v, db_size=(TMP / f"pc-{v}.db").stat().st_size, **over)


def start(base_version):
    """pc.db = 그 판, 받아 둔 것 없음, 요청 기록 비움."""
    updater.PENDING.unlink(missing_ok=True)
    datastore.PCDB.unlink(missing_ok=True)
    if base_version:
        shutil.copyfile(DBS[base_version], datastore.PCDB)
    REQUESTS.clear()


def downloads():
    return [r for r in REQUESTS if r != "update.json"]


def no_work_left():
    return not list(USER.glob(updater.WORK_PREFIX + "*"))


def same_as(path, v):
    assert dbpatch.dict_version(path) == v
    assert not make_patch.same_db(path, DBS[v]), make_patch.same_db(path, DBS[v])


LOG = []


def log(m):
    LOG.append(m)


DBS = setup_files()

# ---------------------------------------------------------------- 1) 패치·전체·크기 규칙·공간


def test_patch_chain():
    start(V1)
    manifest([patch_entry(V1, V2), patch_entry(V2, V3)], full_entry(V3))
    r = updater.check(log)
    assert r["dict"] == V3 and r["how"] == "patch" and not r["patch_error"], r
    assert downloads() == [f"p-{V1}-{V2}.gz", f"p-{V2}-{V3}.gz"], REQUESTS
    same_as(updater.PENDING, V3)
    assert no_work_left()


def test_up_to_date():
    start(V3)
    manifest([patch_entry(V1, V2), patch_entry(V2, V3)], full_entry(V3))
    r = updater.check(log)
    assert r["dict"] is None and r["current"] == V3 and downloads() == [], r


def test_sha_mismatch_falls_back_to_full():
    start(V1)
    manifest([patch_entry(V1, V2), patch_entry(V2, V3, sha256="0" * 64)], full_entry(V3))
    r = updater.check(log)
    assert r["dict"] == V3 and r["how"] == "full" and "sha256" in r["patch_error"], r
    assert downloads() == [f"p-{V1}-{V2}.gz", f"p-{V2}-{V3}.gz", f"full-{V3}.gz"], REQUESTS
    same_as(updater.PENDING, V3)
    assert no_work_left()


def test_apply_error_falls_back_to_full():
    start(V2)
    manifest([patch_entry(V1, V2), patch_entry(V2, V3, name=f"p-{V2}-{V3}-bad.gz")], full_entry(V3))
    r = updater.check(log)
    assert r["dict"] == V3 and r["how"] == "full" and "줄 수" in r["patch_error"], r
    same_as(updater.PENDING, V3)


def test_patch_bigger_than_half_takes_full():
    start(V1)
    full = full_entry(V3, size=(SRV / f"full-{V3}.gz").stat().st_size)
    half = full["size"] // 2
    manifest([patch_entry(V1, V2, size=half), patch_entry(V2, V3, size=10)], full)  # 합 > 전체의 절반
    r = updater.check(log)
    assert r["dict"] == V3 and r["how"] == "full" and r["patch_error"] is None, r
    assert downloads() == [f"full-{V3}.gz"], REQUESTS
    same_as(updater.PENDING, V3)


def test_old_full_counts_only_patches_before_it():
    # 전체 묶음이 V2(옛 판): V2→V3 패치는 어느 길이든 받으므로 비교에서 뺀다
    full = full_entry(V2)
    big = full["size"] * 3
    # V2에서: V2→V3이 전체보다 커도 패치 (전체를 받아도 V2→V3은 또 받아야 함)
    start(V2)
    manifest([patch_entry(V1, V2), patch_entry(V2, V3, size=big)], full)
    r = updater.check(log)
    assert r["how"] == "patch" and downloads() == [f"p-{V2}-{V3}.gz"], (r, REQUESTS)
    # V1에서: V1→V2가 전체의 절반보다 크면 전체(V2) + V2→V3
    start(V1)
    manifest([patch_entry(V1, V2, size=full["size"] // 2 + 1), patch_entry(V2, V3, size=big)], full)
    r = updater.check(log)
    assert r["how"] == "full" and downloads() == [f"full-{V2}.gz", f"p-{V2}-{V3}.gz"], (r, REQUESTS)
    same_as(updater.PENDING, V3)


def test_no_base_takes_full():
    start(None)
    manifest([patch_entry(V1, V2), patch_entry(V2, V3)], full_entry(V3))
    r = updater.check(log)
    assert r["how"] == "full" and downloads() == [f"full-{V3}.gz"], (r, REQUESTS)
    same_as(updater.PENDING, V3)


def test_full_also_broken_raises():
    start(V1)
    manifest([patch_entry(V1, V2), patch_entry(V2, V3, sha256="0" * 64)], full_entry(V3, sha256="1" * 64))
    try:
        updater.check(log)
    except ValueError as e:
        assert "sha256" in str(e)
    else:
        raise AssertionError("예외가 나야 함")
    assert not updater.PENDING.exists() and no_work_left()
    assert dbpatch.dict_version(datastore.PCDB) == V1  # 쓰던 사전은 그대로


def test_no_space():
    start(V1)
    manifest([patch_entry(V1, V2), patch_entry(V2, V3)], full_entry(V3))
    real = shutil.disk_usage
    shutil.disk_usage = lambda p: types.SimpleNamespace(total=10 << 30, used=10 << 30, free=10 << 20)  # 10MB < 사본+여유(64MB)
    try:
        try:
            updater.check(log)
        except updater.NoSpace as e:
            assert "디스크 공간" in str(e), e
        else:
            raise AssertionError("NoSpace가 나야 함")
    finally:
        shutil.disk_usage = real
    assert downloads() == [] and not updater.PENDING.exists() and no_work_left(), REQUESTS


# ---------------------------------------------------------------- 3) 게임이 켜져 있으면 미룸


def test_deferred_while_game_running():
    start(V1)
    manifest([patch_entry(V1, V2), patch_entry(V2, V3)], full_entry(V3))
    r = updater.check(log, defer=lambda: True)
    assert r["deferred"] and r["dict"] is None and r["target"] == V3, r
    assert REQUESTS == ["update.json"] and no_work_left(), REQUESTS


def test_deferred_midway_then_resumes():
    start(V1)
    manifest([patch_entry(V1, V2), patch_entry(V2, V3)], full_entry(V3))
    calls = []

    def game_starts_after_first_patch():
        calls.append(1)
        return len(downloads()) >= 1  # 첫 패치를 받은 뒤 게임이 켜짐

    r = updater.check(log, defer=game_starts_after_first_patch)
    assert r["deferred"] and r["dict"] is None, r
    assert downloads() == [f"p-{V1}-{V2}.gz"], REQUESTS  # 전체로 넘어가지 않음
    assert not updater.PENDING.exists() and no_work_left()
    assert dbpatch.dict_version(datastore.PCDB) == V1
    REQUESTS.clear()
    r = updater.check(log, defer=lambda: False)  # 게임을 끈 뒤
    assert r["dict"] == V3 and r["how"] == "patch", r
    same_as(updater.PENDING, V3)


# ---------------------------------------------------------------- 2) apply_pending


def test_pending_applied():
    start(V1)
    shutil.copyfile(DBS[V3], updater.PENDING)
    assert updater.apply_pending(log) == V3
    assert not updater.PENDING.exists()
    same_as(datastore.PCDB, V3)


def test_corrupt_pending_deleted():
    for content in (b"not a database" * 100, b""):
        start(V1)
        updater.PENDING.write_bytes(content)
        assert updater.apply_pending(log, tries=3, delay=0.01) is None
        assert not updater.PENDING.exists(), content[:10]
        assert dbpatch.dict_version(datastore.PCDB) == V1


def test_locked_pcdb_keeps_pending():
    start(V1)
    shutil.copyfile(DBS[V3], updater.PENDING)
    held = sqlite3.connect(f"file:{datastore.PCDB.as_posix()}?mode=ro", uri=True, check_same_thread=False)
    held.execute("SELECT count(*) FROM dict").fetchone()
    try:
        LOG.clear()
        assert updater.apply_pending(log, tries=2, delay=0.05) is None
        assert updater.PENDING.exists(), "잠겼을 뿐인데 받아 둔 사전을 지움"
        assert any("다음에 켤 때 다시" in m for m in LOG), LOG
        assert dbpatch.dict_version(updater.PENDING) == V3
    finally:
        held.close()
    assert dbpatch.dict_version(datastore.PCDB) == V1
    # 다음 시작: 잠김이 풀렸으면 적용
    assert updater.apply_pending(log) == V3
    same_as(datastore.PCDB, V3)


def test_lock_released_during_retries():
    start(V1)
    shutil.copyfile(DBS[V3], updater.PENDING)
    held = sqlite3.connect(f"file:{datastore.PCDB.as_posix()}?mode=ro", uri=True, check_same_thread=False)
    held.execute("SELECT count(*) FROM dict").fetchone()
    threading.Timer(0.3, held.close).start()
    t = time.time()
    assert updater.apply_pending(log, tries=6, delay=0.1) == V3, LOG[-3:]
    assert time.time() - t >= 0.25
    same_as(datastore.PCDB, V3)


HOLDER = r"""
import sqlite3, sys, time
c = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
c.execute("SELECT count(*) FROM dict").fetchone()
print("held", flush=True)
time.sleep(float(sys.argv[2]))
"""


def test_restart_waits_for_old_process():
    """다시 켜기: 앞 프로세스가 pc.db를 연 채 1.5초 뒤 끝남 → 새 쪽은 wait_for_exit 뒤 적용 (예전에는 바로 해서 지워 버림)."""
    start(V1)
    shutil.copyfile(DBS[V3], updater.PENDING)
    old = subprocess.Popen([sys.executable, "-c", HOLDER, datastore.PCDB.as_posix(), "1.5"], stdout=subprocess.PIPE, text=True)
    assert old.stdout.readline().strip() == "held"
    # 기다리지 않으면 잠겨 있음 (재시도 없이 한 번): 남겨 둠
    assert updater.apply_pending(log, tries=1) is None and updater.PENDING.exists()
    t = time.time()
    assert updater.wait_for_exit(old.pid, 10) is True
    assert 0.5 < time.time() - t < 5
    assert updater.apply_pending(log, tries=1) == V3
    same_as(datastore.PCDB, V3)
    old.wait()


def test_wait_for_exit_timeout_and_gone():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
    try:
        t = time.time()
        assert updater.wait_for_exit(p.pid, 0.3) is False
        assert time.time() - t < 2
    finally:
        p.kill()
        p.wait()
    assert updater.wait_for_exit(p.pid, 1) is True  # 이미 끝남


# ---------------------------------------------------------------- 3) 앱 업데이트 스레드 (overlay_app.pyw)


def load_app():
    """overlay_app.pyw를 트레이·오버레이 없이 불러온다 (pystray·overlay·matcher는 가짜, 로그·설정은 임시 폴더).
    모듈을 불러오면 stdout을 로그 파일로 돌리므로 되돌린다."""
    assert Path(paths.USER).resolve() != REAL_USER  # 진짜 overlay_app_log.txt를 지우지 않게
    paths.CAPTURES, paths.SETTINGS = USER / "captures", USER / "settings.json"

    class Icon:
        def __init__(self, *a, **k):
            self.notes = []
            self.title = ""

        def notify(self, text, title=None):
            self.notes.append(text)

        def update_menu(self):
            pass

    class Menu:
        SEPARATOR = None

        def __init__(self, *items):
            pass

    stubs = {
        "pystray": types.SimpleNamespace(Icon=Icon, Menu=Menu, MenuItem=lambda *a, **k: None),
        "overlay": types.SimpleNamespace(find_game_window=lambda: 0, SNAPSHOT_FONT=None),
        "matcher": types.SimpleNamespace(Matcher=object),
    }
    saved = {k: sys.modules.get(k) for k in stubs}
    out, err = sys.stdout, sys.stderr
    sys.modules.update(stubs)
    try:
        loader = importlib.machinery.SourceFileLoader("overlay_app_under_test", str(HERE / "overlay_app.pyw"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
    finally:
        log_file = sys.stdout
        sys.stdout, sys.stderr = out, err
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
    if log_file is not out:
        log_file.close()
    assert Path(mod.LOG).resolve().parent == USER.resolve()
    mod.make_icon = lambda: None
    return mod


def test_app_update_loop():
    mod = load_app()
    mod.UPDATE_FIRST, mod.UPDATE_EVERY, mod.GAME_POLL, mod.GAME_GONE_FOR = 0.01, 3600, 0.02, 0.15
    game = {"on": True}
    mod.overlay.find_game_window = lambda: 1 if game["on"] else 0
    calls = []

    def fake_check(log=print, defer=None):
        busy = bool(defer and defer())
        calls.append(busy)
        base = {"dict": None, "app": None, "current": V1, "target": V3, "deferred": False, "how": None, "patch_error": None}
        return base | ({"deferred": True} if busy else {"dict": V3, "how": "patch"})

    real_check = updater.check
    updater.check = fake_check
    try:
        app = mod.App()
        th = threading.Thread(target=app.update_loop, daemon=True)
        th.start()
        time.sleep(0.4)
        assert calls == [True], calls                      # 게임이 켜져 있어 미룸, 그 뒤로는 update.json도 다시 안 봄
        assert "게임을 끈 뒤" in app.update_note, app.update_note
        assert app.icon.notes == [], app.icon.notes         # 자동 확인은 조용히
        game["on"] = False
        time.sleep(0.07)
        game["on"] = True                                   # 잠깐 껐다 다시 켬: 받지 않음
        time.sleep(0.3)
        assert calls == [True], calls
        game["on"] = False
        time.sleep(0.6)
        assert calls == [True, False], calls                # 게임이 꺼진 채 GAME_GONE_FOR 지나 받음
        assert app.update_note.startswith(f"사전 {V3} 받음"), app.update_note
        app.on_check_update()                               # 메뉴 '업데이트 확인': 업데이트 스레드가 바로 함
        time.sleep(0.3)
        assert calls == [True, False, False], calls
        game["on"] = True
        app.on_check_update()                               # 게임 중 수동 확인: 미룬다고 알림
        time.sleep(0.3)
        assert calls[-1] is True and any("게임을 끈 뒤" in n for n in app.icon.notes), app.icon.notes
        app.on_quit()
        th.join(2)
        assert not th.is_alive(), "종료해도 업데이트 스레드가 안 끝남"
    finally:
        updater.check = real_check


def test_app_manual_check_when_auto_off():
    """auto_update=false: 자동으로는 안 보고, 게임 중 누른 '업데이트 확인'은 게임을 끈 뒤 이어서 받음 (알림은 한 번)."""
    mod = load_app()
    mod.UPDATE_FIRST, mod.UPDATE_EVERY, mod.GAME_POLL, mod.GAME_GONE_FOR = 0.01, 3600, 0.02, 0.1
    paths.SETTINGS.write_text(json.dumps({"auto_update": False}), encoding="utf-8")
    game = {"on": True}
    mod.overlay.find_game_window = lambda: 1 if game["on"] else 0
    calls = []

    def fake_check(log=print, defer=None):
        busy = bool(defer and defer())
        calls.append(busy)
        base = {"dict": None, "app": None, "current": V1, "target": V3, "deferred": False, "how": None, "patch_error": None}
        return base | ({"deferred": True} if busy else {"dict": V3, "how": "patch"})

    real_check = updater.check
    updater.check = fake_check
    try:
        app = mod.App()
        th = threading.Thread(target=app.update_loop, daemon=True)
        th.start()
        time.sleep(0.2)
        assert calls == [], calls                            # auto_update=false: 자동 확인 안 함
        app.on_check_update()
        time.sleep(0.2)
        assert calls == [True] and len(app.icon.notes) == 1, (calls, app.icon.notes)
        game["on"] = False
        time.sleep(0.5)
        assert calls == [True, False], calls                 # 게임을 끈 뒤 이어서 받음
        assert len(app.icon.notes) == 2 and "받았어요" in app.icon.notes[-1], app.icon.notes
        time.sleep(0.2)
        assert calls == [True, False], calls                 # 그 뒤로는 다시 auto_update=false대로
        app.on_quit()
        th.join(2)
        assert not th.is_alive()
    finally:
        updater.check = real_check
        paths.SETTINGS.unlink(missing_ok=True)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    tests = [v for k, v in globals().items() if k.startswith("test_") and callable(v)]
    failed = 0
    try:
        for t in tests:
            try:
                t()
                print(f"{t.__name__}: OK", flush=True)
            except Exception:  # noqa: BLE001
                failed += 1
                import traceback
                print(f"{t.__name__}: 실패", flush=True)
                traceback.print_exc()
    finally:
        SERVER.shutdown()
        shutil.rmtree(TMP, ignore_errors=True)
    print(f"{len(tests) - failed}/{len(tests)} 통과")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
