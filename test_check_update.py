"""check_update.py 시험: build_dict가 실패·시간 초과해도 그 판을 건너뛰지 않는지, 어떤 경우든 마지막 줄 JSON이 나오는지.

  python test_check_update.py

인터넷 없이 임시 폴더에 가짜 upstream 저장소(data_version.txt만)와 그 clone(= data/gamedata)을 만들고,
build_dict 대신 가짜 명령(성공·실패·느림)을 돌린다. 진짜 data/gamedata·out/은 건드리지 않는다.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent

RUNNER = r"""
import json, sys
from pathlib import Path
cfg = json.loads(sys.argv[1])
sys.path.insert(0, cfg["repo"])
import check_update as c
c.GD, c.OUT, c.ROOT = Path(cfg["gd"]), Path(cfg["out"]), Path(cfg["root"])
c.BUILD_TIMEOUT = cfg["build_timeout"]
c.build_cmd = lambda: [sys.executable, cfg["fake_build"], cfg["mode_file"]]
if cfg.get("fetch_timeout"):
    real = c.git
    def git(*a, **k):
        if a and a[0] == "fetch":
            raise c.subprocess.TimeoutExpired(["git", *a], k.get("timeout"))
        return real(*a, **k)
    c.git = git
sys.argv = ["check_update.py"] + cfg.get("args", [])
c.main()
"""

FAKE_BUILD = r"""
import sys, time
mode = open(sys.argv[1], encoding="utf-8").read().strip()
if mode == "fail":
    sys.stderr.write("Traceback ...\nKeyError: boom\n")
    sys.exit(1)
if mode == "slow":
    time.sleep(10)
print("built")
"""


def git(cwd, *args):
    r = subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", f"safe.directory={Path(cwd).as_posix()}",
                        *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stderr
    return r.stdout


class Env:
    def __init__(self, td):
        self.td = Path(td)
        self.up, self.gd, self.out = self.td / "upstream", self.td / "gd", self.td / "out"
        self.mode_file, self.fake_build = self.td / "mode.txt", self.td / "fake_build.py"
        self.fake_build.write_text(FAKE_BUILD, encoding="utf-8")
        self.up.mkdir()
        git(self.up, "init", "-q", "-b", "master")
        self.bump(cn="80.2.0", kr="52.12.0")
        git(self.td, "clone", "-q", str(self.up), str(self.gd))
        self.out.mkdir()
        (self.out / "untranslated.tsv").write_text("zh\tchars\n你好\t2\n", encoding="utf-8")
        (self.out / "glossary_new.tsv").write_text("zh\tko\n", encoding="utf-8")
        (self.out / "dict_zh_ko.json").write_text("{}", encoding="utf-8")  # clone 뒤에 만든 사전 (= 지금 판은 만들어 둠)

    def bump(self, cn, kr):
        for region, v in (("cn", cn), ("kr", kr)):
            p = self.up / region / "gamedata" / "excel" / "data_version.txt"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f"Ver:1\nVersionControl:{v}\n", encoding="utf-8")
        git(self.up, "add", "-A")
        git(self.up, "commit", "-q", "-m", f"{cn} {kr}")

    def run(self, mode="ok", build_timeout=60, fetch_timeout=False, args=()):
        self.mode_file.write_text(mode, encoding="utf-8")
        cfg = {"repo": str(ROOT), "gd": str(self.gd), "out": str(self.out), "root": str(self.td), "build_timeout": build_timeout,
               "fake_build": str(self.fake_build), "mode_file": str(self.mode_file), "fetch_timeout": fetch_timeout,
               "args": list(args)}
        r = subprocess.run([sys.executable, "-c", RUNNER, json.dumps(cfg)], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=120)
        assert r.returncode == 0, r.stdout + r.stderr
        lines = r.stdout.strip().splitlines()
        assert lines, r.stderr
        return json.loads(lines[-1])

    def state(self):
        return json.loads((self.out / "check_update_state.json").read_text(encoding="utf-8"))


def test_failed_build_is_not_skipped(env):
    # 처음 (상태 파일 없음): 사전이 HEAD보다 나중이면 지금 판은 만든 것으로 봄
    s = env.run()
    assert s["new"] is False and "error" not in s and "pending_build" not in s, s
    assert env.state()["built"] == {"cn": "80.2.0", "kr": "52.12.0"}
    # 새 판 → build_dict 실패
    env.bump(cn="80.3.0", kr="52.12.0")
    s = env.run("fail")
    assert s["new"] is True and s["cn"] == "80.3.0" and "build_dict 실패" in s["error"] and "boom" in s["error"], s
    # 다음 실행: HEAD가 이미 새 판이지만 아직 사전을 못 만들었으므로 new (예전에는 new=false로 건너뜀)
    s = env.run("fail")
    assert s["new"] is True and s["pending_build"] is True and "build_dict 실패" in s["error"], s
    s = env.run("ok")
    assert s["new"] is True and s["pending_build"] is True and "error" not in s and s["untranslated"] == 1, s
    assert env.state()["built"] == {"cn": "80.3.0", "kr": "52.12.0"}
    s = env.run("ok")
    assert s["new"] is False and "pending_build" not in s and "error" not in s, s
    print("test_failed_build_is_not_skipped: OK")


def test_build_timeout_prints_json(env):
    env.bump(cn="80.3.0", kr="52.13.0")
    t = time.time()
    s = env.run("slow", build_timeout=1)
    assert time.time() - t < 30
    assert s["new"] is True and s["kr"] == "52.13.0" and "1초 안에 끝나지 않음" in s["error"], s
    assert env.state()["pending"] == {"cn": "80.3.0", "kr": "52.13.0"}
    s = env.run("ok")
    assert s["new"] is True and s["pending_build"] is True and "error" not in s, s
    print("test_build_timeout_prints_json: OK")


def test_fetch_timeout_prints_json(env):
    s = env.run(fetch_timeout=True)
    assert s["new"] is False and "git fetch가 900초 안에 끝나지 않음" in s["error"], s
    # 받지 못해도 지난번 사전 만들기가 안 끝났으면 알림
    env.bump(cn="80.4.0", kr="52.13.0")
    s = env.run("fail")
    assert "build_dict 실패" in s["error"], s
    s = env.run(fetch_timeout=True)
    assert s.get("pending_build") is True and "git fetch" in s["error"], s
    env.run("ok")
    print("test_fetch_timeout_prints_json: OK")


def test_bootstrap_old_dict_rebuilds(env):
    # 상태 파일이 없고 사전이 마지막 HEAD 이동보다 옛것: 지난번 build가 실패했을 수 있으므로 다시 만든다
    (env.out / "check_update_state.json").unlink()
    old = time.time() - 3600
    os.utime(env.out / "dict_zh_ko.json", (old, old))
    s = env.run("ok", args=["--no-fetch"])
    assert s["new"] is True and s["pending_build"] is True and "error" not in s, s
    s = env.run("ok", args=["--no-fetch"])
    assert s["new"] is False, s
    print("test_bootstrap_old_dict_rebuilds: OK")


def test_any_error_prints_json(env):
    env.gd.rename(env.td / "gd_moved")  # git을 돌릴 폴더가 없음 → OSError
    try:
        s = env.run(args=["--no-fetch"])
        assert "error" in s and s["new"] is False, s
    finally:
        (env.td / "gd_moved").rename(env.gd)
    print("test_any_error_prints_json: OK")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="akkr_check_update_test_") as td:
        env = Env(td)
        test_failed_build_is_not_skipped(env)
        test_build_timeout_prints_json(env)
        test_fetch_timeout_prints_json(env)
        test_bootstrap_old_dict_rebuilds(env)
        test_any_error_prints_json(env)
    print("모두 통과")


if __name__ == "__main__":
    main()
