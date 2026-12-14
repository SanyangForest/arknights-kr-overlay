"""명일방주 한국어 오버레이 앱: 콘솔 창 없이 트레이 아이콘으로 켜고 끈다.

바탕화면 아이콘(make_shortcut.py가 만듦)이나 'pythonw overlay_app.pyw'로 실행한다.
- 게임(明日方舟 창)이 켜질 때까지 기다렸다가 오버레이를 띄우고, 게임을 끄면 다시 기다린다.
- 트레이 아이콘: 왼쪽 클릭 = 번역 표시 켜기/끄기. 오른쪽 클릭 메뉴 = 방송·화면 공유에 보이기, 한국어판처럼 그리기,
  육성 계산기, 점검 기록, 기록 폴더 열기, 종료.
  방송·화면 공유에 보이기는 settings.json(show_in_capture)에 저장해 다음 실행에도 쓴다.
- 단축키 F9(표시 켜기/끄기), F10(앱 종료)도 그대로 쓴다 (게임 창이 맨 앞일 때만).
- 출력과 오류는 overlay_app_log.txt에 남는다 (콘솔 창이 없으므로). 앞선 실행 것은 overlay_app_log.1~4.txt로 남기고,
  파이썬 밖에서 죽어도(DLL 등) 그 순간의 호출 순서를 같은 파일에 남긴다 (faulthandler).
"""

import faulthandler
import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path

import datastore
import paths

HERE = Path(__file__).resolve().parent
paths.USER.mkdir(parents=True, exist_ok=True)
LOG = paths.USER / "overlay_app_log.txt"
LOG_KEEP = 5  # 이번 실행 + 앞선 4번 (관리자 권한으로 다시 켜면 한 번에 둘씩 쓰므로 넉넉히)


def open_app_log():
    """앞선 실행의 로그를 .1, .2 …로 밀어 두고 새로 연다 (예전에는 실행마다 지워 문제를 알려 줄 근거가 남지 않았음).
    다른 프로세스가 아직 쓰는 중이라 밀지 못하면(업데이트 적용으로 다시 켤 때) 이어 쓴다."""
    mode = "w"
    try:
        held = LOG.with_name("overlay_app_log.prev.txt")
        if LOG.exists():
            LOG.replace(held)  # 이게 안 되면(붙잡혀 있음) 아무것도 밀지 않고 이어 씀
        for i in range(LOG_KEEP - 1, 1, -1):
            src = LOG.with_name(f"overlay_app_log.{i - 1}.txt")
            if src.exists():
                src.replace(LOG.with_name(f"overlay_app_log.{i}.txt"))
        if held.exists():
            held.replace(LOG.with_name("overlay_app_log.1.txt"))
    except OSError:
        mode = "a"
    f = open(LOG, mode, encoding="utf-8", buffering=1)
    f.write(f"=== {time.strftime('%Y-%m-%d %H:%M:%S')} 시작 (pid {os.getpid()}) {' '.join(sys.argv[1:])}\n")
    return f


sys.stdout = sys.stderr = open_app_log()
faulthandler.enable(sys.stderr)

import ctypes

import pystray
import win32api
import win32event
import winerror
from PIL import Image, ImageDraw, ImageFont

import overlay
import updater
from matcher import Matcher

DICT = datastore.dict_path()  # 개발: out/dict_zh_ko.json, 배포판: data/pc.db
CAPTURES = paths.CAPTURES
SETTINGS = paths.SETTINGS
TITLE = "명일방주 한국어 오버레이"
# 처음 켤 때 user/settings.json이 없으면 이것으로 만든다. 배포 zip에는 settings.json을 넣지 않는다
# (0.2까지는 넣어서, 새 판을 같은 폴더에 덮어 풀면 박사 이름 등 설정이 처음으로 돌아갔음)
DEFAULT_SETTINGS = {"_설명": "nickname: 게임 속 박사 이름(트레이 메뉴 '박사 이름 설정'). render_style: natural(한국어판처럼) / "
                            "box(상자로 덮기). auto_update: 사전 자동 업데이트",
                    "nickname": "", "show_in_capture": False, "render_style": "natural", "auto_update": True}
GAME_WAIT_NOTE = 60  # 켠 뒤 이만큼(초) 게임 창을 못 찾으면 안내 알림 (한 번)


def ensure_settings():
    if not SETTINGS.exists():
        SETTINGS.write_text(json.dumps(DEFAULT_SETTINGS, ensure_ascii=False, indent=1), encoding="utf-8")


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except OSError:
        return False


def message(text, error=False):
    ctypes.windll.user32.MessageBoxW(None, text, TITLE, 0x10 if error else 0x40)


def make_icon(size=64):
    """트레이·바탕화면 아이콘: 남색 둥근 사각형에 '한'."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((1, 1, size - 2, size - 2), radius=size // 5, fill=(28, 44, 78, 255))
    font = ImageFont.truetype(overlay.SNAPSHOT_FONT, int(size * 0.6))
    d.text((size / 2, size / 2), "한", font=font, fill="white", anchor="mm")
    return img


INTERVALS = (0.2, 0.4, 0.7, 1.0, 1.5)  # 트레이 '화면 읽기 간격' (초)
# 자동 업데이트 시각 (초): 켠 뒤 첫 확인, 그 뒤 간격, 미룬 동안 게임 창을 보는 간격, 게임이 꺼진 뒤 이만큼 안 켜져야 받음
UPDATE_FIRST, UPDATE_EVERY, GAME_POLL, GAME_GONE_FOR = 20, 6 * 3600, 30, 60


class App:
    def __init__(self):
        self.quit = threading.Event()
        self.overlay = None
        self.visible = True
        self.record_dir = None
        self.show_in_capture = bool(self.load_settings().get("show_in_capture"))
        self.natural = self.load_settings().get("render_style", "natural") == "natural"
        self.capture_note = None
        self.status = "시작하는 중"
        self.restart = False       # 업데이트 적용을 위해 끝난 뒤 다시 켬
        self.elevate = False       # 다시 켤 때 관리자 권한으로 (방송 보이기를 켬)
        self.dict_version = datastore.version() if datastore.USE_PCDB else "개발용"
        self.ocr_device = None     # 'GPU' / 'CPU' (오버레이가 처음 뜬 뒤 앎)
        self.update_note = None    # "사전 판 … 받음 (다시 켜면 적용)" 등
        self.new_app = None        # 새 앱 버전 정보 (update.json pc_app)
        self.wake = threading.Event()   # 업데이트 스레드 깨우기 ('업데이트 확인' 메뉴, 종료)
        self.manual_check = False       # '업데이트 확인' 메뉴를 눌렀음 (업데이트 스레드가 처리)
        M = pystray.MenuItem
        self.settings_open = False
        self.icon = pystray.Icon("ak_kr_overlay", make_icon(), TITLE, menu=pystray.Menu(
            M(lambda item: self.status, None, enabled=False),
            M(lambda item: self.info_line(), None, enabled=False),
            pystray.Menu.SEPARATOR,
            M("설정… (글자 크기·화면 읽기 간격·방송 보이기 등)", self.on_settings),
            M("번역 표시 (F9)", self.on_toggle, checked=lambda item: self.is_visible(), default=True),
            M(lambda item: "방송·화면 공유에 보이기" + (f" ({self.capture_note})" if self.capture_note else ""),
              self.on_capture, checked=lambda item: bool(self.load_settings().get("show_in_capture"))),
            M("한국어판처럼 그리기 (원문 지우기)", self.on_style,
              checked=lambda item: self.load_settings().get("render_style", "natural") == "natural"),
            M("화면 읽기 간격 (길수록 게임 부담↓, 번역은 늦게)", pystray.Menu(*[
                M(f"{v}초", self.interval_setter(v), radio=True, checked=lambda item, v=v: self.interval() == v)
                for v in INTERVALS])),
            M("육성 계산기 열기", self.on_planner),
            M(lambda item: "박사 이름 설정" + ("" if self.load_settings().get("nickname") else " (안 함)"), self.on_nickname),
            M("점검 기록 (화면 저장)", self.on_record, checked=lambda item: self.record_dir is not None),
            M("기록 폴더 열기", lambda: os.startfile(self.record_dir or CAPTURES)),
            pystray.Menu.SEPARATOR,
            M(lambda item: "업데이트 확인" + (f" ({self.update_note})" if self.update_note else ""), self.on_check_update,
              visible=lambda item: datastore.USE_PCDB),
            M("다시 시작해서 사전 업데이트 적용", self.on_restart, visible=lambda item: updater.PENDING.exists()),
            M(lambda item: f"새 버전 받기 ({self.new_app['version']})" if self.new_app else "", self.on_new_app,
              visible=lambda item: self.new_app is not None),
            pystray.Menu.SEPARATOR,
            M("종료 (F10)", self.on_quit),
        ))

    def is_visible(self):
        return self.overlay.visible if self.overlay else self.visible

    def info_line(self):
        """트레이 둘째 줄·설정 창 위: 앱 판, 사전 판, OCR 장치 (문제를 알려 줄 때 이 줄을 같이 보내 달라고 함)."""
        dev = self.ocr_device or "확인 전"
        return f"앱 {updater.APP_VERSION} · 사전 {self.dict_version or '없음'} · OCR {dev}"

    def set_status(self, text):
        if text == self.status:
            return
        self.status = text
        self.icon.title = f"{TITLE} - {text}"
        self.icon.update_menu()
        print(text, flush=True)

    # 메뉴 동작은 트레이 스레드에서 불리므로 오버레이(Tk)에는 큐로만 전한다
    def on_toggle(self):
        self.visible = not self.is_visible()
        if self.overlay:
            self.overlay.events.put(("toggle", None))

    @staticmethod
    def load_settings():
        try:
            return json.loads(SETTINGS.read_text(encoding="utf-8-sig"))  # 메모장으로 고치면 BOM이 붙음
        except (OSError, ValueError):
            return {}

    def on_capture(self):
        """OBS·디스코드 화면 공유에 번역 상자가 보이게 (게임 창만 따로 찍어 읽음)."""
        self.show_in_capture = not bool(self.load_settings().get("show_in_capture"))
        settings = self.load_settings()
        settings["show_in_capture"] = self.show_in_capture
        SETTINGS.write_text(json.dumps(settings, ensure_ascii=False, indent=1), encoding="utf-8")
        if self.overlay:
            self.overlay.events.put(("show_in_capture", self.show_in_capture))
        self.maybe_elevate()

    def maybe_elevate(self):
        """방송 보이기를 켰는데 관리자 권한이 아니면 관리자 권한으로 다시 켠다 (UAC 확인 한 번).
        게임이 관리자 권한으로 돌면 일반 권한으로는 게임 창만 따로 찍지 못한다. 켤 때만 하던 것을 실행 중에도
        (0.2 읽어보기는 '관리자 권한으로 다시 켜짐'이라고 했지만 실행 중에 켜면 다시 켜지지 않았음)."""
        if not self.load_settings().get("show_in_capture") or is_admin():
            return
        self.icon.notify("방송·화면 공유에 보이게 하려고 관리자 권한으로 다시 켤게요 (확인 창이 한 번 떠요).", TITLE)
        self.elevate = True
        self.on_restart()

    def interval(self):
        return float(self.load_settings().get("capture_interval", 0.2))

    def interval_setter(self, value):
        def set_interval():
            settings = self.load_settings()
            settings["capture_interval"] = value
            SETTINGS.write_text(json.dumps(settings, ensure_ascii=False, indent=1), encoding="utf-8")
            if self.overlay:
                self.overlay.events.put(("interval", value))
        return set_interval

    def on_style(self):
        """그리는 방식: 원문 글자를 지우고 그 자리에 한국어를 씀(한국어판처럼) ↔ 배경색 상자로 덮음 (예전 방식)."""
        self.natural = self.load_settings().get("render_style", "natural") != "natural"
        style = "natural" if self.natural else "box"
        settings = self.load_settings()
        settings["render_style"] = style
        SETTINGS.write_text(json.dumps(settings, ensure_ascii=False, indent=1), encoding="utf-8")
        if self.overlay:
            self.overlay.events.put(("style", style))

    # ------------------------------------------------------------ 자동 업데이트 (배포판만)

    def game_running(self):
        """게임 창이 있음 (오버레이가 붙어 있거나 overlay.find_game_window가 찾음). 이때는 업데이트 받기·적용을 미룬다."""
        return self.overlay is not None or bool(overlay.find_game_window())

    def _sleep(self, seconds):
        """seconds만큼 쉰다 ('업데이트 확인' 메뉴·종료로 깨어남). 종료면 True."""
        self.wake.wait(seconds)
        self.wake.clear()
        return self.quit.is_set()

    def _wait_game_closed(self):
        """게임이 꺼지고 GAME_GONE_FOR초 동안 다시 켜지지 않을 때까지 기다린다 (창만 보고 update.json은 다시 받지 않음).
        종료면 True. 그 사이 '업데이트 확인'을 누르면 바로 돌아간다 (확인 결과를 알려 주려고)."""
        gone_since = None
        while True:
            if self.game_running():
                gone_since = None
            elif gone_since is None:
                gone_since = time.monotonic()
            elif time.monotonic() - gone_since >= GAME_GONE_FOR:
                return False
            if self._sleep(GAME_POLL if gone_since is None else min(GAME_POLL, GAME_GONE_FOR)):
                return True
            if self.manual_check:
                return False

    def update_loop(self):
        """업데이트는 이 스레드 하나에서만 한다 (켠 뒤 잠시 있다가, 그 뒤로 6시간마다; settings.json auto_update가
        false면 '업데이트 확인' 메뉴를 눌렀을 때만). 게임이 켜져 있으면 update.json만 보고 받기·적용은 게임을 끈 뒤로 미룬다."""
        if self._sleep(UPDATE_FIRST):
            return
        manual = False  # '업데이트 확인'을 눌렀는데 게임 때문에 미룬 것도 게임을 끈 뒤 이어서 (auto_update가 false여도)
        while not self.quit.is_set():
            fresh, self.manual_check = self.manual_check, False
            manual = manual or fresh
            r = None
            if manual or self.load_settings().get("auto_update", True):
                r = self.check_update(quiet=not manual, tell_deferred=fresh)
            if r and r.get("deferred"):
                if self._wait_game_closed():
                    return
                continue
            manual = False
            if self._sleep(UPDATE_EVERY):
                return

    def check_update(self, quiet=False, tell_deferred=True):
        try:
            r = updater.check(log=lambda m: print(m, flush=True), defer=self.game_running)
        except Exception as e:  # noqa: BLE001 — 인터넷이 없거나 GitHub이 안 되면 다음에
            print(f"업데이트 확인 실패: {e}", flush=True)
            if not quiet or isinstance(e, updater.NoSpace):
                self.icon.notify(f"업데이트를 확인하지 못했어요: {e}", TITLE)
            return None
        if r.get("patch_error"):
            print(f"사전 패치 실패로 전체를 받음: {r['patch_error']}", flush=True)
        if r.get("deferred"):
            self.update_note = f"사전 {r['target']} 있음, 게임을 끈 뒤 받음"
            if not quiet and tell_deferred:
                self.icon.notify("새 사전이 있어요. 게임이 켜져 있어 게임을 끈 뒤에 받을게요.", TITLE)
        elif r["dict"]:
            self.update_note = f"사전 {r['dict']} 받음"
            self.icon.notify("사전 업데이트를 받았어요. 트레이 메뉴 '다시 시작해서 사전 업데이트 적용'이나 다음 실행 때 적용돼요.", TITLE)
        elif not quiet:
            self.update_note = "최신"
            self.icon.notify(f"사전이 최신이에요 (판 {r['current']}).", TITLE)
        if r["app"] and (not self.new_app or self.new_app.get("version") != r["app"].get("version")):
            self.new_app = r["app"]
            self.icon.notify(f"새 버전 {r['app']['version']}이 있어요. 트레이 메뉴 '새 버전 받기'에서 받을 수 있어요.", TITLE)
        self.icon.update_menu()
        return r

    def on_check_update(self):
        # 업데이트 스레드가 한다 (둘이 동시에 받지 않게)
        self.manual_check = True
        self.wake.set()

    def on_restart(self):
        self.restart = True
        self.on_quit()

    def on_new_app(self):
        if self.new_app:
            os.startfile(self.new_app.get("page") or self.new_app["url"])

    def on_capture_note(self, note):
        """오버레이가 알려 준 방송·화면 공유 상태. 안 되면 알림으로도 알린다."""
        self.capture_note = note
        self.icon.update_menu()
        if note and note.startswith("안 됨"):
            self.icon.notify(f"방송·화면 공유에 보이기 {note}", TITLE)

    def on_settings(self):
        """설정 창 (settings_window.py). 트레이 스레드에서 따로 Tk를 띄운다 (박사 이름 입력 창과 같은 방식). 하나만."""
        if self.settings_open:
            return
        self.settings_open = True
        before = bool(self.load_settings().get("show_in_capture"))

        def saved(changes):
            # 방송 보이기를 이번에 켰을 때만 (UAC를 거절해 일반 권한으로 도는 중이면 저장할 때마다 다시 켜지 않게)
            nonlocal before
            if changes.get("show_in_capture") and not before:
                self.maybe_elevate()
            before = bool(changes.get("show_in_capture"))

        def run():
            try:
                import settings_window
                settings_window.open_window(TITLE, info=self.info_line(), on_save=saved)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            finally:
                self.settings_open = False
                self.icon.update_menu()
        threading.Thread(target=run, daemon=True).start()

    def on_nickname(self):
        """게임 속 박사 이름: 대사에 이름이 들어간 문장('果然○○博士的指挥')을 찾고 번역에 이름을 넣는 데 씀.

        트레이 스레드에서 작은 Tk 입력 창을 띄운다. 바꾸면 다음에 사전을 불러올 때(앱 다시 시작) 반영된다.
        """
        def ask():
            import tkinter as tk
            from tkinter import simpledialog
            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            cur = self.load_settings().get("nickname") or ""
            name = simpledialog.askstring(TITLE, "게임 속 박사 이름 (Dr. 뒤의 이름, 비우면 안 씀):", initialvalue=cur, parent=root)
            root.destroy()
            if name is None:
                return
            settings = self.load_settings()
            settings["nickname"] = name.strip()
            SETTINGS.write_text(json.dumps(settings, ensure_ascii=False, indent=1), encoding="utf-8")
            self.icon.notify("박사 이름을 저장했어요. 앱을 다시 켜면 반영돼요.", TITLE)
        threading.Thread(target=ask, daemon=True).start()

    def on_planner(self):
        """창고·보유 오퍼레이터·드롭 통계로 육성 계산기 페이지를 만들어 브라우저로 연다 (planner.py)."""
        try:
            import planner
            planner.open_planner()
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self.icon.notify(f"육성 계산기를 열지 못했어요: {e}", TITLE)

    def on_record(self):
        self.record_dir = None if self.record_dir else CAPTURES / time.strftime("app_%Y%m%d_%H%M")
        if self.overlay:
            self.overlay.events.put(("record", self.record_dir))

    def on_quit(self):
        self.quit.set()
        self.wake.set()
        if self.overlay:
            self.overlay.stop.set()

    def on_icon_ready(self, icon):
        """트레이 아이콘이 뜬 뒤 (pystray 스레드): 켜졌다는 알림. 예전에는 켜도 아무 표시가 없어 켜진 줄 몰랐다."""
        icon.visible = True
        icon.notify(f"켜졌어요 ({self.info_line()}). 게임을 창 모드로 켜면 번역이 시작돼요. "
                    "작업 표시줄 오른쪽 '한' 아이콘을 오른쪽 클릭하면 메뉴가 나와요.", TITLE)

    def run(self):
        threading.Thread(target=self.icon.run, kwargs={"setup": self.on_icon_ready}, daemon=True).start()
        if datastore.USE_PCDB:
            threading.Thread(target=self.update_loop, daemon=True).start()
        matcher = None
        waiting_since, told = time.monotonic(), False
        while not self.quit.is_set():
            game = overlay.find_game_window()
            if not game:
                self.set_status("게임을 기다리는 중")
                if not told and time.monotonic() - waiting_since >= GAME_WAIT_NOTE:
                    told = True
                    self.icon.notify("게임 창을 아직 못 찾았어요. 중국 서버 PC판 클라이언트(明日方舟)를 창 모드로 켜 주세요. "
                                     "에뮬레이터(MuMu 등)와 전체 화면은 지원하지 않아요.", TITLE)
                self.quit.wait(2)
                continue
            told = True  # 게임을 끈 뒤 다시 기다릴 때는 안내하지 않음 (처음 켰을 때 못 찾는 경우만)
            if matcher is None:
                self.set_status("사전 불러오는 중")
                matcher = Matcher(str(DICT))
            # 게임을 다른 모니터에 띄워도 동작하도록 always (run_overlay.bat과 같음)
            ov = overlay.Overlay(game, matcher, self.record_dir, None, always=True,
                                 show_in_capture=bool(self.load_settings().get("show_in_capture")))
            ov.notify = self.on_capture_note
            if not self.visible:
                ov.toggle()
            self.overlay = ov
            if self.ocr_device is None:
                dev = overlay.ocr_engine_providers(ov.worker)
                self.ocr_device = "GPU" if "Dml" in dev or "CUDA" in dev else "CPU (느림)"
                print(f"OCR 장치: {dev}", flush=True)
            self.set_status("번역 중")
            ov.run()  # 게임 종료·F10·트레이 '종료'까지
            self.overlay = None
            print(f"오버레이 끝 ({ov.exit_reason})", flush=True)
            if ov.exit_reason == "F10":
                self.quit.set()
                self.wake.set()
        self.icon.stop()


def relaunch_as_admin():
    """방송·화면 공유에 보이기가 켜져 있으면 관리자 권한으로 다시 실행한다 (UAC 확인).

    게임이 관리자 권한으로 돌아 일반 권한으로는 게임 창을 따로 찍지 못하고, 그러면 오버레이가
    다시 캡처에서 빠져 디스코드·OBS에 안 보인다. 거절하면 False (일반 권한으로 그냥 켬).
    """
    if "--no-elevate" in sys.argv or is_admin() or not App.load_settings().get("show_in_capture"):
        return False
    # 배포판(exe)은 자기 자신을, 개발에서는 pythonw로 이 파일을 다시 실행
    args = "" if paths.FROZEN else f'"{Path(__file__).resolve()}"'
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, args, str(paths.BASE if paths.FROZEN else HERE), 1)
    return rc > 32


def selftest(images):
    """게임 없이 점검: 그림 파일들을 오버레이와 같은 순서로 읽어 번역 결과를 user/selftest.txt에 적는다.

    배포판에서 OCR(DirectML)·사전·스토리 대본이 제대로 붙는지 확인하는 용도 (ak-kr-overlay.exe --selftest 그림.png).
    """
    import queue
    import numpy as np
    out = paths.USER / "selftest.txt"
    with open(out, "w", encoding="utf-8") as f:
        t = time.perf_counter()
        matcher = Matcher(str(DICT))
        f.write(f"사전 {len(matcher.keys):,}개 ({time.perf_counter() - t:.1f}초)\n")
        worker = overlay.Worker(None, matcher, queue.Queue(), offline=True)
        f.write(f"OCR 장치: {overlay.ocr_engine_providers(worker)}\n스토리 대본: {'있음' if worker.story else '없음'}\n")
        import screens
        tpls = sorted((paths.CODE / "templates").glob("*.png"))
        ok = sum(screens.imread(p, 0) is not None for p in tpls)
        f.write(f"글자 그림: {ok}/{len(tpls)}개 읽음\n앱 {updater.APP_VERSION}, 사전 판 {datastore.version() if datastore.USE_PCDB else '개발용'}\n")
        for path in images:
            img = Image.open(path).convert("RGB")
            t = time.perf_counter()
            items, _ = worker.analyze(np.asarray(img), *img.size)
            f.write(f"\n{path}: 상자 {len(items)}개, {(time.perf_counter() - t) * 1000:.0f}ms\n")
            for it in items:
                f.write(f"  [{it['how']}] {it['zh'][:30]} → {it['ko'][:50]}\n")
    if "--quiet" not in sys.argv:
        message(f"점검 결과를 저장했어요:\n{out}")


def arg_value(name):
    """sys.argv에서 'name 값'의 값 (없으면 None)."""
    if name in sys.argv[:-1]:
        return sys.argv[sys.argv.index(name) + 1]
    return None


def main():
    ensure_settings()
    after = arg_value("--after-pid")
    if after:
        # 업데이트 적용으로 다시 켠 것: 앞 프로세스가 끝나 pc.db를 놓을 때까지 기다린다 (안 기다리면 pc.db가 잠겨
        # 바꾸지 못함). 너무 오래 걸리면 그냥 켜고, 받아 둔 사전은 apply_pending이 다음에 다시 해 본다
        try:
            print(f"앞 프로세스 {after} 끝나기를 기다림: {updater.wait_for_exit(int(after), 30)}", flush=True)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    if "--selftest" in sys.argv:
        selftest([a for a in sys.argv[1:] if not a.startswith("--")])
        return
    if "--update-check" in sys.argv:
        # 점검용: 업데이트를 확인·받고 바로 적용한 뒤 결과를 user/update_check.txt에 (앱은 켜지 않음)
        with open(paths.USER / "update_check.txt", "w", encoding="utf-8") as f:
            try:
                r = updater.check(log=lambda m: f.write(m + "\n"))
                f.write(f"결과: 사전 {r['dict']}, 지금 판 {r['current']}, 새 앱 {r['app'] and r['app'].get('version')}\n")
                f.write(f"적용: {updater.apply_pending(log=lambda m: f.write(m + chr(10)))}\n")
            except Exception as e:  # noqa: BLE001
                f.write(f"실패: {e!r}\n")
        return
    if relaunch_as_admin():
        return
    # 두 번 켜면 오버레이가 겹쳐 그려지므로 하나만
    mutex = win32event.CreateMutex(None, False, "ak_kr_overlay_app")
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        message("이미 실행 중입니다. 작업 표시줄 오른쪽 트레이의 '한' 아이콘을 확인하세요.")
        return
    app = None
    try:
        if datastore.USE_PCDB:
            updater.apply_pending(log=lambda m: print(m, flush=True))  # 지난번에 받아 둔 사전 (pc.db를 열기 전에)
        app = App()
        app.run()
    except Exception:
        traceback.print_exc()
        message(f"오류로 종료했습니다.\n자세한 내용: {LOG}", error=True)
    finally:
        del mutex
    if app and app.restart:
        # 업데이트 적용: 하나만 켜기 잠금을 푼 뒤 자기 자신을 다시 실행 (관리자 권한이면 그대로 이어받음).
        # 새 프로세스는 이 프로세스가 끝날 때까지 기다린 뒤(--after-pid) pc.db를 바꾼다
        datastore.close_all()
        args = ("" if paths.FROZEN else f'"{Path(__file__).resolve()}" ') + f"--after-pid {os.getpid()}"
        cwd = str(paths.BASE if paths.FROZEN else HERE)
        # 방송 보이기를 켜서 다시 켜는 것이면 관리자 권한으로. UAC를 거절하면 일반 권한으로 (다시 묻지 않게 --no-elevate)
        if not (app.elevate and ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, args, cwd, 1) > 32):
            ctypes.windll.shell32.ShellExecuteW(None, "open", sys.executable, args + (" --no-elevate" if app.elevate else ""),
                                                cwd, 1)


if __name__ == "__main__":
    main()
