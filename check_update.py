"""게임 데이터 새 판 확인: 자동 업데이트 예약 작업(트레이 없이 Claude가 하루 두 번 돌림)의 첫 단계.

upstream(ArknightsAssets/ArknightsGamedata, data/gamedata에 받아 둠)을 받아 CN·KR 판(data_version.txt)이
바뀌었는지 본다. 바뀌었으면 ff-merge → build_dict로 사전을 다시 만들고, 번역이 필요한 문장 수를 센다.
번역·업로드는 하지 않는다 (예약 작업의 Claude가 이어서 함).

build_dict가 실패하거나 시간 안에 끝나지 않으면, 다음 실행에서는 HEAD가 이미 새 판이라 '바뀐 것 없음'이 되어
그 판을 조용히 건너뛰게 된다. 그래서 build_dict가 끝까지 성공한 판을 out/check_update_state.json에 적어 두고,
지금 판(HEAD)과 다르면 판이 그대로여도 new=true(pending_build=true)로 알리고 build_dict를 다시 돌린다.
상태 파일이 없으면(처음) out/dict_zh_ko.json이 마지막 HEAD 이동(data/gamedata/.git/logs/HEAD)보다 새것일 때만
지금 판을 만든 것으로 본다.

출력: 진행 글 몇 줄, 마지막 줄에 JSON 한 줄 (어떤 오류든 이 줄은 나온다)
  {"new": true/false, "cn": "80.0.0", "kr": "52.10.0", "prev_cn": ..., "prev_kr": ...,
   "untranslated": 줄 수, "chars": 글자 수, "names": 새 고유명사 수,
   "pending_build": 지난번에 실패·중단한 build_dict를 다시 함 (있을 때만), "error": 오류 (있을 때만)}
  new = CN이나 KR 판이 바뀌었음, 또는 지금 판의 사전 만들기가 아직 성공하지 못함.
  판이 그대로여도 번역 안 된 문장이 남아 있으면 untranslated로 알 수 있다.

사용: .venv\\Scripts\\python.exe check_update.py [--no-fetch]
"""

import csv
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
GD = ROOT / "data" / "gamedata"
OUT = ROOT / "out"
FETCH_TIMEOUT = 900     # git fetch (초)
GIT_TIMEOUT = 300       # git show·merge
BUILD_TIMEOUT = 1800    # build_dict


def git(*args, timeout=GIT_TIMEOUT):
    # 받아 둔 저장소의 소유자가 Administrators라 safe.directory를 이 명령에만 준다 (전역 설정은 건드리지 않음)
    return subprocess.run(["git", "-c", f"safe.directory={GD.as_posix()}", *args], cwd=GD, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=timeout)


def build_cmd():
    return [sys.executable, "-E", "-s", "build_dict.py", "data/gamedata"]


def version(ref, region):
    out = git("show", f"{ref}:{region}/gamedata/excel/data_version.txt").stdout
    m = re.search(r"VersionControl:(\S+)", out)
    return m.group(1) if m else None


def versions(ref):
    return {"cn": version(ref, "cn"), "kr": version(ref, "kr")}


def count_untranslated():
    rows = names = chars = 0
    path = OUT / "untranslated.tsv"
    if path.exists():
        with open(path, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
                rows += 1
                chars += int(r.get("chars") or 0)
    path = OUT / "glossary_new.tsv"
    if path.exists():
        with open(path, encoding="utf-8", newline="") as f:
            names = sum(1 for _ in csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))
    return rows, chars, names


# ---------------------------------------------------------------- 사전 만들기 상태

def state_path():
    return OUT / "check_update_state.json"


def load_state():
    """{"built": build_dict가 마지막으로 성공한 판 {"cn","kr"}, "pending": 만들던 판, "error": 마지막 실패} 또는 None."""
    try:
        s = json.loads(state_path().read_text(encoding="utf-8"))
        return s if isinstance(s, dict) else None
    except (OSError, ValueError):
        return None


def save_state(state):
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def bootstrap_state(head):
    """상태 파일이 없을 때: 사전이 마지막 HEAD 이동보다 나중에 만들어졌으면 지금 판은 만든 것으로 본다."""
    d, moved = OUT / "dict_zh_ko.json", GD / ".git" / "logs" / "HEAD"
    built = d.exists() and (not moved.exists() or d.stat().st_mtime >= moved.stat().st_mtime)
    return {"built": head if built else None}


def run_build(status, state, head):
    """build_dict를 돌리고 결과를 상태 파일에 적는다. 성공하면 True."""
    state.update(pending=head, started=time.strftime("%Y-%m-%d %H:%M"))
    save_state(state)
    print("사전을 다시 만드는 중…", flush=True)
    try:
        r = subprocess.run(build_cmd(), cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=BUILD_TIMEOUT)
        err = ("build_dict 실패: " + ((r.stderr or "").strip()[-300:] or f"종료 코드 {r.returncode}")) if r.returncode else None
    except subprocess.TimeoutExpired:
        err = f"build_dict가 {BUILD_TIMEOUT}초 안에 끝나지 않음"
    if err:
        status["error"] = err
        state["error"] = err
        save_state(state)
        return False
    save_state({"built": head, "at": time.strftime("%Y-%m-%d %H:%M")})
    return True


def check(status):
    if "--no-fetch" not in sys.argv:
        try:
            r = git("fetch", "-q", "origin", timeout=FETCH_TIMEOUT)
            err = ("upstream을 받지 못함: " + (r.stderr.strip()[-300:] or str(r.returncode))) if r.returncode else None
        except subprocess.TimeoutExpired:
            err = f"upstream을 받지 못함: git fetch가 {FETCH_TIMEOUT}초 안에 끝나지 않음"
        if err:
            status["error"] = err
            state = load_state()
            if state and state.get("pending") and state.get("pending") != state.get("built"):
                status["pending_build"] = True  # 받지 못해도 지난번 사전 만들기가 안 끝났음은 알림
            return
    prev, new = versions("HEAD"), versions("origin/master")
    status.update(cn=new["cn"], kr=new["kr"], prev_cn=prev["cn"], prev_kr=prev["kr"])
    print(f"CN {prev['cn']} → {new['cn']}, KR {prev['kr']} → {new['kr']}", flush=True)
    if not any(prev.values()) or not any(new.values()):
        status["error"] = "data_version.txt에서 판 번호를 읽지 못함 (data/gamedata 저장소 확인)"
        return
    state = load_state()
    if state is None:
        state = bootstrap_state(prev)
        save_state(state)
    head = prev
    if prev != new:
        r = git("merge", "--ff-only", "-q", "origin/master")
        if r.returncode:
            status["error"] = "ff-merge 실패: " + r.stderr.strip()[-300:]
            return
        status["new"] = True
        head = new
        print("새 판을 받았어요.", flush=True)
    if state.get("built") != head:
        status["new"] = True
        if prev == new:
            status["pending_build"] = True
            print(f"지난번 사전 만들기가 끝나지 않은 판입니다 ({state.get('error') or '중단됨'}). 다시 만듭니다.", flush=True)
        run_build(status, state, head)
    rows, chars, names = count_untranslated()
    status.update(untranslated=rows, chars=chars, names=names)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    status = {"new": False}
    try:
        check(status)
    except subprocess.TimeoutExpired as e:  # git show·merge 등 (fetch·build_dict는 check 안에서 따로 받음)
        cmd = [str(c) for c in e.cmd if not str(c).startswith(("-c", "safe.directory="))]
        status["error"] = f"{' '.join(cmd)[:120]}가 {e.timeout}초 안에 끝나지 않음"
    except Exception as e:  # noqa: BLE001 — 어떤 오류든 마지막 JSON 줄은 낸다 (예약 작업이 읽음)
        status["error"] = f"{type(e).__name__}: {e}"
    print(json.dumps(status, ensure_ascii=False))


if __name__ == "__main__":
    main()
