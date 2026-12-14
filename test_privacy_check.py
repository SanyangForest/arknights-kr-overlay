"""privacy_check.py 시험: 가짜 박사 이름을 여러 모양으로 심어 모두 잡는지, 이름 설정이 없으면 실패하는지.

진짜 이름은 쓰지 않는다 (임시 settings.json에 가짜 이름). python test_privacy_check.py 또는 pytest.
"""

import gzip
import json
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import privacy_check as pc

NAME = "ZqDocTest"  # 가짜 이름 (대소문자 섞어 심어도 잡아야 함)


def _settings(d: Path, name=NAME) -> Path:
    s = d / "settings.json"
    s.write_text(json.dumps({"nickname": name}), encoding="utf-8")
    return s


def _check(paths, settings):
    lines = []
    return pc.check(paths, settings, out=lines.append), lines


def _fake_exe(path: Path, secret: str):
    """PyInstaller exe처럼 CArchive 안에 PYZ(모듈마다 zlib 압축)를 넣은 파일. 바이트 그대로는 이름이 안 보인다."""
    from PyInstaller.archive.writers import CArchiveWriter, ZlibArchiveWriter
    pyz = path.with_suffix(".pyz")
    code = compile(f"NOTE = '예시: {secret} 박사'", "secret_mod.py", "exec")
    ZlibArchiveWriter(str(pyz), [("secret_mod", "secret_mod.py", "PYMODULE")], code_dict={"secret_mod": code})
    CArchiveWriter(str(path), [("PYZ.pyz", str(pyz), False, "z")], "python3.dll")
    pyz.unlink()


def test_finds_planted_name_everywhere():
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        st = _settings(d)
        cases = d / "cases"
        cases.mkdir()
        (cases / "plain.txt").write_text(f"hello {NAME.lower()}", encoding="utf-8")
        (cases / "utf16.txt").write_bytes(f"리소스 {NAME.upper()}".encode("utf-16-le"))
        with gzip.open(cases / "patch.db.gz", "wb") as f:
            f.write(f"x{NAME}y".encode() * 3)
        with zipfile.ZipFile(cases / "bundle.zip", "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("inner/readme.txt", f"by {NAME}")
        db = sqlite3.connect(cases / "dict.db")
        db.execute("CREATE TABLE meta(k, v)")
        db.execute("INSERT INTO meta VALUES ('nickname', ?)", (NAME,))
        db.commit()
        db.close()
        _fake_exe(cases / "app.exe", NAME)
        code, lines = _check([cases], st)
        text = "\n".join(lines)
        assert code == 1, text
        for want in ("plain.txt", "utf16.txt", "patch.db.gz!patch.db", "bundle.zip!inner/readme.txt", "dict.db",
                     "app.exe!PYZ.pyz:secret_mod"):
            assert want in text, (want, text)
        assert NAME.lower() not in text.lower()  # 걸린 곳을 보일 때도 이름은 출력하지 않음
        # 바이트 그대로는 안 보이는지 (PYZ를 풀어 봐야 잡힌다는 것을 확인)
        assert NAME.encode() not in (cases / "app.exe").read_bytes()


def test_clean_and_missing_name():
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "ok.txt").write_text("깨끗함", encoding="utf-8")
        assert _check([d / "ok.txt"], _settings(d))[0] == 0
        none = d / "none.json"
        none.write_text("{}", encoding="utf-8")
        assert _check([d / "ok.txt"], none)[0] == 3  # 이름이 없으면 그냥 지나가지 않음
        assert pc.check([d / "ok.txt"], none, out=lambda m: None, allow_no_name=True) == 0
        assert _check([d / "없는파일.txt"], _settings(d))[0] == 2


def test_outgoing_commits():
    """나가는 커밋: 메시지·파일 내용·파일 이름 모두. pre-push 입력에서 범위를 고르는 것까지."""
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        st = _settings(d)
        repo = d / "repo"
        repo.mkdir()

        def g(*a):
            return subprocess.run(["git", "-c", f"safe.directory={repo.as_posix()}", "-C", str(repo),
                                   "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a],
                                  capture_output=True, check=True, text=True).stdout.strip()
        g("init", "-q")
        (repo / "a.txt").write_text("처음", encoding="utf-8")
        g("add", ".")
        g("commit", "-q", "-m", "first")
        base = g("rev-parse", "HEAD")
        (repo / "b.txt").write_text(f"대사 속 {NAME}", encoding="utf-8")
        g("add", ".")
        g("commit", "-q", "-m", "content leak")
        (repo / f"{NAME}.txt").write_text("이름만 경로에", encoding="utf-8")
        g("add", ".")
        g("commit", "-q", "-m", "path leak")
        g("commit", "-q", "--allow-empty", "-m", f"msg {NAME}")
        head = g("rev-parse", "HEAD")
        lines = []
        code = pc.check_commits([[f"{base}..{head}"]], st, out=lines.append, repo=repo)
        text = "\n".join(lines)
        assert code == 1 and "b.txt" in text and "경로" in text and "메시지" in text, text
        assert NAME.lower() not in text.lower()
        assert pc.check_commits([[base]], st, out=lambda m: None, repo=repo) == 0  # 이름 없는 첫 커밋만
        # pre-push 입력: 원격에 있던 가지 → base..head, 새 가지 → 원격에 없는 커밋 전부
        revs = pc.pre_push_revs([f"refs/heads/main {head} refs/heads/main {base}"], repo)
        assert revs == [[f"{base}..{head}"]], revs
        revs = pc.pre_push_revs([f"refs/heads/x {head} refs/heads/x {pc.ZERO}",
                                 f"(delete) {pc.ZERO} refs/heads/y {base}"], repo)
        assert revs == [[head, "--not", "--remotes"]], revs


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"통과 {name}")
            except AssertionError as e:
                failed += 1
                print(f"실패 {name}: {e}")
    sys.exit(1 if failed else 0)
