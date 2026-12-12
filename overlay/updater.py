"""PC 배포판 자동 업데이트: GitHub의 update.json을 보고 사전 묶음(data/pc.db)을 패치로 고친다.

- update.json의 "pc" = 휴대폰 "dict"와 같은 모양 (version, full{version,url,sha256,size,db_size}, patches[{from,to,url,sha256,size}]).
  지금 판에서 이어지는 패치가 있으면 패치만(보통 수십 KB), 없으면 전체(약 100MB)를 받은 뒤 그 판부터 패치를 잇는다.
  - 패치가 하나라도 실패하면(sha256 다름, 적용 오류, 판 번호 다름) 전체를 받는다 (휴대폰 Updater.kt와 같음).
    예전에는 실패를 그대로 올려 6시간마다 같은 깨진 패치를 계속 다시 받았다.
  - 전체를 받아도 어차피 이어 받을 패치를 뺀 나머지 패치가 전체 크기의 PATCH_RATIO(0.5)보다 크면 처음부터 전체를 받는다
    (휴대폰 PATCH_RATIO와 같은 규칙. 큰 패치를 붙이는 것이 전체를 받는 것보다 느림).
  - 쓰기 전에 남은 디스크 공간을 본다 (pc.db 약 330MB의 사본 + 받은 파일 + 적용 중 저널). 모자라면 NoSpace.
- 받은 결과는 data/pc.db.new로 두고, 다음에 앱을 켤 때 pc.db를 열기 전에 바꾼다 (apply_pending).
  쓰는 중인 파일은 Windows에서 바꿀 수 없고, 바꾸다 끊겨도 원래 사전이 남게.
  바꾸지 못한 이유가 잠김(앞 프로세스가 아직 pc.db를 열고 있음, 백신 검사 중)이면 받아 둔 파일을 지우지 않고 다음에 다시 한다.
- 무거운 일(받기·복사·적용)은 defer()가 True인 동안(게임이 켜져 있음) 하지 않는다: 시작 전에 보면 바로 돌아가고,
  하는 중에 게임이 켜지면 단계 사이에서 멈춘다 (결과의 "deferred"). update.json 확인은 언제나 한다.
- "pc_app"(새 앱 버전)은 받지 않고 알려만 준다 (트레이 메뉴에서 받는 곳을 연다).
게임·계정과는 상관없이 이 프로젝트의 GitHub 저장소에서 파일만 받는다.
"""

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import time
import urllib.request
from pathlib import Path

import datastore
import dbpatch
import paths

APP_VERSION = "0.1"
UPDATE_URL = os.environ.get("AKKR_UPDATE_URL",
                            "https://raw.githubusercontent.com/SanyangForest/arknights-kr-overlay/main/update.json")
PENDING = datastore.PCDB.with_name("pc.db.new")
USER_AGENT = "akkr-overlay-pc"
PATCH_RATIO = 0.5          # 휴대폰 Updater.kt와 같음
WORK_PREFIX = "akkr_update_"
# 디스크 공간 어림: 패치(gz)는 풀면 몇 배가 되고, 적용하는 동안 SQLite 저널이 바뀌는 쪽만큼 더 든다
PATCH_SPACE = 8            # 받은 패치 gz 1바이트당 (gz + 푼 패치 + 저널)
SPACE_MARGIN = 64 << 20


class Deferred(Exception):
    """게임이 켜져 있어 무거운 일을 미룸 (다음에 다시)."""


class NoSpace(OSError):
    """디스크 공간이 모자람."""


class InvalidPending(ValueError):
    """받아 둔 사전 파일이 사전이 아님 (판 번호 없음 등)."""


def _open(url, timeout=30):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=timeout)


def fetch_manifest():
    with _open(UPDATE_URL, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def download(entry, dst, log, gate=None):
    """entry{url, sha256, size}를 dst로 받고 sha256을 확인한다. gate()는 8MB마다 불러 게임이 켜졌으면 멈춘다."""
    h = hashlib.sha256()
    got = 0
    with _open(entry["url"], timeout=60) as r, open(dst, "wb") as f:
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b)
            h.update(b)
            got += len(b)
            if entry.get("size", 0) > 20_000_000 and got % (20 << 20) < (1 << 20):
                log(f"받는 중 {got / 1e6:.0f}/{entry['size'] / 1e6:.0f}MB")
            if gate and got % (8 << 20) < (1 << 20):
                gate()
    if h.hexdigest() != entry["sha256"]:
        raise ValueError(f"받은 파일이 다름 (sha256): {entry['url']}")


def chain_from(version, patches):
    """version에서 시작해 이어지는 패치들과 끝 판 (못 이으면 빈 목록)."""
    by_from = {p["from"]: p for p in patches}
    out, cur = [], version
    while cur in by_from and len(out) <= len(patches):
        p = by_from[cur]
        out.append(p)
        cur = p["to"]
    return out, cur


def plan(cur, pc):
    """cur에서 pc["version"]까지 패치로 갈 길 (전체를 받아야 하면 None).

    전체 묶음(full)은 최신 판보다 옛 판일 수 있다 (publish_update.py PC_FULL_EVERY): 전체를 받아도 그 판부터의 패치는
    어차피 받으므로, 그 몫을 뺀 나머지 패치 크기를 전체 크기와 비교한다 (full이 최신이면 휴대폰 규칙과 같음).
    """
    target = pc.get("version")
    patches = pc.get("patches", [])
    if not cur or not target:
        return None
    chain, end = chain_from(cur, patches)
    if not chain or end != target:
        return None
    full = pc.get("full") or {}
    after_full, _ = chain_from(full.get("version") or target, patches)
    shared = {(p["from"], p["to"]) for p in after_full}
    extra = sum(p.get("size", 0) for p in chain if (p["from"], p["to"]) not in shared)
    if full.get("size") and extra > full["size"] * PATCH_RATIO:
        return None
    return chain


def app_newer(manifest):
    """새 앱 버전이 있으면 그 정보 (없으면 None)."""
    app = manifest.get("pc_app") or {}
    try:
        newer = tuple(map(int, app.get("version", "0").split("."))) > tuple(map(int, APP_VERSION.split(".")))
    except ValueError:
        newer = False
    return app if newer else None


def ensure_space(where, need, what):
    free = shutil.disk_usage(where).free
    if free < need:
        raise NoSpace(f"디스크 공간이 모자라 {what}을 하지 못함 (필요 약 {need / 1e6:.0f}MB, 남은 {free / 1e6:.0f}MB)")


def _clean_old_work(max_age=6 * 3600):
    """끊긴 업데이트가 남긴 작업 폴더(pc.db 사본, 약 330MB) 지우기. 다른 프로세스가 쓰는 중일 수 있는 최근 것은 둔다."""
    now = time.time()
    for d in Path(paths.USER).glob(WORK_PREFIX + "*"):
        try:
            newest = max([d.stat().st_mtime] + [f.stat().st_mtime for f in d.iterdir()])
            if d.is_dir() and now - newest > max_age:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def _empty(work):
    for f in work.iterdir():
        f.unlink(missing_ok=True)


def _by_patches(base, chain, work, log, gate):
    """base 사본에 패치들을 붙인 파일 (판 번호까지 확인)."""
    gz_total = sum(p.get("size", 0) for p in chain)
    ensure_space(work, os.path.getsize(base) + gz_total * PATCH_SPACE + SPACE_MARGIN, "사전 패치")
    db = work / "pc.db"
    log(f"사전 패치 {len(chain)}개 받기 ({chain[0]['from']} → {chain[-1]['to']}, {gz_total / 1e6:.1f}MB)")
    raws = []
    for i, p in enumerate(chain):
        gate()
        gzp, raw = work / f"p{i}.gz", work / f"p{i}.db"
        download(p, gzp, log, gate)
        dbpatch.gunzip(gzp, raw)
        gzp.unlink()
        raws.append(raw)
    gate()
    shutil.copyfile(base, db)
    for p, raw in zip(chain, raws):
        gate()
        dbpatch.apply_patch(db, raw)
        raw.unlink()
    got = dbpatch.dict_version(db)
    if got != chain[-1]["to"]:
        raise ValueError(f"패치 뒤 판이 {got} (기대 {chain[-1]['to']})")
    return db


def _by_full(pc, work, log, gate):
    """전체 묶음을 받아 풀고, 그 판부터 최신까지 패치를 붙인 파일."""
    target, full, patches = pc["version"], pc["full"], pc.get("patches", [])
    fver = full.get("version") or target
    chain, end = chain_from(fver, patches) if fver != target else ([], target)
    if end != target:
        raise ValueError(f"전체 묶음 판 {fver}에서 {target}까지 이어지는 패치가 없음")
    db_size = full.get("db_size") or full["size"] * 4
    ensure_space(work, full["size"] + db_size + sum(p.get("size", 0) for p in chain) * PATCH_SPACE + SPACE_MARGIN,
                 "사전 전체 받기")
    log(f"사전 전체 받기 (판 {fver}, {full['size'] / 1e6:.0f}MB)")
    gate()
    gzp, db = work / "full.gz", work / "pc.db"
    download(full, gzp, log, gate)
    gate()
    dbpatch.gunzip(gzp, db)
    gzp.unlink()
    got = dbpatch.dict_version(db)
    if got != fver:
        raise ValueError(f"전체 묶음의 판이 {got} (기대 {fver})")
    for i, p in enumerate(chain):
        gate()
        gzp, raw = work / f"p{i}.gz", work / f"p{i}.db"
        download(p, gzp, log, gate)
        dbpatch.gunzip(gzp, raw)
        gzp.unlink()
        dbpatch.apply_patch(db, raw)
        raw.unlink()
    got = dbpatch.dict_version(db)
    if got != target:
        raise ValueError(f"업데이트 뒤 판이 {got} (기대 {target})")
    return db


def check(log=print, defer=None):
    """업데이트를 확인하고 사전이 새로 있으면 받아 둔다.

    defer: 부르면 True/False (True = 게임이 켜져 있음 → 받기·적용을 미룸). 없으면 미루지 않는다.
    돌려주는 값: {"dict": 받은 판 또는 None, "app": 새 앱 정보 또는 None, "current": 지금 판, "target": 최신 판,
                 "deferred": 미뤘는가, "how": "patch"/"full", "patch_error": 패치가 실패해 전체로 바꾼 이유}
    인터넷·GitHub 오류, 전체 받기까지 실패, NoSpace는 예외로 올린다.
    """
    manifest = fetch_manifest()
    result = {"dict": None, "app": app_newer(manifest), "current": None, "target": None, "deferred": False,
              "how": None, "patch_error": None}
    pc = manifest.get("pc") or {}
    target = pc.get("version")
    base = PENDING if PENDING.exists() else datastore.PCDB
    cur = datastore.version(base)
    result["current"], result["target"] = cur, target
    if not target or cur == target:
        return result

    def gate():
        if defer and defer():
            raise Deferred()

    try:
        gate()
    except Deferred:
        result["deferred"] = True
        log(f"사전 판 {target}이 있지만 게임이 켜져 있어 게임을 끈 뒤 받음")
        return result
    _clean_old_work()
    work = Path(tempfile.mkdtemp(prefix=WORK_PREFIX, dir=str(paths.USER)))
    try:
        db = None
        chain = plan(cur, pc)
        if chain is None and cur:
            log(f"이어지는 패치가 없거나 전체보다 크게 손해라 전체를 받음 ({cur} → {target})")
        if chain:
            try:
                db = _by_patches(base, chain, work, log, gate)
                result["how"] = "patch"
            except (Deferred, NoSpace):
                raise
            except Exception as e:  # noqa: BLE001 — 휴대폰처럼 어떤 실패든 전체 사전으로
                log(f"패치 실패 ({e}), 전체 사전을 받음")
                result["patch_error"] = str(e)
                _empty(work)
        if db is None:
            db = _by_full(pc, work, log, gate)
            result["how"] = "full"
        os.replace(db, PENDING)
        result["dict"] = target
        log(f"사전 판 {target} 받음 (다음에 켤 때 적용)")
    except Deferred:
        result["deferred"] = True
        log("게임이 켜져 업데이트를 멈춤 (게임을 끈 뒤 다시)")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return result


def _invalid(e):
    """받아 둔 파일 자체가 망가졌거나 사전이 아니라고 볼 오류인가 (그때만 지운다).

    잠김·권한·입출력 오류(WinError 5/32/33, SQLITE_BUSY/CANTOPEN/IOERR 등)는 잠깐의 문제로 보고 남겨 둔다.
    """
    if isinstance(e, InvalidPending):
        return True
    if isinstance(e, sqlite3.DatabaseError):
        # SQLITE_ERROR = meta 표가 없음 (빈 파일 등). 판 번호를 읽는 SELECT 하나뿐이라 다른 뜻이 없다
        return getattr(e, "sqlite_errorname", "") in ("SQLITE_NOTADB", "SQLITE_CORRUPT", "SQLITE_ERROR", "SQLITE_FORMAT")
    return False


def apply_pending(log=print, tries=5, delay=0.5):
    """앱 시작 때, pc.db를 열기 전에: 받아 둔 새 사전으로 바꾼다. 바꿨으면 그 판 번호.

    pc.db가 잠겨 있으면(다시 켤 때 앞 프로세스가 아직 열고 있음, 백신 검사 중) 조금씩 기다리며 tries번 해 보고,
    그래도 안 되면 받아 둔 파일을 그대로 두고 None (다음에 켤 때 다시). 파일이 망가졌을 때만 지운다.
    """
    last = None
    for attempt in range(tries):
        if not PENDING.exists():
            return None
        try:
            ver = dbpatch.dict_version(PENDING)
            if not ver:
                raise InvalidPending("판 번호 없음")
            datastore.close_all()
            os.replace(PENDING, datastore.PCDB)
            log(f"사전 업데이트 적용: 판 {ver}")
            return ver
        except Exception as e:  # noqa: BLE001
            if _invalid(e):
                log(f"받아 둔 사전을 쓰지 못해 지움: {e}")
                try:
                    PENDING.unlink(missing_ok=True)
                except OSError as e2:
                    log(f"받아 둔 사전을 지우지 못함 (다음에 다시): {e2}")
                return None
            last = e
        if attempt + 1 < tries:
            time.sleep(delay * (attempt + 1))
    log(f"받아 둔 사전을 지금은 바꾸지 못함 ({last}), 다음에 켤 때 다시")
    return None


def wait_for_exit(pid, timeout=30.0):
    """프로세스 pid가 끝날 때까지 기다린다 (업데이트 적용으로 다시 켤 때 앞 프로세스가 pc.db를 놓도록). 끝났으면 True."""
    import pywintypes
    import win32api
    import win32event
    SYNCHRONIZE = 0x00100000
    try:
        h = win32api.OpenProcess(SYNCHRONIZE, False, int(pid))
    except pywintypes.error:
        return True  # 이미 끝남 (또는 없는 번호)
    try:
        return win32event.WaitForSingleObject(h, int(timeout * 1000)) == win32event.WAIT_OBJECT_0
    finally:
        win32api.CloseHandle(h)
