"""게임 데이터 새 판 확인: 자동 업데이트 예약 작업(트레이 없이 Claude가 하루 두 번 돌림)의 첫 단계.

upstream(ArknightsAssets/ArknightsGamedata, data/gamedata에 받아 둠)을 받아 CN·KR 판(data_version.txt)이
바뀌었는지 본다. 바뀌었으면 ff-merge → build_dict로 사전을 다시 만들고, 번역이 필요한 문장 수를 센다.
번역·업로드는 하지 않는다 (예약 작업의 Claude가 이어서 함).

출력: 진행 글 몇 줄, 마지막 줄에 JSON 한 줄
  {"new": true/false, "cn": "80.0.0", "kr": "52.10.0", "prev_cn": ..., "prev_kr": ...,
   "untranslated": 줄 수, "chars": 글자 수, "names": 새 고유명사 수, "error": 오류 (있을 때만)}
  new = CN이나 KR 판이 바뀌었음. 판이 그대로여도 번역 안 된 문장이 남아 있으면 untranslated로 알 수 있다.

사용: .venv\\Scripts\\python.exe tools\\check_update.py [--no-fetch]
"""

import csv
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
GD = ROOT / "data" / "gamedata"
OUT = ROOT / "out"


def git(*args, timeout=900):
    # 받아 둔 저장소의 소유자가 Administrators라 safe.directory를 이 명령에만 준다 (전역 설정은 건드리지 않음)
    return subprocess.run(["git", "-c", f"safe.directory={GD.as_posix()}", *args], cwd=GD, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=timeout)


def version(ref, region):
    out = git("show", f"{ref}:{region}/gamedata/excel/data_version.txt").stdout
    m = re.search(r"VersionControl:(\S+)", out)
    return m.group(1) if m else None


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


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    status = {"new": False}
    if "--no-fetch" not in sys.argv:
        r = git("fetch", "-q", "origin")
        if r.returncode:
            status["error"] = "upstream을 받지 못함: " + (r.stderr.strip()[-300:] or str(r.returncode))
            print(json.dumps(status, ensure_ascii=False))
            return
    prev = {"cn": version("HEAD", "cn"), "kr": version("HEAD", "kr")}
    new = {"cn": version("origin/master", "cn"), "kr": version("origin/master", "kr")}
    status.update(cn=new["cn"], kr=new["kr"], prev_cn=prev["cn"], prev_kr=prev["kr"])
    print(f"CN {prev['cn']} → {new['cn']}, KR {prev['kr']} → {new['kr']}", flush=True)
    if prev != new:
        r = git("merge", "--ff-only", "-q", "origin/master")
        if r.returncode:
            status["error"] = "ff-merge 실패: " + r.stderr.strip()[-300:]
            print(json.dumps(status, ensure_ascii=False))
            return
        status["new"] = True
        print("새 판을 받았어요. 사전을 다시 만드는 중…", flush=True)
        r = subprocess.run([sys.executable, "-E", "-s", "build_dict.py", "data/gamedata"], cwd=ROOT,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800)
        if r.returncode:
            status["error"] = "build_dict 실패: " + r.stderr.strip()[-300:]
    rows, chars, names = count_untranslated()
    status.update(untranslated=rows, chars=chars, names=names)
    print(json.dumps(status, ensure_ascii=False))


if __name__ == "__main__":
    main()
