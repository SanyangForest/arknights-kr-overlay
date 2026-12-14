"""PC 오버레이 배포판 만들기: 파이썬 없이 압축만 풀어 쓰는 폴더 + zip (친구에게 공유용).

  python build_pc.py            → dist/ak-kr-overlay/ 와 dist/ak-kr-overlay-pc-<버전>.zip
  python build_pc.py --no-zip   폴더만

PyInstaller로 overlay/overlay_app.pyw를 exe로 묶고(.venv에 pyinstaller 필요), 실행에 필요한 데이터만 옆에 복사한다.
폴더 구성은 overlay/paths.py 설명과 같다 (data/pc.db, models/, user/, _internal/app/).
data/pc.db는 마지막으로 올린 판(tmp/published/pc-<판>.db, update.json "pc")이 있으면 그것을 넣어 받은 사람이
자동 업데이트로 패치만 받게 하고, 없으면 out/에서 새로 묶는다 (그러면 첫 업데이트 때 전체를 받음).

넣지 않는 것 (개인 정보·라이선스):
  - overlay/settings.json(박사 이름), 로그, captures/, overlay/data/(보유 오퍼레이터·창고·낱말장)
  - MAA 아이템 템플릿(AGPL): 창고 인식은 꺼진 채로 나감
  - 학습용 도구·녹화 화면 (tools/ocrtrain)
다 묶은 뒤
  - 한글과 띄어쓰기가 든 임시 경로에 복사해 --selftest로 글자 그림·사전·스토리·OCR이 붙는지 확인한다 (0.2는 폴더 이름이
    한글이라 cv2.imread가 홈 화면 글자 그림 6개를 모두 못 읽었는데, 개발 PC에서만 시험해 몰랐다).
  - privacy_check.py로 폴더와 zip(exe 속 PYZ 모듈까지)을 검사한다. 코드 설명문 예시에 들어간 박사 이름이 exe에 묶여
    나간 적이 있어서다.
둘 중 하나라도 걸리면 0이 아닌 코드로 끝나니 그 결과물은 나눠 주지 않는다.
user/settings.json은 넣지 않는다 (앱이 처음 켤 때 만듦). 넣으면 새 판을 덮어 풀 때 설정이 처음으로 돌아간다.
"""

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OV = ROOT / "overlay"
DIST = ROOT / "dist"
NAME = "ak-kr-overlay"  # zip 안 최상위 폴더. 0.2까지 '명방한글오버레이' (한글 경로 문제로 영문으로 바꿈)
EXE = "ak-kr-overlay"
VENV_PY = ROOT / ".venv" / "Scripts" / "python.exe"
CODE_FILES = ["screens.json", "ocr_aliases.tsv", "marquee.tsv", "planner_template.html", "templates"]
PUB = ROOT / "tmp" / "published"
FONT = Path("C:/Windows/Fonts/NotoSansKR-VF.ttf")
RAPID = ROOT / ".venv" / "Lib" / "site-packages" / "rapidocr_onnxruntime"
RAPID_MODULES = [f"{pkg}.{mod}" for pkg, mods in (("ch_ppocr_v3_det", ("text_detect", "utils")),
                                                  ("ch_ppocr_v3_rec", ("text_recognize", "utils")),
                                                  ("ch_ppocr_v2_cls", ("text_cls", "utils"))) for mod in mods]
README = """명일방주 한국어 오버레이 (중국 서버 PC판용)
==========================================

중국 서버(bilibili) 명일방주 PC판 화면의 중국어를 읽어 그 자리에 한국어를 덮어 그립니다.
번역은 한국 서버의 공식 문장을 씁니다. 한국 서버에 아직 없는 이벤트·문구는 직접 번역했습니다 (AI(Claude)의 도움을 받음).

하지 않는 것: 게임 파일·메모리를 건드리지 않고, 게임에 입력(클릭·키)을 보내지 않습니다. 화면을 찍어 읽기만 합니다.
그래도 게임사가 허락한 프로그램은 아니므로 쓰는 것은 본인 판단입니다.

쓰는 법
  1. 압축을 아무 폴더에나 풉니다 (예: D:\\ak-kr-overlay). 경로에 한글·띄어쓰기가 있어도 됩니다.
  2. ak-kr-overlay.exe 를 실행하면 작업 표시줄 오른쪽 트레이에 '한' 아이콘이 생기고 '켜졌어요' 알림이 뜹니다.
  3. 게임을 '창 모드'로 켜면 저절로 번역이 시작됩니다.
     - F9: 번역 표시 켜기/끄기    F10: 끄기   (게임 창이 맨 앞일 때만 듣습니다)
     - 트레이 아이콘 오른쪽 클릭: 메뉴. 둘째 줄에 앱 판·사전 판·OCR 장치(GPU/CPU)가 보입니다.
  4. 트레이 메뉴 '박사 이름 설정'에 게임 속 박사 이름을 넣으면 대사 속 이름도 맞춰 번역합니다.
  5. 사전은 켤 때와 6시간마다 저절로 업데이트를 확인합니다 (바뀐 부분만, 보통 수십 KB).
     받으면 알림이 뜨고, 트레이 메뉴 '다시 시작해서 사전 업데이트 적용' 또는 다음 실행 때 적용됩니다.
     새 프로그램 버전이 나오면 알려 주기만 합니다 (트레이 메뉴 '새 버전 받기').
     새 버전 zip은 지금 폴더에 덮어 풀면 됩니다. 설정·기록(user 폴더)은 그대로 남습니다.
     (0.2에서 옮길 때만: 0.2는 폴더 이름이 '명방한글오버레이'였으니, 그 안의 user 폴더를 새 폴더로 복사하면 설정이 이어집니다)

트레이 메뉴
  - 한국어판처럼 그리기: 켜면 중국어 글자를 지우고 그 자리에 한국어를 씁니다. 끄면 예전처럼 상자로 덮습니다.
  - 방송·화면 공유에 보이기: OBS·디스코드 화면 공유에 번역이 보이게 합니다.
    켜면 관리자 권한으로 다시 켜집니다 (확인 창 한 번). 게임이 관리자 권한으로 돌아 그래야 게임 창만 따로 찍을 수 있습니다.
  - 육성 계산기 열기: 오퍼레이터 목록 화면을 넘겨 보면 기록된 보유 오퍼레이터로 육성 재료를 계산합니다.
    이 판에는 창고 인식이 없어 보유 재료는 0으로 계산합니다.

기능
  - 스토리 따라가기: 대사가 한 글자씩 나오는 중에도 그 대사 전체의 공식 번역을 바로 보여 줍니다.
  - 공개모집 확정 조합, 스테이지 드롭 정보(펭귄 물류 통계), 보유 오퍼레이터 표시.

요구 사항
  - Windows 10/11 64비트, DirectX 12 지원 그래픽카드 권장 (없으면 CPU로 느리게 동작)
  - 중국 서버 PC판 클라이언트(창 이름 明日方舟)만 지원합니다. 에뮬레이터(MuMu 등)와 전체 화면은 지원하지 않습니다.

문제가 생기면
  user 폴더의 overlay_app_log.txt (앞선 실행은 overlay_app_log.1~4.txt)와 트레이 메뉴 둘째 줄을
  https://github.com/SanyangForest/arknights-kr-overlay/issues 에 올려 주세요.
  로그에는 화면에서 읽은 글이 들어 있습니다. 올리기 전에 박사 이름 등 보이고 싶지 않은 내용이 없는지 확인해 주세요.
함께 묶은 프로그램·모델·글꼴의 라이선스는 제3자_고지.txt에 있습니다.
"""


NOTICES = """제3자 고지 (명일방주 한국어 오버레이 PC판에 함께 묶인 것)
=========================================================

이 프로그램은 아래 소프트웨어·자료를 고치지 않고 함께 묶었습니다. 각 라이선스 전문은 적힌 곳에 있습니다.

소프트웨어
  Python 3 (실행기)                PSF License                       https://docs.python.org/3/license.html
  Tcl/Tk (설정 창)                 Tcl/Tk License (BSD 계열)          https://www.tcl.tk/software/tcltk/license.html
  PyInstaller 부트로더             GPL-2.0-or-later + 부트로더 예외    https://pyinstaller.org
  RapidOCR (rapidocr-onnxruntime)  Apache-2.0                        https://github.com/RapidAI/RapidOCR
  ONNX Runtime (DirectML 판)       MIT                               https://github.com/microsoft/onnxruntime
    DirectML.dll은 onnxruntime-directml 패키지에 든 Microsoft 재배포 파일입니다.
  OpenCV (opencv-python)           Apache-2.0                        https://github.com/opencv/opencv-python
  NumPy                            BSD-3-Clause 외                   https://numpy.org
  Pillow                           MIT-CMU                           https://github.com/python-pillow/Pillow
  pystray 0.19.5 (트레이 아이콘)    LGPL-3.0                          https://github.com/moses-palmer/pystray
    고치지 않은 원본을 썼습니다. 원본 소스는 위 주소에 있습니다.
  pywin32                          PSF License                       https://github.com/mhammond/pywin32
  Shapely                          BSD-3-Clause                      https://github.com/shapely/shapely
  pyclipper                        MIT                               https://github.com/fonttools/pyclipper
  RapidFuzz                        MIT                               https://github.com/rapidfuzz/RapidFuzz
  PyYAML                           MIT                               https://github.com/yaml/pyyaml
  six                              MIT                               https://github.com/benjaminp/six
  Microsoft Visual C++ 런타임       Microsoft 재배포 가능 파일

모델·글꼴
  글자 읽기 모델(models/)은 PaddleOCR(PP-OCR) 모델을 명일방주 화면으로 더 학습한 것입니다.
                                   Apache-2.0                        https://github.com/PaddlePaddle/PaddleOCR
  Noto Sans KR                     SIL Open Font License 1.1         https://openfontlicense.org

자료
  게임의 글·이름과 한국 서버 공식 번역의 권리는 게임사(Hypergryph)와 한국 서비스사에 있습니다.
  한국 서버에 없는 글의 번역은 이 프로젝트가 직접 했습니다 (AI(Claude)의 도움을 받음).
  스테이지 드롭 정보: 펭귄 물류 통계 (https://penguin-stats.io)
"""


def run(cmd, **kw):
    print("$", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def pyinstaller(work):
    seps = []
    for name in CODE_FILES:
        src = OV / name
        seps += ["--add-data", f"{src};app/{name}" if src.is_dir() else f"{src};app"]
    if FONT.exists():
        seps += ["--add-data", f"{FONT};app/fonts"]
    run([VENV_PY, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--onedir",
         "--name", EXE, "--icon", OV / "app_icon.ico", "--paths", OV,
         "--distpath", work / "dist", "--workpath", work / "build", "--specpath", work,
         "--collect-data", "rapidocr_onnxruntime", "--collect-binaries", "onnxruntime",
         # RapidOCR은 자기 폴더를 sys.path에 넣고 'ch_ppocr_v3_det' 같은 이름으로 불러온다: 그 이름 그대로 넣음
         "--paths", RAPID, *[x for m in RAPID_MODULES for x in ("--hidden-import", m)],
         "--hidden-import", "pystray._win32",
         # 학습·점검용 무거운 패키지가 딸려 들어가지 않게
         "--exclude-module", "paddle", "--exclude-module", "torch", "--exclude-module", "matplotlib",
         *seps, OV / "overlay_app.pyw"], cwd=ROOT)
    return work / "dist" / EXE


VC_DLLS = ["msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "vcruntime140.dll", "vcruntime140_1.dll", "concrt140.dll"]


def _version(path):
    import win32api
    try:
        info = win32api.GetFileVersionInfo(str(path), "\\")
        ms, ls = info["FileVersionMS"] & 0xFFFFFFFF, info["FileVersionLS"] & 0xFFFFFFFF
        return (ms >> 16, ms & 0xFFFF, ls >> 16)
    except Exception:  # noqa: BLE001
        return (0, 0, 0)


def newer_vc_runtime(internal):
    """PyInstaller가 파이썬 설치본의 옛 Visual C++ 런타임(14.28)을 넣는데, onnxruntime 1.24는 14.4 이상이 필요해
    'DLL 초기화 루틴을 실행할 수 없습니다'로 못 뜬다. 이 컴퓨터의 더 새 런타임(재배포 가능 파일)으로 바꾼다."""
    sys32 = Path("C:/Windows/System32")
    for name in VC_DLLS:
        src, dst = sys32 / name, internal / name
        if src.exists() and (not dst.exists() or _version(src) > _version(dst)):
            shutil.copy2(src, dst)
            print(f"Visual C++ 런타임 {name} → {'.'.join(map(str, _version(src)))}")


def pc_db():
    """넣을 사전 묶음: 마지막으로 올린 판이 있으면 그것, 없으면 out/에서 새로 (build_pcdb.py)."""
    upd = json.loads((ROOT / "update.json").read_text(encoding="utf-8")) if (ROOT / "update.json").exists() else {}
    ver = (upd.get("pc") or {}).get("version")
    published = PUB / f"pc-{ver}.db" if ver else None
    if published and published.exists():
        print(f"사전 묶음: 올린 판 {ver}")
        return published
    import build_pcdb
    out = build_pcdb.build(ROOT / "out" / "pc.db")
    print(f"사전 묶음: 올린 판이 없어 새로 묶음 ({out}) — 받은 사람은 첫 업데이트 때 전체를 받음")
    return out


def selftest_in_unicode_path(target):
    """받는 사람처럼 한글·띄어쓰기가 든 경로에 복사해 --selftest를 돌리고, 하나라도 안 붙으면 멈춘다."""
    import re
    import tempfile
    with tempfile.TemporaryDirectory(prefix="akkr_selftest_") as td:
        copy = Path(td) / "명방 한글 점검" / NAME
        shutil.copytree(target, copy)
        t = time.time()
        subprocess.run([str(copy / f"{EXE}.exe"), "--selftest", "--quiet"], timeout=300, check=False)
        out = copy / "user" / "selftest.txt"
        report = out.read_text(encoding="utf-8") if out.exists() else ""
        print(f"한글 경로 점검 ({time.time() - t:.0f}초):\n  " + "\n  ".join(report.splitlines()))
        tpl = re.search(r"글자 그림: (\d+)/(\d+)", report)
        dic = re.search(r"사전 ([\d,]+)개", report)
        problems = [what for what, bad in (
            ("점검 결과 없음", not report),
            ("글자 그림", not tpl or tpl[1] != tpl[2] or tpl[2] == "0"),
            ("사전", not dic or int(dic[1].replace(",", "")) < 100_000),
            ("스토리 대본", "스토리 대본: 있음" not in report),
            ("OCR", "ExecutionProvider" not in report),
            ("설정 파일 없음", report and not (copy / "user" / "settings.json").exists()),
        ) if bad]
        if problems:
            sys.exit(f"한글 경로 점검 실패: {', '.join(problems)}. 이 결과물은 나눠 주면 안 됩니다.")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-zip", action="store_true")
    ap.add_argument("--pcdb", type=Path, help="넣을 사전 묶음 (publish_update.py가 이번에 올리는 판을 넘김)")
    a = ap.parse_args()
    work = ROOT / "tmp" / "build_pc"
    built = pyinstaller(work)
    target = DIST / NAME
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(built, target)
    newer_vc_runtime(target / "_internal")
    data = target / "data"
    data.mkdir()
    shutil.copy2(a.pcdb or pc_db(), data / "pc.db")
    models = target / "models"
    models.mkdir()
    cur = json.loads((ROOT / "tools" / "ocr_models" / "current.json").read_text(encoding="utf-8"))
    shutil.copytree(ROOT / "tools" / "ocr_models" / cur["rec"], models / cur["rec"])
    (models / "current.json").write_text(json.dumps({"rec": cur["rec"]}, ensure_ascii=False, indent=1), encoding="utf-8")
    (target / "읽어보기.txt").write_text(README, encoding="utf-8-sig")
    (target / "제3자_고지.txt").write_text(NOTICES, encoding="utf-8-sig")
    selftest_in_unicode_path(target)
    size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file()) / 1e6
    print(f"폴더: {target} ({size:.0f}MB)")
    if not a.no_zip:
        sys.path.insert(0, str(OV))
        from updater import APP_VERSION
        # 파일 이름은 영문: GitHub 릴리스가 한글 파일 이름을 지워 '-pc-….zip'이 됐음
        z = shutil.make_archive(str(DIST / f"ak-kr-overlay-pc-{APP_VERSION}"), "zip", DIST, NAME)
        print(f"압축: {z} ({Path(z).stat().st_size / 1e6:.0f}MB)")
    # 결과물에 박사 이름이 들어가지 않았는지 (zip을 만들었으면 zip이 폴더 내용을 모두 담으므로 zip만 봄)
    import privacy_check
    code = privacy_check.check([Path(z)] if not a.no_zip else [target])
    if code:
        sys.exit("개인정보 검사에 걸려(또는 못 읽어) 이 결과물은 나눠 주면 안 됩니다. 위 파일에서 박사 이름을 뺀 뒤 다시 묶으세요.")


if __name__ == "__main__":
    main()
