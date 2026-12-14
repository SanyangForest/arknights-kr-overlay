"""배포물 개인정보 검사: 올리거나 나눠 줄 파일에 박사 이름(overlay/settings.json의 nickname)이 들어 있는지 찾는다.

공개 릴리스의 폰 사전(meta.nickname), PC exe(PYZ 안 모듈의 설명문), 압축 속 파일로 이름이 실제로 새어 나갔는데
막는 검사가 없었다. 그래서 배포 스크립트(publish_update.py, build_pc.py)가 올리기·묶기 전에 이 검사를 돌린다.

  python privacy_check.py 경로 [경로 ...]            파일·폴더 (폴더는 안의 파일 전부)
  python privacy_check.py --settings 설정.json 경로   다른 설정 파일의 이름으로
  python privacy_check.py --git "@{u}..HEAD"          아직 안 올린 커밋 (메시지·작성자, 새로 생기거나 바뀐 파일 내용·경로)
  python privacy_check.py --install-hook              git push 전에 나가는 커밋을 검사하는 pre-push 훅을 깐다
  (훅이 부르는 꼴: --pre-push. 과거에 이름이 실제로 샌 길이 커밋이었는데 push에는 검사가 없었다)

- 기준 이름은 settings.json에서 메모리로만 읽고 어디에도 출력하지 않는다. 걸린 곳은 파일(과 압축 속 경로)과 개수만 보이고,
  경로에 이름이 들어 있으면 그 부분도 ***로 가린다.
- ASCII 글자는 대소문자를 무시하고, UTF-8과 UTF-16LE 두 가지로 찾는다 (SQLite·JSON·파이썬 코드는 UTF-8, 윈도 리소스는 UTF-16).
- 풀어서 보는 것: .gz, .zip/.apk/.jar(안의 파일도 같은 규칙으로), PyInstaller exe(CArchive 항목과 그 안 PYZ의 모듈마다).
  압축된 채로는 이름이 바이트로 안 보이기 때문이다. SQLite는 파일 바이트를 그대로 본다 (지운 값이 남은 빈 자리까지 보려고).
- 끝 코드: 0 깨끗함, 1 걸림, 2 못 읽은 파일이 있음 (검사를 못 했으니 실패로 친다),
  3 기준 이름이 없음 (찾을 것이 없어 지나가던 것을 실패로 바꿈. --allow-no-name으로만 통과)
"""

import argparse
import gzip
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SETTINGS = ROOT / "overlay" / "settings.json"
CHUNK = 16 << 20  # 큰 사전(수백 MB)도 메모리에 한꺼번에 올리지 않고 이만큼씩 읽는다
ZIP_EXT = (".zip", ".apk", ".aab", ".jar")
ZERO = "0" * 40
HOOK = """#!/bin/sh
# 박사 이름이 든 커밋은 올리지 않는다 (privacy_check.py --install-hook이 깖. 저장소에는 없는 파일)
# git은 훅을 작업 폴더 맨 위에서 부른다 (git rev-parse는 safe.directory 설정이 없으면 실패해 쓰지 않음)
top="$(pwd)"
exec "$top/.venv/Scripts/python.exe" "$top/privacy_check.py" --pre-push "$@"
"""


def load_name(settings: Path = SETTINGS) -> str:
    """검사 기준 이름 (없으면 빈 문자열). 값은 돌려주기만 하고 출력하지 않는다."""
    if not settings.exists():
        return ""
    return (json.loads(settings.read_text(encoding="utf-8-sig")).get("nickname") or "").strip()


class Scanner:
    def __init__(self, name: str, out=print):
        # bytes.lower()는 ASCII 글자만 바꾸므로, 찾을 말과 읽은 바이트를 똑같이 낮추면 UTF-8·UTF-16LE 모두 대소문자를 무시한다
        self.pats = [p for p in dict.fromkeys((name.encode("utf-8").lower(), name.encode("utf-16-le").lower())) if p]
        self.keep = max(len(p) for p in self.pats) - 1
        self._mask = re.compile(re.escape(name), re.I)
        self.out = out
        self.hits: list[tuple[str, int]] = []
        self.errors: list[tuple[str, str]] = []
        self.scanned = 0

    def show(self, label: str) -> str:
        return self._mask.sub("***", label)

    def count_stream(self, read) -> int:
        """read(n)으로 읽히는 바이트에서 찾은 개수. 조각 경계에 걸친 것도 한 번만 센다."""
        tail, n = b"", 0
        while True:
            chunk = read(CHUNK)
            if not chunk:
                return n
            buf = tail + chunk.lower()
            for p in self.pats:
                # tail 안에서 끝나는 것은 앞 조각에서 이미 셌다
                n += buf.count(p, max(0, len(tail) - len(p) + 1))
            tail = buf[-self.keep:]

    def record(self, label: str, n: int):
        self.scanned += 1
        if n:
            self.hits.append((label, n))

    def error(self, label: str, e: Exception):
        self.errors.append((label, f"{type(e).__name__}: {self.show(str(e))[:120]}"))

    # ---------------------------------------------------------------- 파일·압축

    def scan_path(self, path: Path, label: str, raw: bool = True):
        """파일 하나: 바이트 그대로 세고, 압축·exe면 풀어서 안도 센다."""
        try:
            if raw:
                with open(path, "rb") as f:
                    self.record(label, self.count_stream(f.read))
            low = path.name.lower()
            if low.endswith(".gz"):
                with gzip.open(path, "rb") as f:
                    self.record(f"{label}!{path.name[:-3]}", self.count_stream(f.read))
            elif low.endswith(ZIP_EXT):
                self.scan_zip(path, label)
            elif low.endswith(".exe"):
                self.scan_pyinstaller(path, label)
        except Exception as e:  # noqa: BLE001  못 읽은 파일은 검사 실패로 남긴다
            self.error(label, e)

    def scan_zip(self, path: Path, label: str):
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if info.is_dir():
                    continue
                inner = f"{label}!{info.filename}"
                with z.open(info) as f:
                    self.record(inner, self.count_stream(f.read))
                if info.filename.lower().endswith((".gz", ".exe", *ZIP_EXT)):
                    # 압축 속 압축·exe는 임시 파일로 꺼내 같은 규칙으로 (바이트 그대로는 위에서 셌음)
                    with tempfile.TemporaryDirectory(prefix="akkr_priv_") as td:
                        tmp = Path(td) / Path(info.filename).name
                        with z.open(info) as f, open(tmp, "wb") as g:
                            shutil.copyfileobj(f, g)
                        self.scan_path(tmp, inner, raw=False)

    def count_bytes(self, data: bytes) -> int:
        it = iter((data,))
        return self.count_stream(lambda _n: next(it, b""))

    def scan_pyinstaller(self, path: Path, label: str):
        """PyInstaller exe: 묶인 항목(CArchive)과 PYZ 속 모듈은 zlib으로 압축돼 있어 풀어서 본다."""
        try:
            from PyInstaller.archive.readers import PKG_ITEM_PYZ, CArchiveReader
        except ImportError as e:
            self.error(label, e)  # exe 속을 못 보면 깨끗하다고 할 수 없다
            return
        try:
            ca = CArchiveReader(str(path))
        except Exception:  # noqa: BLE001  PyInstaller로 만든 exe가 아님 (바이트 그대로는 이미 셌음)
            return
        for name, entry in ca.toc.items():
            if entry[-1] == PKG_ITEM_PYZ:
                pyz = ca.open_embedded_archive(name)
                for mod in pyz.toc:
                    data = pyz.extract(mod, raw=True)  # raw: 풀기만 하고 코드 객체로 바꾸지 않은 바이트 (문자열은 UTF-8)
                    self.record(f"{label}!{name}:{mod}", self.count_bytes(data or b""))
                continue
            data = ca.extract(name) or b""
            self.record(f"{label}!{name}", self.count_bytes(data))
            if name.lower().endswith((".gz", *ZIP_EXT)):
                with tempfile.TemporaryDirectory(prefix="akkr_priv_") as td:
                    tmp = Path(td) / Path(name).name
                    tmp.write_bytes(data)
                    self.scan_path(tmp, f"{label}!{name}", raw=False)

    def scan_named_bytes(self, data: bytes, name: str, label: str):
        """메모리에 있는 파일 내용 (git blob): 바이트 그대로, 압축·exe면 임시 파일로 꺼내 안까지."""
        self.record(label, self.count_bytes(data))
        if name.lower().endswith((".gz", ".exe", *ZIP_EXT)):
            with tempfile.TemporaryDirectory(prefix="akkr_priv_") as td:
                tmp = Path(td) / Path(name).name
                tmp.write_bytes(data)
                self.scan_path(tmp, label, raw=False)

    def scan_commits(self, shas, repo: Path = ROOT):
        """커밋들: 커밋 개체(메시지·작성자), 그 커밋에서 새로 생기거나 바뀐 파일의 경로와 내용."""
        blobs = {}  # blob sha → (경로, 처음 본 커밋)
        for c in shas:
            self.record(f"커밋 {c[:10]} (메시지·작성자)", self.count_bytes(git(repo, "cat-file", "commit", c)))
            # -m: 합치기 커밋도 부모마다 비교. -z: 경로를 그대로 (한글 경로가 따옴표·8진수로 바뀌지 않게)
            parts = git(repo, "diff-tree", "-r", "-m", "--root", "--no-commit-id", "--no-renames", "-z", c).split(b"\0")
            for meta, path in zip(parts[0::2], parts[1::2]):
                fields = meta.split()
                if len(fields) < 5 or fields[4] == b"D" or set(fields[3].decode()) == {"0"}:
                    continue  # 지운 파일·서브모듈 자리
                p = path.decode("utf-8", "replace")
                self.record(f"커밋 {c[:10]} 경로 {p}", self.count_bytes(path))
                blobs.setdefault(fields[3].decode(), (p, c))
        for sha, data in read_blobs(list(blobs), repo):
            p, c = blobs[sha]
            self.scan_named_bytes(data, p, f"커밋 {c[:10]}:{p}")

    def scan(self, target: Path):
        files = sorted(p for p in target.rglob("*") if p.is_file()) if target.is_dir() else [target]
        for p in files:
            try:
                label = p.resolve().relative_to(ROOT).as_posix()
            except ValueError:
                label = str(p)
            self.scan_path(p, label)


def git(repo: Path, *args, data: bytes | None = None) -> bytes:
    return subprocess.run(["git", "-c", f"safe.directory={Path(repo).as_posix()}", "-C", str(repo), *args],
                          input=data, capture_output=True, check=True).stdout


def read_blobs(shas, repo: Path = ROOT):
    """(sha, 내용)들. git cat-file --batch 한 번으로 (커밋이 많아도 파일마다 git을 띄우지 않게)."""
    if not shas:
        return
    buf = git(repo, "cat-file", "--batch", data=("\n".join(shas) + "\n").encode())
    i = 0
    for sha in shas:
        nl = buf.index(b"\n", i)
        head = buf[i:nl].split()
        if len(head) < 3:  # missing
            i = nl + 1
            continue
        size = int(head[2])
        yield sha, buf[nl + 1:nl + 1 + size]
        i = nl + 1 + size + 1


def commits_in(revs, repo: Path = ROOT):
    """rev-list 인자 묶음들 → 커밋 sha (겹치면 한 번)."""
    shas = []
    for r in revs:
        shas += git(repo, "rev-list", *r).decode().split()
    return list(dict.fromkeys(shas))


def pre_push_revs(lines, repo: Path = ROOT):
    """pre-push 훅 표준 입력('<로컬 ref> <로컬 sha> <원격 ref> <원격 sha>' 줄들) → 나가는 커밋을 고르는 rev-list 인자들.
    원격에 없던 가지이거나 원격 sha를 여기서 모르면(기록을 다시 써서 강제로 올림) 원격 어느 가지에도 없는 커밋 전부."""
    revs = []
    for ln in lines:
        f = ln.split()
        if len(f) < 4 or f[1] == ZERO:
            continue  # 가지 지우기
        known = f[3] != ZERO and subprocess.run(
            ["git", "-c", f"safe.directory={Path(repo).as_posix()}", "-C", str(repo), "cat-file", "-e", f[3] + "^{commit}"],
            capture_output=True).returncode == 0
        revs.append([f"{f[3]}..{f[1]}"] if known else [f[1], "--not", "--remotes"])
    return revs


def _start(settings, out, allow_no_name):
    """(Scanner 또는 None, 끝 코드). 기준 이름이 없으면 실패(3)로 친다: 이름 설정이 빠진 PC에서 그냥 통과하던 것을 막음."""
    name = load_name(settings)
    if name:
        return Scanner(name, out), None
    if allow_no_name:
        out(f"개인정보 검사: {settings}에 박사 이름이 없어 찾을 것이 없음 (--allow-no-name: 통과)")
        return None, 0
    out(f"개인정보 검사 실패: {settings}에 박사 이름(nickname)이 없어 검사할 수 없음. 이름을 넣거나, 정말 이름이 없는 "
        "PC면 --allow-no-name으로 다시")
    return None, 3


def check_commits(revs, settings: Path = SETTINGS, out=print, allow_no_name=False, repo: Path = ROOT) -> int:
    """rev-list 인자 묶음들이 고르는 커밋을 검사한다 (끝 코드는 check와 같음)."""
    s, code = _start(settings, out, allow_no_name)
    if s is None:
        return code
    shas = commits_in(revs, repo)
    s.scan_commits(shas, repo)
    return _report(s, out, f"커밋 {len(shas)}개, ")


def install_hook(repo: Path = ROOT) -> Path:
    hook = Path(git(repo, "rev-parse", "--git-path", "hooks").decode().strip())
    hook = (hook if hook.is_absolute() else Path(repo) / hook) / "pre-push"
    hook.write_text(HOOK, encoding="utf-8", newline="\n")
    return hook


def check(paths, settings: Path = SETTINGS, out=print, allow_no_name=False) -> int:
    """paths를 검사해 결과를 out으로 보이고 끝 코드(0 깨끗함, 1 걸림, 2 못 읽음, 3 기준 이름 없음)를 돌려준다."""
    s, code = _start(settings, out, allow_no_name)
    if s is None:
        return code
    missing = [p for p in map(Path, paths) if not p.exists()]
    for p in map(Path, paths):
        if p.exists():
            s.scan(p)
    for p in missing:
        s.errors.append((s.show(str(p)), "파일 없음"))
    return _report(s, out)


def _report(s: Scanner, out, what="") -> int:
    for label, n in s.hits:
        out(f"  걸림  {s.show(label)}  {n}곳")
    for label, why in s.errors:
        out(f"  못 읽음  {s.show(label)}  ({why})")
    total = sum(n for _, n in s.hits)
    out(f"개인정보 검사: {what}{s.scanned:,}곳(압축 속 포함) 중 박사 이름이 든 곳 {len(s.hits)}곳·{total}번"
        + (f", 못 읽은 곳 {len(s.errors)}" if s.errors else ""))
    return 1 if s.hits else 2 if s.errors else 0


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="*", type=Path)
    ap.add_argument("--settings", type=Path, default=SETTINGS)
    ap.add_argument("--allow-no-name", action="store_true", help="기준 이름이 없어도 통과 (이름을 쓰지 않는 PC)")
    ap.add_argument("--git", nargs="+", metavar="범위", help="이 rev-list 범위의 커밋을 검사 (예: @{u}..HEAD)")
    ap.add_argument("--pre-push", nargs="*", metavar="원격", help="pre-push 훅에서: 표준 입력의 나가는 커밋을 검사")
    ap.add_argument("--install-hook", action="store_true")
    a = ap.parse_args(argv)
    if a.install_hook:
        print(f"pre-push 훅을 깔았음: {install_hook()}")
        return 0
    if a.pre_push is not None:
        revs = pre_push_revs(sys.stdin.read().splitlines())
        code = check_commits(revs, a.settings, allow_no_name=a.allow_no_name) if revs else 0
        if code:
            print("push를 막았습니다: 위 커밋에서 박사 이름을 뺀 뒤 다시 올리세요 (git commit --amend 또는 기록 다시 쓰기).")
        return code
    if a.git:
        return check_commits([r.split() for r in a.git], a.settings, allow_no_name=a.allow_no_name)
    if not a.paths:
        ap.error("검사할 경로, --git, --pre-push, --install-hook 중 하나가 필요합니다")
    return check(a.paths, a.settings, allow_no_name=a.allow_no_name)


if __name__ == "__main__":
    sys.exit(main())
