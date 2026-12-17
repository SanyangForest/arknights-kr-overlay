"""명일방주 중국 서버 화면 위에 한국어를 덮어씌우는 오버레이 (B 방식 시제품).

- 게임 창 화면을 캡처해서 OCR → zh→ko 사전 매칭 → 원문 자리에 한국어 상자를 그린다.
- 오버레이 창은 클릭을 통과시키므로, 한국어 상자를 눌러도 아래 게임이 눌린다.
- 오버레이 자신은 화면 캡처에서 제외되므로 다시 인식되지 않는다.
  방송·화면 공유에 보이기(show_in_capture)를 켜면 게임 창만 따로 찍고(PrintWindow) 오버레이를 캡처에 보이게 한다.
- 게임 파일·프로세스에는 접근하지 않고, 게임에 입력을 보내지도 않는다.

단축키 (게임 창이 맨 앞일 때만): F9 표시 켜기/끄기, F10 종료

사용법: python overlay.py <사전 json>
"""

import ctypes
import json
import os
import queue
import re
import sys
import threading
import time
import traceback
import tkinter as tk
from collections import OrderedDict
from ctypes import wintypes
from pathlib import Path

ctypes.windll.shcore.SetProcessDpiAwareness(2)  # tkinter보다 먼저: 실제 픽셀 좌표 사용

import cv2
import numpy as np
import win32con
import win32gui
from PIL import Image

import datastore
import depot
import drops
import fit
import memory as screen_memory
import owned
import paths
import read_sched
import render
from fit import free_space
from layout import merge_lines
from matcher import HAN, Matcher, display, edge_of, normalize
from ocr_engine import CachedOCR, make_ocr, providers
from recruit import Recruit
from screens import classify, drop_icon_misreads, labels_for, load_screens
from story import Story
from vocab import LEARN_KINDS, ScreenVocab

WINDOW_TITLE = "明日方舟"
FADE_IN = 0.12            # 새 번역 상자가 서서히 나타나는 시간 (초)
INTERVAL = 0.2            # 화면 확인 간격 (초). 앞 캡처를 시작한 때부터 잼 (인식이 이보다 오래 걸리면 쉬지 않고 바로 다음)
CHANGE_THRESHOLD = 1.5    # 축소 화면 평균 밝기 차이가 이보다 크면 다시 인식
PIXEL_CHANGE = 25         # 축소 화면에서 이만큼 밝기가 바뀐 픽셀을 '바뀐 픽셀'로 셈
CHANGED_RATIO = 0.002     # 바뀐 픽셀이 이 비율을 넘으면 다시 인식 (대사 한 줄 등 작은 변화)
# 언제 OCR할지(가라앉기·강제 간격)는 read_sched.py. 바로 앞 캡처와 비교해 가만히 있던 자리의 픽셀이 이만큼 넘게 바뀌었으면
# '아직 바뀌는 중'으로 보고 OCR을 미룸 (글자가 한 자씩 그려지는 중에도 잡히게 다시 인식 기준보다 훨씬 작음.
# 멈춘 화면의 축소 그림은 픽셀까지 같아서 잡음으로 걸리지 않음)
SETTLE_PIXELS = 3
# 이보다 크면 화면 전환으로 보고 상자를 즉시 지움. 움직이는 부분(MOTION)은 빼고 잰다
SCENE_CHANGE = 25.0
SCENE_FRACTION = 0.6      # 움직이는 부분까지 포함해 화면의 이 비율 넘게 크게 바뀌어도 화면 전환 (가만히 있는 화면은 5% 안팎)
# 화면 일부만 크게 바뀐 전환(홈 배너가 넘어감)은 상자 자리의 이 비율 넘게 바뀐 상자만 지운다. 예전에는 화면 전체를 지웠다 다시 띄워
# 배너가 넘어갈 때마다 메뉴 글자까지 모두 깜빡였다 (바뀐 비율이 SCENE_FRACTION 이상일 때만 모두 지움)
PARTIAL_CLEAR = 0.3
# Live2D 같은 움직이는 배경과 실제 화면 변화를 구별: 최근 몇 초 동안 자주 바뀐 픽셀은 '움직이는 부분'으로 보고
# 다시 인식할지·화면이 넘어갔는지 판단에서 뺀다. 화면이 실제로 넘어가면 다시 배운다.
# 0.2초마다 네 번 넘게 잇달아 바뀌어야 움직이는 부분이 된다: 0.5초 안팎의 화면 전환 효과까지 배워 버리면
# 그 자리의 옛 번역을 '움직이는 자리라 확인 못 함'으로 보고 몇 초씩 남겨 새 화면 글자와 겹침
MOTION_ALPHA = 0.04       # 움직임 기억의 갱신 비율 (대략 5초 동안의 움직임을 기억)
MOTION_MAX = 0.12         # 최근 이 비율 넘게 바뀐 픽셀은 움직이는 부분
MOTION_ITEM = 0.3         # 상자 자리의 이 비율 넘게 움직이는 부분이면 화면 비교로 지우지 않고 OCR만 믿음
MISSES_TO_REMOVE = 2      # 연속으로 이만큼 안 보이면 상자를 지움 (깜빡임 방지)
# OCR이 못 읽은 상자는, 처음 그릴 때 저장한 원문 글자 그림을 그 주변(±SHIFT_SEARCH 픽셀)에서 찾아 본다.
# 홈 메뉴판처럼 마우스를 따라 몇 픽셀 움직여도 같은 글자로 알아보고 번역 상자도 따라 옮긴다.
SHIFT_SEARCH = 14
MATCH_SAME = 0.75         # 이만큼 닮았으면 글자가 그대로 있는 것: 지우지 않음
MATCH_GONE = 0.4          # 이보다 덜 닮았으면 다른 화면으로 넘어간 것: 바로 지움
KEEP_UNSEEN = 2.0         # 그림으로 확인할 수 없는 상자는 OCR이 이 시간(초) 넘게 못 읽으면 지움
# 새로 읽은 글자 상자가 옛 상자와 (작은 쪽 넓이의) 이 비율 넘게 겹치면 옛 상자는 이미 사라진 글자: 바로 지움.
# 게임은 글자 위에 다른 글자를 겹쳐 쓰지 않으므로. 위아래로 살짝 닿은 이웃('5天' / '仓库')은 15% 안팎
OVERLAP_REPLACE = 0.25
MOVE_TOLERANCE = 6        # 이 픽셀 이하로 움직이면 상자 위치를 그대로 둠
SAME_PLACE_IOU = 0.4      # 번역이 같고 상자가 이만큼 겹치면 같은 자리로 보고 처음 상자를 유지
SHORT_TEXT = 8            # 이 글자 수 이하는 같은 자리에서 다른 번역이 두 번 연속 나와야 바꿈 (대사 같은 긴 글은 바로 바꿈)
KEEP_GROW = 1.15          # 같은 번역의 옛 상자를 그대로 두는 것은 새 상자 넓이가 이 배 이하이고 원문이 더 길지 않을 때만
# 지운 상자가 이 시간(초) 안에 같은 글로 같은 자리(±COME_BACK_DIST px)에 다시 나오면 서서히 나타나지 않고 바로 그린다
# (화면 전환으로 지웠다가 기억·OCR이 곧바로 다시 띄우면 글자가 투명에서 다시 시작해 깜빡여 보였음)
COME_BACK = 1.5
COME_BACK_DIST = 30
LOOKUP_CACHE = 4096       # 사전 찾기 결과를 기억할 줄 수 (같은 화면을 다시 읽으면 대부분 같은 줄)
STATS_EVERY = 60.0        # 이 시간(초)마다 캡처·인식·표시 시간 요약을 한 줄 남김 (실사용 점검용)
LOG_MAX = 2 * 1024 * 1024  # 번역 기록(overlay_log.txt)이 이보다 크면 .old 하나만 남기고 새로 씀
# 스토리 화면 오른쪽 위 단추 ('自动 OFF', '跳过', '自动>>跳过'). '自动'이 든 아무 글을 단추로 보면
# 위수 협의의 '14:08后同盟将自动销毁' 같은 안내문에 스토리 위치를 잡아 엉뚱한 대사 번역을 띄웠다
STORY_BUTTON = re.compile(r"^\W*(自动(?:OFF|ON|0FF|0N)?)?\W*(跳过)?\W*$", re.I)
WDA_NONE, WDA_EXCLUDEFROMCAPTURE = 0x0, 0x11
VK_F9, VK_F10 = 0x78, 0x79
LOG = paths.USER / "overlay_log.txt"
MISSING = paths.USER / "overlay_missing.tsv"  # 번역하지 못한 글 (시각, 화면, 원문)
SNAPSHOT_FONT = "C:/Windows/Fonts/malgun.ttf"
SETTINGS = paths.SETTINGS


def load_settings():
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8-sig"))  # 메모장으로 고치면 BOM이 붙음
    except (OSError, ValueError):
        return {}

user32 = ctypes.windll.user32


def client_rect(hwnd):
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    origin = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(origin))
    return origin.x, origin.y, rect.right, rect.bottom


def find_game_window():
    """보이는 명일방주 게임 창 (없으면 0).

    런처(Games.exe, Qt 창)도 같은 제목의 창을 숨겨 두므로 FindWindow로 찾으면 런처에 붙어 버린다.
    """
    found = []

    def check(h, _):
        if win32gui.GetWindowText(h) == WINDOW_TITLE and win32gui.IsWindowVisible(h)                 and not win32gui.GetClassName(h).startswith("Qt"):
            l, t, r, b = win32gui.GetWindowRect(h)
            if r - l >= 200 and b - t >= 200:
                found.append(h)

    win32gui.EnumWindows(check, None)
    return found[0] if found else 0


class _BMI(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


# 캡처용 GDI 함수. 함수 모양(argtypes/restype)을 정해 64비트 핸들이 잘리지 않게 하되, 공용 ctypes.windll을 바꾸면
# 기본 모양을 믿는 다른 코드가 깨지므로(render.py 참고) 따로 객체를 만든다. ctypes 호출 동안은 GIL이 풀린다
_user32 = ctypes.WinDLL("user32")
_gdi32 = ctypes.WinDLL("gdi32")
_user32.GetDC.restype = wintypes.HDC
_user32.GetDC.argtypes = [wintypes.HWND]
_user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
_user32.PrintWindow.restype = wintypes.BOOL
_user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
_gdi32.CreateCompatibleDC.restype = wintypes.HDC
_gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
_gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
_gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
_gdi32.SelectObject.restype = wintypes.HGDIOBJ
_gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
_gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
_gdi32.DeleteDC.argtypes = [wintypes.HDC]
_gdi32.BitBlt.restype = wintypes.BOOL
_gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                          wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
_gdi32.GetDIBits.restype = ctypes.c_int
_gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                             ctypes.POINTER(_BMI), wintypes.UINT]
SRCCOPY, CAPTUREBLT = 0x00CC0020, 0x40000000  # ImageGrab과 같게: 겹쳐 띄운 창(layered)도 찍힘


class Grabber:
    """화면의 게임 영역(또는 게임 창 하나)을 되풀이해 찍는다. 돌려주는 것은 RGB numpy 배열 (h, w, 3).

    ImageGrab.grab(all_screens=True)은 모니터 전체(두 대면 3840x1080)를 찍고 잘라 내느라 한 번에 35~80ms 걸리고,
    그동안 GIL을 쥐고 있어 Tk 스레드(상자 그리기)까지 멈췄다. 게임 클라이언트 영역만 BitBlt로 찍으면 17~30ms이고
    ctypes 호출 동안은 GIL이 풀린다. DC·비트맵·버퍼는 크기가 바뀔 때만 새로 만든다.
    """

    def __init__(self):
        self.size = None
        self.mem = self.bmp = self.old = None
        self.buf = None  # GetDIBits가 바로 쓰는 BGRA 배열 (h, w, 4)
        self.bmi = None

    def _prepare(self, w, h):
        if self.size == (w, h):
            return
        self.close()
        sdc = _user32.GetDC(None)
        if not sdc:
            raise OSError("GetDC 실패")
        try:
            self.mem = _gdi32.CreateCompatibleDC(sdc)
            self.bmp = _gdi32.CreateCompatibleBitmap(sdc, w, h)
        finally:
            _user32.ReleaseDC(None, sdc)
        if not self.mem or not self.bmp:
            self.close()
            raise OSError("캡처용 비트맵을 만들지 못함")
        self.old = _gdi32.SelectObject(self.mem, self.bmp)
        self.buf = np.empty((h, w, 4), np.uint8)
        self.bmi = _BMI(ctypes.sizeof(_BMI), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        self.size = (w, h)

    def close(self):
        if self.mem:
            if self.old:
                _gdi32.SelectObject(self.mem, self.old)
            _gdi32.DeleteDC(self.mem)
        if self.bmp:
            _gdi32.DeleteObject(self.bmp)
        self.mem = self.bmp = self.old = None
        self.size = None

    def __del__(self):
        try:
            self.close()
        except Exception:  # noqa: BLE001 — 끝날 때 ctypes가 먼저 정리되었을 수 있음
            pass

    def _read(self):
        w, h = self.size
        if not _gdi32.GetDIBits(self.mem, self.bmp, 0, h, self.buf.ctypes.data, ctypes.byref(self.bmi), 0):
            return None
        return cv2.cvtColor(self.buf, cv2.COLOR_BGRA2RGB)  # 새 배열 (다음 캡처가 buf를 덮어써도 그대로)

    def screen(self, x, y, w, h):
        """화면 좌표 (x, y)부터 w x h (모니터 여러 대의 가상 화면 좌표, 왼쪽·위 모니터는 음수).

        잠금 화면·UAC 확인 창(보안 데스크톱)이 떠 있으면 실패: OSError.
        """
        self._prepare(w, h)
        sdc = _user32.GetDC(None)
        if not sdc:
            raise OSError("GetDC 실패")
        try:
            ok = _gdi32.BitBlt(self.mem, 0, 0, w, h, sdc, x, y, SRCCOPY | CAPTUREBLT)
        finally:
            _user32.ReleaseDC(None, sdc)
        arr = self._read() if ok else None
        if arr is None:
            raise OSError("화면 복사 실패")
        return arr

    def window(self, hwnd, w, h):
        """게임 창 내용만 찍는다 (위에 덮인 오버레이·다른 창은 안 찍힘). 실패하면 None.

        게임이 관리자 권한으로 돌면 같은 권한으로 실행해야 한다 (아니면 접근 거부로 실패).
        """
        try:
            self._prepare(w, h)
        except OSError:
            return None
        if not _user32.PrintWindow(hwnd, self.mem, 0x1 | 0x2):  # PW_CLIENTONLY | PW_RENDERFULLCONTENT
            return None
        return self._read()


def grab_window(hwnd, w, h, grabber=None):
    """게임 창 내용만 찍은 RGB 배열 (Grabber.window). 실패하면 None."""
    return (grabber or Grabber()).window(hwnd, w, h)


def ocr_engine_providers(worker):
    """일꾼의 OCR이 쓰는 장치 목록 (DmlExecutionProvider = 그래픽카드)."""
    try:
        return ", ".join(providers(worker.ocr.ocr))
    except Exception as e:  # noqa: BLE001
        return f"알 수 없음 ({e})"


def boxes_overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _inside(outer, inner, pad):
    """inner 상자가 outer 상자 안에 통째로 드는가 (OCR 상자 끝은 줄마다 몇 px씩 달라 pad만큼 봐줌)."""
    return (outer[0] - pad <= inner[0] and inner[2] <= outer[2] + pad
            and outer[1] - pad <= inner[1] and inner[3] <= outer[3] + pad)


SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "NotifyIconOverflowWindow",
                 "TopLevelWindowForOverflowXamlIsland", "#32768"}  # 바탕화면·작업 표시줄·트레이·메뉴


RECOLOR = 40  # 다시 읽은 글의 배경색·글자색(0~255)이 이보다 달라졌으면 원문 지운 조각과 글자색을 새로
COVER_HIDE_ALL = 0.6  # 다른 창들이 게임 화면을 이 비율 넘게 덮으면 오버레이를 통째로 숨김
COVER_EVERY = 0.1     # 덮은 창은 이 시간(초)마다 다시 살핌 (Tk 스레드가 30ms마다 부르므로)
DWMWA_CLOAKED = 14
_cover_cache = (None, 0.0, None)  # (게임 창, 살핀 때, 결과)


def cover_of(rects, w, h):
    """게임 화면(w x h)에 겹친 창 자리들 → (자리들, 덮은 비율). 겹친 창끼리는 한 번만 센다. 없으면 None."""
    if not rects:
        return None
    grid = np.zeros((40, 64), bool)
    for x0, y0, x1, y1 in rects:
        grid[round(y0 / h * 40):round(y1 / h * 40), round(x0 / w * 64):round(x1 / w * 64)] = True
    return tuple(rects), float(grid.mean())


def window_cover(hwnd):
    """다른 프로그램 창들이 게임 화면 위에 겹친 부분: (((x0, y0, x1, y1), ...) 게임 화면 좌표, 덮은 비율). 없으면 None.

    게임보다 위에 쌓인 창을 모두 본다. 예전에는 맨 앞 창 하나만 봐서, 모니터 1에서 다른 일을 하는 동안 모니터 2에서 게임을 덮은
    창(디스코드 화면 공유 보기) 위에 번역 상자가 그대로 떠 있었다 (12-17). 게임이 맨 앞이면 보지 않는다.
    """
    global _cover_cache
    if user32.GetForegroundWindow() == hwnd:
        return None
    now = time.time()
    game, at, found = _cover_cache
    if game != hwnd or not 0 <= now - at < COVER_EVERY:
        try:
            found = _find_cover(hwnd)
        except win32gui.error:  # 살피는 사이 창이 닫힘
            found = None
        _cover_cache = (hwnd, now, found)
    return found


def _find_cover(hwnd):
    x, y, w, h = client_rect(hwnd)
    if w <= 0 or h <= 0:
        return None
    rects = []
    for o in windows_above(hwnd):
        if not win32gui.IsWindowVisible(o) or win32gui.IsIconic(o):
            continue
        wx0, wy0, wx1, wy1 = win32gui.GetWindowRect(o)
        ox0, oy0, ox1, oy1 = max(x, wx0), max(y, wy0), min(x + w, wx1), min(y + h, wy1)
        if ox1 <= ox0 or oy1 <= oy0:
            continue
        # 클릭이 지나가는 창(우리 오버레이, 디스코드·그래픽 드라이버 오버레이), 바탕화면·작업 표시줄, 다른 가상 데스크톱에 숨은 창,
        # 게임 창 안에 딱 들어가는 창(게임이 띄운 공지: 다른 프로세스 PlatformProcess가 게임 위에 띄움)은 덮은 것이 아님
        cloaked = wintypes.DWORD()
        ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(o), DWMWA_CLOAKED, ctypes.byref(cloaked), 4)
        if (win32gui.GetWindowLong(o, win32con.GWL_EXSTYLE) & win32con.WS_EX_TRANSPARENT or cloaked.value
                or win32gui.GetClassName(o) in SHELL_CLASSES or inside_game(o, hwnd)):
            continue
        # 눈에 안 보이는 큰 창: 겹친 자리 한가운데를 짚었을 때 게임이 잡히면 비치는 창
        hit = win32gui.WindowFromPoint(((ox0 + ox1) // 2, (oy0 + oy1) // 2))
        if hit and win32gui.GetAncestor(hit, win32con.GA_ROOT) == hwnd:
            continue
        rects.append((ox0 - x, oy0 - y, ox1 - x, oy1 - y))
    return cover_of(rects, w, h)


def windows_above(hwnd):
    """게임 창보다 위에 쌓인 창들 (위아래 순서를 따라 올라감). 올라가는 사이 순서가 바뀌어 맴돌지 않게 500개까지만."""
    o = user32.GetWindow(hwnd, win32con.GW_HWNDPREV)
    for _ in range(500):
        if not o:
            return
        yield o
        o = user32.GetWindow(o, win32con.GW_HWNDPREV)


POPUP_TITLE = "UIPlatform"  # 게임이 따로 띄우는 창 (PlatformProcess, Qt): 공지, 위수 협의 전적 등


def inside_game(h, hwnd):
    """창 h가 게임 창 안에 딱 들어가는가 (게임이 띄운 팝업)."""
    try:
        x0, y0, x1, y1 = win32gui.GetWindowRect(h)
        gx0, gy0, gx1, gy1 = win32gui.GetWindowRect(hwnd)
    except win32gui.error:
        return False
    return x0 >= gx0 - 4 and y0 >= gy0 - 4 and x1 <= gx1 + 4 and y1 <= gy1 + 4


def game_popups(hwnd):
    """게임 창 위에 떠 있는 게임 쪽 팝업 창들. 게임 창만 찍으면(PrintWindow) 안 보이므로 따로 찍어 합친다."""
    found = []

    def check(h, _):
        if win32gui.IsWindowVisible(h) and win32gui.GetWindowText(h) == POPUP_TITLE and inside_game(h, hwnd):
            found.append(h)

    win32gui.EnumWindows(check, None)
    return found


def paste_popups(arr, hwnd, x, y, grabber=None):
    """게임 창만 찍은 RGB 배열(arr, 화면 위 자리 x, y)에 게임 쪽 팝업 창을 찍어 같은 자리에 붙인다 (게임 창 밖은 자름)."""
    H, W = arr.shape[:2]
    for p in game_popups(hwnd):
        px, py, pw, ph = client_rect(p)
        shot = grab_window(p, pw, ph, grabber) if pw > 0 and ph > 0 else None
        if shot is None or cv2.resize(cv2.cvtColor(shot, cv2.COLOR_RGB2GRAY), (64, 36),
                                      interpolation=cv2.INTER_AREA).std() < 4:
            continue
        ox, oy = px - x, py - y
        x0, y0, x1, y1 = max(0, ox), max(0, oy), min(W, ox + pw), min(H, oy + ph)
        if x1 > x0 and y1 > y0:
            arr[y0:y1, x0:x1] = shot[y0 - oy:y1 - oy, x0 - ox:x1 - ox]


def is_game_foreground(hwnd):
    """게임 창, 또는 게임이 띄운 팝업(UIPlatform)이 맨 앞인가."""
    fg = user32.GetForegroundWindow()
    if fg == hwnd:
        return True
    try:
        return bool(fg) and win32gui.GetWindowText(fg) == POPUP_TITLE and inside_game(fg, hwnd)
    except win32gui.error:
        return False


def game_active(hwnd, always=False):
    """게임 창을 인식·표시해도 되는가. 기본은 게임이 맨 앞일 때만.

    always(게임을 다른 모니터에 띄워 두고 쓰는 경우)면 최소화되지 않았고 다른 프로그램 창이 게임 화면 대부분을 덮지 않을 때.
    일부만 덮으면 그 창과 겹치는 번역 상자만 숨긴다 (Overlay.cover). 안 그러면 상자가 그 창(디스코드 등) 위에 떠 화면 공유에도 찍힌다.
    """
    if always:
        if user32.IsIconic(hwnd):
            return False
        cover = window_cover(hwnd)
        return not (cover and cover[1] > COVER_HIDE_ALL)
    return is_game_foreground(hwnd)


def iou(a, b):
    """두 상자가 겹치는 정도 (겹친 넓이 / 합친 넓이)."""
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def covered_ratio(a, b):
    """상자 a 중 b와 겹치는 비율."""
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    area = (a[2] - a[0]) * (a[3] - a[1])
    return ix * iy / area if area > 0 else 0.0


def overlap_small(a, b):
    """두 상자가 겹친 넓이 / 작은 상자의 넓이."""
    return max(covered_ratio(a, b), covered_ratio(b, a))


def area(box):
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def extends(old, new):
    """새 항목의 원문이 옛 항목의 원문을 품고 더 긴가 (조각 '想夜' → 온전한 글 '惊奇幻想夜')."""
    a, b = normalize(old["zh"]), normalize(new["zh"])
    return bool(a) and len(b) > len(a) and a in b


def crop_of(gray, box):
    """상자 자리의 원문 글자 그림. 너무 작거나 밋밋하면(글자 모양이 없으면) None."""
    x0, y0, x1, y1 = (int(v) for v in box)
    crop = gray[max(0, y0):y1, max(0, x0):x1]
    if crop.shape[0] < 6 or crop.shape[1] < 6 or crop.std() < 12:
        return None
    return crop.copy()


def find_crop(gray, box, crop, search=SHIFT_SEARCH):
    """저장한 글자 그림을 box 주변(±search px)에서 찾아 (닮은 정도, dx, dy)."""
    x0, y0 = int(box[0]), int(box[1])
    h, w = crop.shape
    rx0, ry0 = max(0, x0 - search), max(0, y0 - search)
    region = gray[ry0:y0 + h + search, rx0:x0 + w + search]
    if region.shape[0] < h or region.shape[1] < w:
        return 0.0, 0, 0
    res = cv2.matchTemplate(region, crop, cv2.TM_CCOEFF_NORMED)
    _, score, _, (mx, my) = cv2.minMaxLoc(res)
    return float(score), rx0 + mx - x0, ry0 + my - y0


def blurred(gray, box, crop, dx=0, dy=0, ratio=0.35):
    """처음 그릴 때의 글자 그림(crop)보다 지금 그 자리가 훨씬 흐린가 (선명도 = 라플라시안 분산)."""
    x0, y0 = int(box[0]) + dx, int(box[1]) + dy
    h, w = crop.shape
    cur = gray[max(0, y0):y0 + h, max(0, x0):x0 + w]
    if cur.shape != crop.shape:
        return False
    before = cv2.Laplacian(crop, cv2.CV_32F).var()
    return before > 50 and cv2.Laplacian(cur, cv2.CV_32F).var() < before * ratio


class HotKeys:
    """F9·F10 단축키: 게임 창(또는 게임 팝업)이 맨 앞일 때 누른 것만 센다.

    예전에는 GetAsyncKeyState의 '눌렸음' 비트만 봐서 다른 프로그램에서 F10을 눌러도 오버레이 앱이 꺼졌다.
    키가 올라와 있다가 눌린 순간만 센다. 30ms마다 보는 사이 짧게 눌렀다 뗀 것은 '앞서 본 뒤 눌렸음' 비트로 잡는다.
    게임이 맨 앞이 아닐 때도 매번 읽어(비트를 비워) 그때 누른 것이 나중에 게임으로 돌아왔을 때 눌린 것으로 잡히지 않게 한다.
    """

    def __init__(self, keys, state=None):
        self.state = state or user32.GetAsyncKeyState
        self.down = {vk: False for vk in keys}

    def poll(self, focused):
        """이번에 새로 누른 키들 (focused가 아니면 늘 빈 집합)."""
        pressed = set()
        for vk, was_down in self.down.items():
            s = self.state(vk) & 0xFFFF
            now_down = bool(s & 0x8000)
            if (now_down and not was_down) or (s & 1 and not now_down and not was_down):
                pressed.add(vk)
            self.down[vk] = now_down
        return pressed if focused else set()


class ClickWatch:
    """게임을 왼쪽 클릭했는지 본다 (버튼 상태를 읽기만 하고, 누른 자리·횟수는 남기지 않는다).

    게임 버튼은 손을 뗄 때 눌리므로 떼는 순간을 클릭으로 센다 (끌어서 넘기는 것도 떼는 순간 한 번).
    30ms마다 보는 사이 눌렀다 뗀 짧은 클릭은 '앞서 본 뒤 눌렸음' 비트로 잡는다.
    """

    def __init__(self, state=None):
        self.state = state or user32.GetAsyncKeyState
        self.vk = win32con.VK_RBUTTON if user32.GetSystemMetrics(win32con.SM_SWAPBUTTON) else win32con.VK_LBUTTON
        self.down = False

    def poll(self, on_game):
        """이번에 게임을 클릭했으면 True. on_game: 게임이 맨 앞이고 커서가 게임 화면 안인가 (버튼이 떼어졌을 때만 불러 봄)."""
        s = self.state(self.vk) & 0xFFFF
        now_down = bool(s & 0x8000)
        released = (self.down and not now_down) or (s & 1 and not now_down)
        self.down = now_down
        return bool(released and on_game())


def sample_bg(arr, box, pad=1):
    """원문 상자 테두리 바로 바깥의 중앙값 색 = 덮을 배경색.

    너무 멀리서 가져오면 글자가 놓인 태그·버튼 밖의 색을 집으므로 1px 바깥만 본다.
    """
    x0, y0, x1, y1 = box
    h, w = arr.shape[:2]
    x0, y0, x1, y1 = max(0, x0 - pad), max(0, y0 - pad), min(w - 1, x1 + pad), min(h - 1, y1 + pad)
    edge = np.concatenate([arr[y0, x0:x1], arr[y1, x0:x1], arr[y0:y1, x0], arr[y0:y1, x1]])
    return tuple(int(v) for v in np.median(edge, axis=0))


def plate_bg(arr, box, bg):
    """글자가 작은 판(버튼·태그 알약 '被动') 위에 있으면 그 판의 색, 아니면 bg (상자 바깥 테두리 색).

    OCR 상자가 판보다 크면 테두리 색이 판 바깥 색이 되어, 판 전체를 글자로 보고 지워 버렸다 (알약 가운데가 뚫림).
    상자 안에서 가장 많은 색이 절반 가까이를 차지하는데 테두리 색은 거의 없으면 판으로 본다.
    """
    x0, y0, x1, y1 = (int(v) for v in box)
    crop = arr[max(0, y0):y1, max(0, x0):x1, :3].reshape(-1, 3)
    if len(crop) < 50:
        return bg
    near_bg = (np.abs(crop.astype(np.int16) - np.array(bg, dtype=np.int16)).max(axis=1) < 24).mean()
    q = crop // 16
    codes = (q[:, 0].astype(np.int32) << 8) | (q[:, 1].astype(np.int32) << 4) | q[:, 2]
    vals, counts = np.unique(codes, return_counts=True)
    top = counts.argmax()
    if counts[top] / len(codes) > 0.45 and near_bg < 0.2:
        return tuple(int(v) for v in np.median(crop[codes == vals[top]], axis=0))
    return bg


def sample_fg(arr, box, bg):
    """원문 글자색: 상자 안에서 배경색과 가장 다른 픽셀들의 중앙값. 글자 모양이 안 보이면 None."""
    x0, y0, x1, y1 = (int(v) for v in box)
    region = arr[max(0, y0):y1, max(0, x0):x1].reshape(-1, 3).astype(np.int32)
    if len(region) < 20:
        return None
    dist = np.abs(region - np.array(bg)).sum(axis=1)
    far = region[dist > 120]
    if len(far) < len(region) * 0.03:
        return None
    top = far[np.argsort(np.abs(far - np.array(bg)).sum(axis=1))[-max(1, len(far) // 4):]]
    return tuple(int(v) for v in np.median(top, axis=0))


def story_ui(lines, w, h):
    """스토리 화면의 단추('自动 OFF', '跳过')가 보이는가: 오른쪽 위(x0 > 0.6w, y1 < 0.15h)의 10자 이하 단추 모양 글.

    Story.observe가 이것을 보고 대사로 위치를 잡는다. '自动'이 든 아무 글이나 단추로 보면 위수 협의의
    '14:08后同盟将自动销毁' 같은 안내문만으로도 스토리 위치를 잡아 엉뚱한 대사 번역('접속 중.')을 띄웠다.
    """
    for m in lines:
        t = re.sub(r"\s+", "", m["text"])
        if len(t) <= 10 and m["x0"] > w * 0.6 and m["y1"] < h * 0.15:
            g = STORY_BUTTON.match(t)
            if g and (g.group(1) or g.group(2)):
                return True
    return False


GAP_SPLIT = 0.8  # OCR 한 줄 안의 빈 간격이 글자 높이의 이 배 넘으면 따로 떨어진 글로 보고 나눈다


def _char_width(c):
    """글자 폭 어림 (한자·전각 1, 영문·숫자 0.55, 공백 0.3)."""
    if c.isspace():
        return 0.3
    return 0.55 if ord(c) < 128 else 1.0


def split_gaps(result, arr, keep=None):
    """OCR이 떨어져 있는 두 글을 한 줄로 읽은 것('自动 OFF' + '跳过' 버튼)을 빈 간격에서 나눈다.

    RapidOCR은 글자별 위치를 주지 않으므로 상자 안 열마다 글자 픽셀이 있는지 보고, 넓은 빈 열이 있으면
    그 위치까지의 글자 폭 어림으로 원문을 자른다. 양쪽 모두 글자가 남을 때만 나눈다.
    keep(text)가 참인 줄(사전에 통째로 있는 문장)은 나누지 않는다: 전각 쉼표 뒤도 넓게 비어 문장이 잘렸음.
    """
    out = []
    gray = None
    for box, text, score in result:
        xs, ys = [p[0] for p in box], [p[1] for p in box]
        x0, y0, x1, y1 = int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))
        h = y1 - y0
        if len(text) < 3 or h < 8 or x1 - x0 < h * 3 or not HAN.search(text) or (keep and keep(text)):
            out.append((box, text, score))
            continue
        if gray is None:
            gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY).astype(np.int16)
        crop = gray[max(0, y0):y1, max(0, x0):x1]
        if crop.size == 0:
            out.append((box, text, score))
            continue
        border = np.concatenate([crop[0], crop[-1], crop[:, 0], crop[:, -1]])
        ink = (np.abs(crop - np.median(border)) > 40).sum(axis=0) > 0
        cols = np.flatnonzero(ink)
        if len(cols) < 2:
            out.append((box, text, score))
            continue
        first, last = cols[0], cols[-1]
        gaps = np.diff(cols)
        i = int(np.argmax(gaps))
        if gaps[i] < h * GAP_SPLIT:
            out.append((box, text, score))
            continue
        gap_l, gap_r = cols[i] + 1, cols[i + 1]
        frac = ((gap_l + gap_r) / 2 - first) / max(1, last - first)
        widths = np.cumsum([_char_width(c) for c in text])
        cut = int(np.argmin(np.abs(widths / widths[-1] - frac))) + 1
        left, right = text[:cut].strip(), text[cut:].strip()
        if not left or not right:
            out.append((box, text, score))
            continue
        lb = [[x0, y0], [x0 + gap_l, y0], [x0 + gap_l, y1], [x0, y1]]
        rb = [[x0 + gap_r, y0], [x1, y0], [x1, y1], [x0 + gap_r, y1]]
        # 나눈 쪽에도 간격이 더 있을 수 있으므로 다시 본다
        out += split_gaps([(lb, left, score), (rb, right, score)], arr, keep)
    return out


def ink_size(arr, box, bg, line_h, vertical=False):
    """원문 글자의 실제 높이(세로쓰기면 폭), 픽셀. 못 재면 None. 한국어 글자 크기를 원문에 맞출 때 쓴다 (fit.base_size).

    OCR 상자는 글자보다 위아래로 넉넉해서(줄 높이의 0.64~1.0배가 글자) 상자 높이로 정하면 크기가 들쭉날쭉하다.
    상자 안에서 배경색과 다른 픽셀이 있는 행(세로쓰기면 열)을 잇고, 여러 줄이면 줄마다 잰 높이의 가운데값.
    """
    x0, y0, x1, y1 = (int(v) for v in box)
    crop = arr[max(0, y0):y1, max(0, x0):x1, :3]
    if crop.shape[0] < 4 or crop.shape[1] < 4:
        return None
    ink = np.abs(crop.astype(np.int16) - np.array(bg, dtype=np.int16)).max(axis=2) > 48
    if ink.mean() > 0.5:  # 배경이 그림이라 글자와 배경을 못 가름 (일러스트 위 '较慢'): 줄 높이로 어림
        return None
    prof = ink.sum(axis=0 if vertical else 1)
    if prof.max() < 2:
        return None
    on = np.flatnonzero(prof >= max(2, prof.max() * 0.08))
    # 한 글자 안의 빈 행('三')은 잇고, 줄 사이 간격에서 끊는다
    cuts = np.flatnonzero(np.diff(on) > max(2, line_h * 0.15))
    runs = []
    for seg in np.split(on, cuts + 1):
        band = seg[-1] - seg[0] + 1
        if band < line_h * 0.3:
            continue
        # 줄 안에서 열(세로쓰기면 행)마다 잰 글자 높이의 75% 값: 한 줄에 큰 숫자·아이콘이 섞여도
        # ('礼包限时上架' 옆의 큰 '24') 한자 높이를 잰다. 한자는 대부분의 열이 글자 높이를 거의 다 채운다
        part = ink[seg[0]:seg[-1] + 1, :] if not vertical else ink[:, seg[0]:seg[-1] + 1].T
        filled = part.any(axis=0)
        if filled.sum() < 3:
            runs.append(band)
            continue
        top = np.argmax(part, axis=0)
        bottom = part.shape[0] - np.argmax(part[::-1], axis=0)
        runs.append(min(band, float(np.percentile((bottom - top)[filled], 75))))
    return float(np.median(runs)) if runs else None


ROOM_TOL = 40  # 배경색과 이 차이 안의 픽셀은 배경 (bg_room)


def bg_room(arr, box, bg, line_h):
    """원문 상자 둘레로 배경색이 이어지는 거리 (왼쪽, 오른쪽, 아래), 픽셀. 번역이 원문보다 길 때 넓혀도 되는 만큼.

    free_space는 다른 글자 상자만 피하므로, 옆의 아이콘·버튼 테두리·그림 위로 한국어가 넘쳐 나갔다
    (메일 목록의 오른쪽 맞춤 날짜가 아이템 그림 위로). 원문 줄 높이 범위의 열(아래는 행)마다 배경색 픽셀이
    85% 넘으면 배경으로 보고, 배경이 아닌 열이 세 개 잇달아 나오는 곳까지. 배경이 그림이면 거의 0 (원래 자리 안에서 줄임).
    """
    x0, y0, x1, y1 = (int(v) for v in box)
    H, W = arr.shape[:2]
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
    bgv = np.array(bg, dtype=np.int16)

    def run(region, axis, reverse=False):
        if region.size == 0:
            return 0
        near = (np.abs(region.astype(np.int16) - bgv).max(axis=2) < ROOM_TOL).mean(axis=axis) >= 0.85
        bad = np.concatenate([~(near[::-1] if reverse else near), [True, True, True]])
        return int(np.flatnonzero(bad[:-2] & bad[1:-1] & bad[2:])[0])

    span = int(max(line_h * 12, 200))
    # 두 줄(열)에 하나만 봐도 충분 (항목당 1ms 남짓 → 절반)
    return (run(arr[y0:y1:2, max(0, x0 - span):x0], 0, reverse=True),
            run(arr[y0:y1:2, x1:min(W, x1 + span)], 0),
            run(arr[y1:min(H, y1 + int(line_h * 4)), x0:x1:2], 1))


def item_from(m, box, how, zh, ko, arr, **extra):
    """번역 상자 항목. 배경색과 원문 글자색, 원문 글자 높이를 함께 잰다.

    avail(넓힐 수 있는 폭·높이)은 둘레 배경이 이어지는 만큼으로 줄이고, 왼쪽으로 비켜설 수 있는 폭(room_l)을 붙인다.
    스토리 대사는 대사창 전체 자리(full_box)를 이미 잡았으므로 그대로.
    """
    bg = plate_bg(arr, box, sample_bg(arr, box)) if ko else sample_bg(arr, box)
    vertical = m.get("vertical", False)
    if ko and "avail" in extra and how != "story" and not vertical:
        left, right, down = bg_room(arr, box, bg, m["line_h"])
        x0, y0, x1, y1 = box
        aw, ah = extra["avail"]
        extra = {**extra, "avail": (max(x1 - x0, min(aw, x1 + right - x0)), max(y1 - y0, min(ah, y1 + down - y0))),
                 "room_l": left}
    return {"key": normalize(zh) if how != "label" else "label:" + zh, "box": box, "line_h": int(m["line_h"]),
            "vertical": vertical, "zh": m.get("text", zh), "how": how, "ko": ko,
            "bg": bg, "fg": sample_fg(arr, box, bg) if ko else None,
            "ink": ink_size(arr, box, bg, m["line_h"], vertical) if ko else None, **extra}


def recolor(it, arr):
    """번역 상자의 배경색·글자색을 지금 화면(arr)에서 다시 잰 새 항목 (원문 지운 조각도 새로 만들게 뺌).

    화면 기억은 배울 때의 색을 갖고 있는데, 창이 나타나는 중이라 어두울 때 배웠으면 밝은 화면에서 원문이 안 지워지고
    글자색도 달랐다 ('작전 개시'·'대리 지휘+' 버튼에 원문이 겹쳐 보임, 12-17).
    """
    bg = plate_bg(arr, it["box"], sample_bg(arr, it["box"]))
    return {**{k: v for k, v in it.items() if k != "patch"}, "bg": bg, "fg": sample_fg(arr, it["box"], bg)}


def color_changed(a, b):
    """두 항목의 배경색이나 글자색이 눈에 띄게 다른가 (한쪽이 글자색을 못 쟀으면 배경색만)."""
    def far(p, q):
        return p is not None and q is not None and max(abs(x - y) for x, y in zip(p, q)) > RECOLOR
    return far(a.get("bg"), b.get("bg")) or far(a.get("fg"), b.get("fg"))


class Worker(threading.Thread):
    """화면이 바뀌면 OCR → 사전 매칭을 하고 결과를 큐에 넣는다."""

    def __init__(self, game, matcher, out, offline=False):
        super().__init__(daemon=True)
        self.game, self.matcher, self.out, self.offline = game, matcher, out, offline
        self.ocr = CachedOCR(make_ocr(gpu=True))
        self.screens = load_screens()
        recruit = datastore.json_file("recruit.json")
        self.recruit = Recruit(recruit) if recruit else None
        if not offline:  # 녹화 화면 재생(replay.py)에서는 받지 않음
            drops.start_refresh_thread()  # 펭귄 드롭 통계가 하루 넘었으면 새로 받음 (다음 실행부터 반영)
        self.drops = drops.Drops()
        self.story = Story(datastore.story_db(), nickname=matcher.nickname)  # 스토리 따라가기 (out/story.db가 없으면 꺼짐)
        self.vocab = ScreenVocab(matcher.nickname)      # 화면별 낱말장 (일부만 읽힌 글 알아보기)
        self.owned = owned.Owned()  # 보유 오퍼레이터 (오퍼레이터 목록 화면을 넘기면 기록됨, record)
        self.char_names = None      # 중국어 이름 → char_id (처음 오퍼레이터 목록을 볼 때 읽음)
        self.depot = None           # 창고 인식 (처음 창고를 볼 때 템플릿을 읽음)
        self.enabled = True
        self.always = False
        # 화면 읽기 간격 (초): 트레이 '화면 읽기 간격'에서 바꿈 (settings.json capture_interval). 길수록 게임 부담이 줆
        self.interval = float(load_settings().get("capture_interval", INTERVAL))
        self.last_thumb = None
        self.prev_thumb = None
        self.motion = np.zeros((108, 192), dtype=np.float32)  # 픽셀별 최근 변화 빈도
        self.sched = read_sched.ReadScheduler()  # 언제 OCR할지 (바뀌는 중이면 미룸)
        self.wake = threading.Event()  # 클릭: 다음 캡처까지 쉬던 것을 깨움
        self.cleared = False  # 지난 OCR 뒤 화면 전환을 이미 알렸음 (바뀌는 동안 한 번만)
        self.recorder = None
        self.missing = set()  # 이번 실행에서 번역하지 못한 글 (overlay_missing.tsv에 한 번씩 적음)
        self.running = True
        # 방송·화면 공유에 보이기: want=켜 달라는 요청, window_capture=게임 창만 찍는 중.
        # 오버레이가 캡처 제외를 다시 걸 때까지는 화면을 찍지 않는다 (번역 상자가 찍혀 원문을 가리지 않게)
        self.want_window_capture = False
        self.window_capture = False
        self.capture_retry_at = 0.0  # 실패하면 잠시 뒤 다시 (게임 최소화·화면 전환 중이면 검은 그림이 나옴)
        self.capture_error = None
        self.excluded = threading.Event()
        self.excluded.set()
        self.last_cap = 0.0  # 마지막으로 인식한 화면을 찍은 시각 (화면 전환 알림에 같이 보냄)
        # 화면 기억 (memory.py, 오버레이가 넣음): OCR 하기 전에 같은 화면 그림으로 기억한 글자 모양을 먼저 맞춰 본다.
        # 따로 스레드를 두고 0.06초마다 화면을 더 찍었더니 게임이 조금씩 멈춰서(11-26 시험), 일꾼이 찍은 화면만 쓴다
        self.memory = None
        self.grabber = Grabber()        # 게임 화면 (화면 복사 또는 게임 창만)
        self.popup_grabber = Grabber()  # 게임이 따로 띄운 팝업 창 (크기가 다르므로 따로)
        self.animated = None            # 마지막 화면의 '늘 움직이는 부분' 표시 (_detect_change)
        # 사전 찾기 결과 (text, screen, edge) → hit. 2초마다 다시 읽는 같은 화면은 줄이 거의 같아서, 다시 읽기 p90이
        # 495ms → 154ms로 줄었다 (녹화 실측). 사전을 다시 읽거나 박사 이름이 바뀌면 비운다 (lookup)
        self.lookup_cache = OrderedDict()
        self.lookup_owner = (None, None)
        self.stats = self._new_stats()
        self.stats_at = time.time()
        self.ocr_mark = (getattr(self.ocr, "hits", 0), getattr(self.ocr, "total", 0))

    def lookup(self, text, screen=None, edge=None):
        """matcher.lookup을 기억해 두고 쓴다 (None도 기억). 결과는 바꾸지 않는 tuple이라 그대로 나눠 써도 된다."""
        owner = (self.matcher, self.matcher.nickname)
        if owner[0] is not self.lookup_owner[0] or owner[1] != self.lookup_owner[1]:
            self.lookup_cache.clear()
            self.lookup_owner = owner
        key = (text, screen, edge)
        try:
            hit = self.lookup_cache[key]
            self.lookup_cache.move_to_end(key)
            return hit
        except KeyError:
            pass
        hit = self.matcher.lookup(text, screen, edge)
        self.lookup_cache[key] = hit
        if len(self.lookup_cache) > LOOKUP_CACHE:
            self.lookup_cache.popitem(last=False)
        return hit

    @staticmethod
    def _new_stats():
        return {"cap": [], "why": {}, "analyze": [], "mem": 0}

    def _send_stats(self):
        """STATS_EVERY초마다 모은 수치를 오버레이에 넘긴다 (오버레이가 표시 시간과 합쳐 한 줄로 남김)."""
        now = time.time()
        if now - self.stats_at < STATS_EVERY:
            return
        s, self.stats = self.stats, self._new_stats()
        s["span"], self.stats_at = now - self.stats_at, now
        mark = (getattr(self.ocr, "hits", 0), getattr(self.ocr, "total", 0))
        s["ocr_hit"], self.ocr_mark = (mark[0] - self.ocr_mark[0], mark[1] - self.ocr_mark[1]), mark
        if s["cap"]:
            self.out.put(("stats", s))

    def _check_window_capture(self, x, y, w, h):
        """게임 창만 찍기가 되는지 (권한이 없으면 실패, 그려지지 않는 창이면 검은 화면).

        화면 복사와 비교하지 않는다: 켤 때 다른 창(Claude 등)이 게임 위에 있으면 화면 쪽만 다른 그림이라 늘 실패했음.
        """
        arr = self.grabber.window(self.game, w, h)
        if arr is None:
            return "게임 창을 따로 찍지 못함 (게임이 관리자 권한이면 오버레이도 관리자 권한으로 실행)"
        if cv2.resize(cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY), (192, 108), interpolation=cv2.INTER_AREA).std() < 4:
            return "게임 창을 따로 찍은 그림이 비어 있음 (검은 화면)"
        return None

    def run(self):
        # 예상 밖 예외(캡처·OCR·기억 확인)로 일꾼 스레드가 조용히 죽으면 오버레이는 켜져 있는데 번역만 멈춘다: 남기고 다시 돈다
        while self.running:
            try:
                self._loop()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                time.sleep(1)

    def on_click(self):
        """게임을 클릭함 (Tk 스레드가 부름): 쉬던 일꾼을 깨우고 잠시 자주 찍고 읽는다 (read_sched.py)."""
        self.sched.on_click(time.time())
        self.wake.set()

    def _rest(self):
        """다음 캡처까지 쉴 시간. 클릭 직후에는 짧게."""
        return min(self.interval, read_sched.CLICK_POLL) if self.sched.in_click(time.time()) else self.interval

    def _loop(self):
        next_at = 0.0
        while self.running:
            # 쉬는 시간은 앞 캡처를 시작한 때부터 잰다: 인식(0.2~0.5초)이 끝난 뒤에 간격만큼 또 쉬지 않게
            wait = next_at - time.perf_counter()
            if wait > 0:
                self.wake.wait(wait)
            self.wake.clear()
            next_at = time.perf_counter() + self._rest()
            self._send_stats()
            if not self.enabled or not game_active(self.game, self.always):
                continue
            x, y, w, h = client_rect(self.game)
            if w < 100 or h < 100:
                continue
            if self.want_window_capture != self.window_capture:
                if self.want_window_capture and time.time() >= self.capture_retry_at:
                    err = self._check_window_capture(x, y, w, h)
                    self.window_capture = err is None
                    if err:
                        self.capture_retry_at = time.time() + 10  # 켜 달라는 요청은 그대로 두고 10초 뒤 다시
                    if err != self.capture_error or not err:
                        self.out.put(("capture_mode", (self.window_capture, err)))
                    self.capture_error = err
                else:
                    self.window_capture = False
            if not self.window_capture and not self.excluded.wait(1):
                continue
            t0 = time.perf_counter()
            try:
                arr = self.grabber.window(self.game, w, h) if self.window_capture else None
                if arr is not None:
                    paste_popups(arr, self.game, x, y, self.popup_grabber)
                if self.window_capture and arr is None:
                    # 도중에 실패하면(권한·창 상태) 오버레이가 다시 캡처에서 빠진 뒤에 화면 복사로 돌아가고, 10초 뒤 다시 시도
                    self.window_capture = False
                    self.capture_retry_at = time.time() + 10
                    self.capture_error = "게임 창을 따로 찍다가 실패해 원래 방식으로 돌아감"
                    self.excluded.clear()
                    self.out.put(("capture_mode", (False, self.capture_error)))
                    continue
                if arr is None:
                    arr = self.grabber.screen(x, y, w, h)
            except OSError:
                # 잠금 화면·UAC 확인 창(보안 데스크톱)이 떠 있는 동안은 캡처가 실패한다. 잠시 뒤 다시
                time.sleep(1)
                continue
            t_cap = time.time()
            gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
            thumb = np.asarray(Image.fromarray(gray).resize((192, 108)), dtype=np.float32)
            self.stats["cap"].append((time.perf_counter() - t0) * 1000)
            why, dirty = self._detect_change(thumb, t_cap)
            if why is None:
                if dirty:
                    # 바뀌는 중이라 OCR은 미루지만, 이 화면으로 상자 아래 원문이 사라졌는지는 확인하고 기억한 글은 띄운다
                    # (새 대사가 그려지는 동안 옛 대사 번역이 그 위에 남지 않게)
                    self.stats["why"]["미룸"] = self.stats["why"].get("미룸", 0) + 1
                    self._send_fast((x, y, w, h), arr, gray, t_cap)
                continue
            self.stats["why"][why] = self.stats["why"].get(why, 0) + 1
            # OCR(0.2~0.5초)을 기다리지 않고, 기억한 글은 이 화면에서 바로 띄운다
            self._send_fast((x, y, w, h), arr, gray, t_cap, always=False)
            t = time.perf_counter()
            items, lines = self.analyze(arr, w, h)
            ms = (time.perf_counter() - t) * 1000
            self.stats["analyze"].append(ms)
            self.out.put(("result", ((x, y, w, h), items, ms, arr, self.animated, t_cap, gray)))
            # OCR을 한 화면 뒤에는 간격만큼 온전히 쉰다. 앞 캡처 시작 기준만 쓰면 인식이 간격보다 길 때 찍기·OCR이
            # 쉬지 않고 이어져 게임 부담이 다시 늘고('통신 장애'의 원인이었음), 트레이 '화면 읽기 간격'의 뜻도 바뀐다
            next_at = time.perf_counter() + self._rest()
            if self.recorder:
                self.recorder.save(arr, lines)

    def _send_fast(self, geometry, arr, gray, t_cap, always=True):
        """화면 기억으로 찾은 글을 오버레이에 보낸다 ('fast': 띄운 상자 아래 원문 확인도 함께).
        always=False면 기억을 꺼 두었을 때 보내지 않는다 (곧 OCR 결과가 같은 화면으로 확인함)."""
        mem = self.memory  # 설정 창에서 화면 기억을 끄면 Tk 스레드가 None으로 바꿈: 한 번만 읽는다
        found = []
        if mem is not None:
            mem.use_size(geometry[2:])
            found = mem.lookup(gray)
            self.stats["mem"] += len(found)
        elif not always:
            return
        self.out.put(("fast", (geometry, found, arr, gray, t_cap)))

    def _detect_change(self, thumb, t_cap):
        """축소 화면(thumb)으로 지금 OCR할지 정한다 → (까닭 '변화'/'안 멈춤'/'클릭'/'강제' 또는 None, 지난 OCR 화면과 다른가).

        지난번 OCR한 화면과 달라도 바로 앞 캡처와도 다르면(아직 바뀌는 중) 미룬다 (read_sched.py, 가라앉기).
        화면 전환은 미루지 않고 처음 본 캡처에서 바로 오버레이에 ('clear', (찍은 시각, 앞서 인식한 화면을 찍은 시각,
        바뀐 칸 표시))를 보낸다. 화면의 SCENE_FRACTION 넘게 바뀌었으면 표시 없이(None) 모두 지우고, 일부만 크게
        바뀌었으면(홈 배너가 넘어감) 바뀐 칸(|thumb - 앞 화면| > PIXEL_CHANGE를 3x3으로 넓힘)을 보내 그 자리 상자만 지우게 한다.
        """
        # 0.2초마다 바뀐 픽셀을 누적해 '늘 움직이는 부분'(Live2D, 배경 효과)을 배운다
        step = None
        if self.prev_thumb is not None:
            step = np.abs(thumb - self.prev_thumb) > PIXEL_CHANGE
            self.motion += MOTION_ALPHA * (step.astype(np.float32) - self.motion)
        self.prev_thumb = thumb
        static = self.motion < MOTION_MAX
        self.animated = ~static
        if time.time() - getattr(self, "last_motion_log", 0) > 10:
            self.last_motion_log = time.time()
            print(f"움직이는 부분 {1 - static.mean():.0%}", flush=True)
        changed = None
        if self.last_thumb is not None:
            full = np.abs(thumb - self.last_thumb)
            # 움직이는 부분은 빼고, 평소 가만히 있는 부분(UI·글자)이 바뀌었는지만 본다
            delta = full * static
            diff = delta.sum() / max(1, static.sum())
            # 대사 한 줄처럼 작은 변화도 잡도록 '크게 바뀐 픽셀 비율'도 본다
            changed_ratio = (delta > PIXEL_CHANGE).mean()
            changed = full > PIXEL_CHANGE
            whole_ratio = changed.mean()
        else:
            diff, changed_ratio, whole_ratio = 99.0, 1.0, 1.0
        dirty = diff >= CHANGE_THRESHOLD or changed_ratio >= CHANGED_RATIO
        # 아직 바뀌는 중인가: 바로 앞 캡처와 비교 (늘 움직이는 부분은 빼고). 처음 찍은 화면은 비교할 것이 없어 멈춘 것으로
        moving = step is not None and int((step & static).sum()) >= SETTLE_PIXELS
        if dirty and not self.cleared and (diff >= SCENE_CHANGE or whole_ratio >= SCENE_FRACTION):
            whole = changed is None or whole_ratio >= SCENE_FRACTION
            mask = None
            if changed is not None:
                mask = cv2.dilate(changed.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
            self.out.put(("clear", (t_cap, self.last_cap, None if whole else mask)))
            self.cleared = True
            # 새 화면의 움직이는 부분은 다시 배운다 (안 바뀐 칸의 움직임 기억은 그대로)
            if mask is None:
                self.motion[:] = 0
            else:
                self.motion[mask] = 0
            kind = "전환" if whole else "부분 전환"
            self.stats["why"][kind] = self.stats["why"].get(kind, 0) + 1
            print(f"화면 {kind} (변화 {diff:.1f}, 바뀐 비율 {whole_ratio:.0%})", flush=True)
        why = self.sched.decide(t_cap, dirty, moving)
        if why is not None:
            self.last_thumb = thumb
            self.last_cap = t_cap
            self.cleared = False
        return why, dirty

    def analyze(self, arr, w, h):
        """게임 화면 한 장 → (번역 상자 항목들, 합친 OCR 줄들). 녹화 화면 재생(replay.py)도 이것을 쓴다."""
        result, _ = self.ocr(arr)
        # 사전에서 통째로 찾은 줄은 그대로 (나눠 찾기·조각 번역으로 겨우 맞춘 줄만 나눠 본다)
        result = drop_icon_misreads(result or [], h)  # 윗줄('剩余可放置角色：0')과 합쳐지기 전에
        result = split_gaps(result, arr, lambda t: (self.lookup(t) or ("split",))[0] not in ("split", "segment"))
        items = []
        # 지금 어느 화면인지 알면 그 화면에서 자주 틀리는 OCR 문구를 바로잡을 수 있다 (ocr_aliases.tsv)
        screen = classify([text for _, text, _ in result or []], self.screens)
        if not self.offline:  # 녹화 재생으로 보유 오퍼레이터·창고 기록을 바꾸지 않게
            self.record(result or [], arr)
        lines = merge_lines(result or [], w, self.matcher.can_continue, self.matcher.is_entry,
                            lambda t: self.lookup(t, screen) is not None)
        all_boxes = [tuple(int(v) for v in (m["x0"], m["y0"], m["x1"], m["y1"])) for m in lines]
        # 스토리 대사는 대본 순서로 따라가며 번역 (글자가 다 나오기 전에도 대사 전체 번역)
        done = self.story_items(lines, all_boxes, w, h, arr, items) if self.story else set()
        for i, (m, box) in enumerate(zip(lines, all_boxes)):
            if i in done:
                continue
            hit = self.lookup(m["text"], screen, edge_of(box, w))
            if hit and hit[0] == "number" and len(m["text"].strip()) <= 4 and any(
                    -m["line_h"] * 0.5 <= box[1] - it["box"][3] < m["line_h"] * 1.5 and it["box"][0] <= box[2]
                    and box[0] <= it["box"][2] and self.matcher.is_tail_of(m["text"], it.get("full_zh", ""))
                    for it in items):
                # 윗줄 문장의 끝이 줄바꿈된 것 ('…最多可携带干员1' + '1人'): 숫자 문구('1명')로 따로 번역하지 않고 꼬리로
                hit = None
            if hit and self._end_of_above(items, m, box, hit):
                hit = None
            if not hit:
                # 윗줄에서 문장 전체를 이미 번역했으면 줄바꿈된 꼬리는 원문만 가린다
                # (꼬리 줄도 원래 문장을 이어받아, 그 아래 세 번째 줄도 꼬리로 알아본다)
                # 문단 상자 안에 통째로 든 줄도 (_end_of_above와 같은 자리 조건: 꼬리로 판정만 하고 붙이지 않으면
                # 화면 낱말장이 그 줄을 따로 라벨로 띄웠음. 폰 PageReader는 붙임)
                above = next((it for it in items if (-m["line_h"] * 0.5 <= box[1] - it["box"][3] < m["line_h"] * 1.5
                                                     and it["box"][0] <= box[2] and box[0] <= it["box"][2]
                                                     or _inside(it["box"], box, m["line_h"] * 0.5))
                              and self.matcher.is_tail_of(m["text"], it["full_zh"])), None)
                if above is None:
                    above = self._switch_prefix(items, m, box)
                key = None if above else self.vocab.guess(screen, m["text"])
                if above:
                    root_i = above.get("root_i", items.index(above))
                    items.append(item_from({**m, "vertical": False}, box, "tail", m["text"], "", arr,
                                           avail=(box[2] - box[0], box[3] - box[1]), full_zh=above["full_zh"],
                                           root_i=root_i))
                    # 꼬리 줄 자리는 원문만 지우고 비므로, 문장 전체 번역이 그 자리까지 쓰게 한다.
                    # 예전에는 꼬리 줄을 다른 글자로 보고 피해서, 첫 줄 자리에 문단 전체를 아주 작게 눌러 담았음 (스테이지 설명)
                    root = items[root_i]
                    rx0, ry0, rx1, _ = root["box"]
                    aw, ah = root["avail"]
                    # 문단은 원문처럼 여러 줄로 접는다: 원문 줄 수(n_lines)와 단 폭을 적어 두고, 왼쪽으로 비켜서지 않음.
                    # 첫 줄 상자로만 재면 1줄이라 옆 빈 공간으로 한 줄로 길게 펴져 원문 단 밖까지 나갔음 (스토리 소개문)
                    c0, c1 = root.get("col", (rx0, rx1))
                    root["col"] = (min(c0, box[0]), max(c1, box[2]))
                    root["n_lines"] = root.get("n_lines", 1) + 1
                    # 폭은 원문 단까지 (1.2배까지 넓혀 봐도 글자는 거의 같고 단 밖으로만 나갔음: 녹화 session9·app 54)
                    col_w = root["col"][1] - rx0 + int(m["line_h"] * 0.5)
                    below = free_space(box, all_boxes, w, h)[1]  # 마지막 꼬리 줄 아래 빈 공간 (한국어가 더 길어 줄이 늘 때)
                    root["avail"] = (min(max(aw, box[2] - rx0), col_w), max(ah, box[3] - ry0, box[1] + below - ry0))
                    root["room_l"] = 0
                    self._refill_root(items, root_i)
                elif key and key in self.matcher.table:
                    # 잘리거나 가려져 일부만 읽힌 글: 이 화면에 나오는 문구 중 하나로 정해지면 그 번역 ('造站' → 制造站)
                    zh, ko = self.matcher.table[key]
                    items.append(item_from(m, box, "screen", m["text"], display(ko), arr,
                                           avail=free_space(box, all_boxes, w, h), full_zh=zh))
                else:
                    self.note_missing(m["text"], screen)
                continue
            if hit[0] in LEARN_KINDS and not self.offline:
                self.vocab.learn(screen, hit[1])
            items.append(item_from(m, box, hit[0], m["text"], hit[2], arr,
                                   avail=free_space(box, all_boxes, w, h), full_zh=hit[1]))
        # OCR이 못 읽는 그림 글자(홈의 '终端' 로고 등)는 화면 지도에 적힌 자리에 그린다.
        # OCR이 같은 글자를 읽었어도 항상 고정 글자 쪽을 쓴다 (둘이 번갈아 그려지면 위치가 흔들림)
        for box, zh, ko, vertical in labels_for(screen, self.screens, w, h, result or [], arr):
            # 같은 글자를 OCR이 읽은 것 (조각으로 읽은 것 포함: 采购中心 → '中采', '心购')
            same = [it for it in items if boxes_overlap(box, it["box"]) and
                    (it["ko"] == ko or it["full_zh"] == zh or set(normalize(it["zh"])) <= set(zh))]
            # 다른 번역이 그 자리를 대부분 덮고 있을 때만 건너뜀 (말풍선이 살짝 닿은 정도는 그림)
            if any(covered_ratio(box, it["box"]) >= 0.5 for it in items if it not in same):
                continue
            # OCR이 같은 글자를 다른 자리에서 읽었으면 화면 지도의 자리가 틀린 것 (창 크기·비율이 달라서): 그리지 않음
            if any(it["full_zh"] == zh or normalize(it["zh"]) == zh for it in items if it not in same):
                continue
            for it in same:
                items.remove(it)
            bh = box[3] - box[1]
            line_h = int(bh / len(zh)) if vertical else int(bh / max(1, round(len(zh) / 2)))
            items.append(item_from({"line_h": line_h, "vertical": vertical, "text": zh}, box, "label", zh, ko, arr,
                                   avail=free_space(box, all_boxes + [box], w, h), full_zh=zh))
        for panel in (self.recruit_panel(result or [], w, h),
                      self.drops.panel(result or [], w, h) if self.drops else None):
            if panel:
                items.append(panel)
        title = self.story.title_panel() if self.story else None
        if title:
            items.append({"key": "story_title", "how": "panel", "box": (int(w * 0.06), int(h * 0.11), int(w * 0.5), int(h * 0.11)),
                          "line_h": max(20, int(h * 0.03)), "vertical": False, "zh": "", "full_zh": "", "ko": title,
                          "rows": [], "title": title, "screen": (w, h), "avail": (w - 20, h), "bg": (18, 20, 26), "fg": None})
        return items, lines

    def _refill_root(self, items, root_i):
        """앞부분만 보고 고른 문단 첫 줄의 번역에 '?'가 있으면, 꼬리 줄까지 이은 글로 다시 찾아 화면에 보이는 숫자로 채운다.

        첫 줄 '…【迅捷】【灵巧】层数+'만으로는 '+1/2层' 중 어느 것인지 몰라 '+?(라운드당 최대 ?중첩)'으로 나왔는데,
        꼬리 줄 '（每回合至多叠加4层）'에 숫자가 보인다.
        """
        root = items[root_i]
        if root["how"] not in ("prefix", "fuzzy_prefix", "number") or "?" not in root["ko"]:
            return
        tails = [t for t in items if t.get("root_i") == root_i]
        hit = self.lookup(root["zh"] + "".join(t["zh"] for t in tails))
        if not hit or hit[0] in ("split", "segment") or hit[2].count("?") >= root["ko"].count("?"):
            return
        root["ko"], root["full_zh"] = hit[2], hit[1]
        for t in tails:
            t["full_zh"] = hit[1]

    def _end_of_above(self, items, m, box, hit):
        """이 줄에 따로 찾은 번역이 있어도 윗줄 문단의 꼬리로 볼 것인가 (폰 PageReader의 endOfAbove).

        - 4한자 이하의 짧은 줄이 윗줄 문장의 끝 ('快点。'): 대사가 두 번 번역되지 않게
        - 따로 찾은 문장이 윗줄 문장 안에 이미 들어 있는 조각 ('一定生命值' → 'HP', '我方单位的技力恢复速度降低')
        윗줄은 자기 글이 문장 전체보다 짧은 문단 첫 줄(또는 그 꼬리)일 때만: 따로 있는 라벨을 삼키지 않게.
        문단 상자 안에 통째로 든 줄도 같이 본다 (같은 줄 조각을 이어 문단 상자가 이 줄까지 덮음: 한 글자씩 그려지는
        스테이지 설명 안의 '发起“梦境通讯”'이 문단 번역 위에 따로 라벨로 떴음).
        """
        text = m["text"]
        for it in items:
            gap = box[1] - it["box"][3]
            below = (-m["line_h"] * 0.5 <= gap < m["line_h"] * 1.5 and it["box"][0] - m["line_h"] * 2 <= box[2]
                     and box[0] <= it["box"][2])
            if not (below or _inside(it["box"], box, m["line_h"] * 0.5)):
                continue
            full = it.get("full_zh") or ""
            if not full or not self.matcher.is_tail_of(text, full):
                continue
            root = items[it.get("root_i", items.index(it))]
            if len(normalize(root["zh"])) >= len(normalize(full)):
                continue  # 윗줄은 한 줄로 끝난 문장
            if len(HAN.findall(text)) <= 4 and self.matcher.is_end_of(text, full):
                return True
            z = normalize(hit[1])
            if len(HAN.findall(z)) >= 2 and z != normalize(full) and z in normalize(full):
                return True
        return False

    def _switch_prefix(self, items, m, box):
        """윗줄이 앞부분만 보고 고른 문장(prefix)인데 이 줄이 그 문장의 꼬리가 아니면, 앞부분이 같은 다른 문장을 찾아 바꾼다.

        스테이지 효과 설명은 '<心连心>让敌人通过稳固锁链来获取关卡得分；' 뒤가 스테이지마다 달라서, 첫 줄만으로는
        엉뚱한 스테이지의 문장을 골랐다 (번역이 틀리고, 아랫줄은 그 문장의 꼬리가 아니라 번역 없이 남음).
        이 줄과 지금까지의 꼬리 줄이 모두 들어맞는 후보가 있으면 윗줄 번역을 그 문장으로 바꾸고, 이 줄의 윗줄을 돌려준다.
        """
        near = [it for it in items if -m["line_h"] * 0.5 <= box[1] - it["box"][3] < m["line_h"] * 1.5
                and it["box"][0] <= box[2] and box[0] <= it["box"][2]]
        for it in near:
            root_i = it.get("root_i", items.index(it))
            root = items[root_i]
            if root["how"] not in ("prefix", "fuzzy_prefix"):
                continue
            tails = [t for t in items if t.get("root_i") == root_i]
            for zh, _ in self.matcher.prefix_candidates(root["zh"]):
                if zh == root["full_zh"] or not self.matcher.is_tail_of(m["text"], zh):
                    continue
                if not all(self.matcher.is_tail_of(t["zh"], zh) for t in tails):
                    continue
                hit = self.lookup(zh)
                if not hit:
                    continue
                root["ko"], root["full_zh"] = hit[2], zh
                for t in tails:
                    t["full_zh"] = zh
                return it
        return None

    def story_items(self, lines, boxes, w, h, arr, items):
        """스토리 대사·화자 이름을 대본에서 찾아 번역 상자로 넣는다. 처리한 줄 번호들을 돌려준다.

        한 대사가 여러 줄로 읽히면(줄바꿈) 한 상자로 합치고, 아직 나오는 중인 대사는 다 나왔을 때의 자리만큼 상자를 잡아
        처음부터 대사 전체의 번역을 보여 준다.
        """
        got = self.story.observe({i: m["text"] for i, m in enumerate(lines)}, story_ui(lines, w, h))
        groups = {}
        for i, g in got.items():
            if g["kind"] == "name":
                items.append(item_from(lines[i], boxes[i], "story", lines[i]["text"], g["ko"], arr,
                                       avail=free_space(boxes[i], boxes, w, h), full_zh=g["zh"]))
            else:
                groups.setdefault(g["unit"], []).append(i)
        done = {i for i, g in got.items() if g["kind"] == "name"}
        content_w = min(w, h * 16 / 9)  # 게임 창이 16:9보다 넓으면 양옆은 검은 띠
        for unit, idxs in groups.items():
            idxs = self._story_cluster(idxs, boxes, lines, got)
            main = [i for i in idxs if got[i]["kind"] != "part"]
            if not main:
                continue  # 다른 대사 안에 우연히 든 글('好的')만 맞은 것: 사전 쪽에 맡김
            idxs.sort(key=lambda i: (boxes[i][1], boxes[i][0]))
            g = got[main[0]]
            box = tuple(f(boxes[i][k] for i in idxs) for k, f in enumerate((min, min, max, max)))
            line_h = max(lines[i]["line_h"] for i in idxs)
            first = lines[idxs[0]]["text"]
            # 전투 중 팝업 대사(popupdialog)도 한 줄 폭이 대사창과 비슷하다 (0.53~0.55w): 글자가 나오는 동안 첫 두 글자
            # 상자('史都' 79px)에 대사 전체가 15줄 세로 기둥으로 그려지던 것
            if g["ukind"] in ("dialog", "multiline", "narration", "popupdialog"):
                box = self.story.full_box(unit, box, line_h, first, g["zh"], content_w * 0.57, (w, h))
            others = [b for j, b in enumerate(boxes) if j not in idxs]
            text = "".join(lines[i]["text"] for i in idxs)
            items.append(item_from({"line_h": line_h, "vertical": False, "text": text}, box, "story", text, g["ko"], arr,
                                   avail=free_space(box, others, w, h), full_zh=g["zh"]))
            done |= set(idxs)
        return done

    @staticmethod
    def _story_cluster(idxs, boxes, lines, got):
        """같은 대사(unit)로 잡힌 줄들 중 화면에서 한 덩어리로 붙어 있는 것만 (가장 많이 읽힌 덩어리).

        다음 팝업 대사의 첫 두 글자('自走')가 앞 대사의 머리(head)로 잡혀, 떨어진 두 팝업을 덮는 큰 상자가 생기고
        번역이 '…'로 잘렸다. 세로로 1.5줄 안에 붙어 있고 왼쪽 또는 가운데가 맞는 줄만 같은 덩어리로 본다.
        나머지 줄은 처리하지 않은 채로 두어 사전 쪽에 맡긴다.
        """
        if len(idxs) < 2:
            return idxs
        order = sorted(idxs, key=lambda i: (boxes[i][1], boxes[i][0]))
        clusters = [[order[0]]]
        for i in order[1:]:
            prev = boxes[clusters[-1][-1]]
            b = boxes[i]
            lh = max(lines[i]["line_h"], lines[clusters[-1][-1]]["line_h"])
            near = b[1] - prev[3] < lh * 1.5
            aligned = abs(b[0] - prev[0]) <= lh * 2 or abs((b[0] + b[2]) - (prev[0] + prev[2])) <= lh * 4
            if near and aligned:
                clusters[-1].append(i)
            else:
                clusters.append([i])
        if len(clusters) == 1:
            return idxs

        def weight(c):
            return sum(len(lines[i]["text"]) for i in c if got[i]["kind"] != "part")
        return max(clusters, key=weight)

    def record(self, result, arr):
        """오퍼레이터 목록·창고 화면이면 보이는 오퍼레이터·아이템을 기록한다 (사용자가 직접 넘기는 동안 저절로).

        게임에 입력은 보내지 않는다. 오퍼레이터 목록은 정렬 버튼('稀有度' + '等级'/'自定义排序'),
        창고는 탭('养成材料' + '全部'/'消耗物品'/'基础物品')으로 알아본다.
        """
        texts = {normalize(t) for _, t, _ in result}
        if "稀有度" in texts and texts & {"等级", "自定义排序"}:
            if self.char_names is None:
                self.char_names = owned.char_names()
            seen = {}
            for _box, text, _s in result:
                key = normalize(text)
                if key not in self.char_names:
                    hit = self.lookup(text)
                    key = hit[1] if hit and hit[0] == "alias" else key
                if key in self.char_names:
                    seen[self.char_names[key]] = key
            have = owned.load()
            new = {k: v for k, v in seen.items() if k not in have}
            if new:
                have.update(new)
                owned.save(have)
                print(f"보유 오퍼레이터 {len(new)}명 추가 기록 (모두 {len(have)}명)", flush=True)
        if "养成材料" in texts and texts & {"全部", "消耗物品", "基础物品"}:
            if self.depot is None:
                self.depot = depot.Depot()
            if self.depot.T is None:
                return
            found = dict(self.depot.read(arr, self.ocr))
            if found:
                inv = depot.load()
                changed = {k: v for k, v in found.items() if inv.get(k) != v}
                if changed:
                    inv.update(found)
                    depot.save(inv)
                    print(f"창고 {len(changed)}종 기록 (모두 {len(inv)}종)", flush=True)

    def note_missing(self, text, screen):
        """번역하지 못한 중국어 줄을 overlay_missing.tsv에 남긴다 (빠진 번역·OCR 오독을 모아 고치는 데 씀).

        녹화 화면 재생·점검(offline)에서는 남기지 않는다: 같은 녹화를 돌릴 때마다 게임 중 기록에 섞여 들었음.
        """
        if self.offline:
            return
        key = normalize(text)
        if len(HAN.findall(key)) < 2 or key in self.missing:
            return
        self.missing.add(key)
        with open(MISSING, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\t{screen or '-'}\t{text}\n")

    def recruit_panel(self, result, w, h):
        """공개모집 태그 고르기 창이면 4★ 이상 확정 조합 패널 항목 (태그 무리 바로 아래, 자리가 없으면 위)."""
        if not self.recruit:
            return None
        texts = [normalize(text) for _, text, _ in result]
        ids = self.recruit.tag_ids(texts)
        # 태그 고르기 창에만 있는 '招募时限'이 보여야 한다: 모집 목록 화면에도 칸마다 고른 태그가 보여서,
        # 여러 칸의 태그를 모아 엉뚱한 조합('감속 + 강제이동 → 5★')을 냈음
        if len(ids) < 3 or not any("招募时限" in t for t in texts):
            return None
        boxes = [b for b, text, _ in result if normalize(text) in self.recruit.by_zh]
        xs = [p[0] for b in boxes for p in b]
        ys = [p[1] for b in boxes for p in b]
        tag_box = (int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys)))
        line_h = int(np.median([max(p[1] for p in b) - min(p[1] for p in b) for b in boxes]))
        self.owned.refresh()
        rows = self.recruit.describe(ids, owned=self.owned or None)
        return {"key": "recruit", "how": "recruit", "box": tag_box, "line_h": line_h, "vertical": False,
                "zh": "|".join(self.recruit.tags[i]["zh"] for i in ids), "full_zh": "",
                "ko": "\n".join(t for t, _ in rows), "rows": rows, "title": "공개모집 확정 조합 (9시간)",
                "screen": (w, h), "avail": (w - 20, h), "bg": (18, 20, 26), "fg": None}


class Recorder:
    """기록 모드: 화면에 보이는 글자 구성이 바뀔 때마다 게임 화면을 저장 (오프라인 점검용).

    게임 창 영역만, 게임이 맨 앞에 있을 때만 저장한다.
    """

    def __init__(self, folder, min_gap=1.5, limit=2000):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.min_gap, self.limit = min_gap, limit
        self.count = len(list(self.folder.glob("frame_*.png")))
        self.last_sig, self.last_time = None, 0.0

    def save(self, img, lines):
        """img: PIL 그림 또는 RGB 배열 (일꾼은 배열을 넘김: 저장할 때만 그림으로 바꿈)."""
        sig = frozenset(normalize(m["text"]) for m in lines)
        now = time.time()
        if sig == self.last_sig or now - self.last_time < self.min_gap or self.count >= self.limit:
            return
        self.last_sig, self.last_time = sig, now
        self.count += 1
        if isinstance(img, np.ndarray):
            img = Image.fromarray(img)
        img.save(self.folder / f"frame_{self.count:04d}.png")
        print(f"기록 {self.count}장", flush=True)


def open_log():
    """번역 기록 (overlay_log.txt, 덧붙여 씀). LOG_MAX를 넘으면 .old 하나만 남기고 새로 쓴다 (14MB까지 자랐음)."""
    try:
        if LOG.stat().st_size > LOG_MAX:
            LOG.replace(LOG.with_name(LOG.name + ".old"))
    except OSError:
        pass  # 없거나 다른 프로그램이 열어 둠: 그대로 이어 씀
    return open(LOG, "a", encoding="utf-8")


def _pct(values, q):
    """정렬한 값들의 q 분위 (없으면 0)."""
    return values[min(len(values) - 1, int(len(values) * q))] if values else 0


class Overlay:
    # 화면 기록 점검용 하네스는 __init__(Tk 창) 없이 상자 관리만 돌리므로, 새로 붙인 상태는 기본값을 둔다 (바꿀 때는 새로 대입)
    recent_gone = ()   # 최근에 지운 상자 (시각, key, box): 곧 같은 자리로 돌아오면 바로 그림 (_came_back)
    mem_shown = 0      # 이번 통계 구간에 기억으로 띄운 상자 수

    def __init__(self, game, matcher, record_dir=None, snapshot_dir=None, always=False, show_in_capture=False):
        self.game = game
        self.capture_note = None  # 방송·화면 공유에 보이기 상태 (트레이에 표시)
        self.notify = None        # 상태가 바뀌면 부를 함수 (트레이 앱이 넣음)
        self.always = always
        self.snapshot_dir = Path(snapshot_dir) if snapshot_dir else None
        if self.snapshot_dir:
            self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        self.last_img, self.last_snapshot, self.snapshot_count, self.frame = None, 0.0, 0, None
        if self.snapshot_dir:  # 같은 폴더로 다시 켜도 앞 실행의 스냅샷을 덮어쓰지 않게 이어서 번호를 붙임
            self.snapshot_count = len(list(self.snapshot_dir.glob("snap_*.png")))
        self.snapshot_pending = False
        # Tk 창은 처음 뜰 때 입력 포커스를 가져가므로, 뜬 뒤 원래 앞에 있던 창(보통 게임)에 돌려준다
        before = win32gui.GetForegroundWindow()
        # Tk 창은 창 틀(클릭 통과·캡처 제외)과 시간 맞추기(after)에만 쓰고, 내용은 render가 그린 그림을 통째로 올린다
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.update_idletasks()
        self._make_click_through()
        self.layered = render.LayeredWindow(self.hwnd)
        self.push_broken = False  # 레이어드 창에 그림 올리기가 실패하는 중 (창을 숨겨 둠)
        self.root.update()
        if before and win32gui.IsWindow(before) and win32gui.GetForegroundWindow() in (self.hwnd, int(self.root.winfo_id())):
            try:
                win32gui.SetForegroundWindow(before)
            except win32gui.error:
                pass

        # 그리는 방식: natural(원문을 지우고 한국어판처럼) / box(배경색 상자로 덮기). 트레이 메뉴에서 바꿈
        render.STYLE = load_settings().get("render_style", "natural")
        self.events = queue.Queue()
        self.worker = Worker(game, matcher, self.events)
        self.worker.always = always
        if record_dir:
            self.worker.recorder = Recorder(record_dir)
        self.worker.start()
        # 화면 기억 (settings.json "screen_memory": false로 끔)
        # 박사 이름이 든 글은 기억하지 않는다 (기억 파일은 이 컴퓨터의 게임 화면 조각)
        self.memory = screen_memory.ScreenMemory(matcher.nickname) if load_settings().get("screen_memory", True) else None
        self.worker.memory = self.memory
        self.settings_mtime = None  # settings.json을 마지막으로 읽은 때의 수정 시각 (설정 창에서 바꾸면 다시 읽음)
        self.settings_checked = 0.0
        self.last_clear = 0.0     # 마지막으로 화면 전체를 지운 시각 (그보다 먼저 찍은 화면의 인식 결과는 버림)
        self.draw_lat = []        # 이번 통계 구간의 (그린 시각 - 그 화면을 찍은 시각), 초
        if show_in_capture:
            self.set_show_in_capture(True)
        self.visible = True
        self.stop = threading.Event()  # 밖(트레이 앱)에서 끝낼 때
        self.exit_reason = None        # 'F10' / '게임 종료' / '종료 요청'
        self.geometry = None
        self.cover = None  # 게임 화면을 덮은 다른 창들의 자리 (게임 화면 좌표)
        self.shown_items = {}  # 상자 id → {"item": ..., "misses": n, "born": 처음 그린 시각}
        self.next_id = 0
        self.fading = False  # 서서히 나타나는 상자가 있어 곧 다시 그려야 함
        self.log = open_log()
        self.trace_log = open(LOG.with_name("overlay_trace.txt"), "w", encoding="utf-8")
        self.hotkeys = HotKeys((VK_F9, VK_F10))
        self.clicks = ClickWatch()
        self.tick_errors = 0
        self.root.after(30, self.tick)

    def _make_click_through(self):
        self.hwnd = hwnd = int(self.root.wm_frame(), 16)
        self.shown = True
        style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
        style |= (win32con.WS_EX_LAYERED | win32con.WS_EX_TRANSPARENT | win32con.WS_EX_TOOLWINDOW
                  | win32con.WS_EX_NOACTIVATE | win32con.WS_EX_TOPMOST)
        win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, style)
        if not user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE):
            print("경고: 오버레이를 화면 캡처에서 제외하지 못했습니다. 번역 상자가 다시 인식될 수 있습니다.")

    def set_show_in_capture(self, on):
        """방송·화면 공유(OBS, 디스코드)에 번역 상자가 보이게 할지. 켜면 일꾼이 게임 창만 찍기를 시험한 뒤 알려 준다."""
        if on:
            self.capture_note = "확인 중"
            self.worker.want_window_capture = True
        else:
            self._set_excluded(True)  # 먼저 캡처에서 빼고 나서 화면 복사로 돌아간다
            self.worker.want_window_capture = False
            self.worker.window_capture = False
            self.capture_note = None
        if self.notify:
            self.notify(self.capture_note)

    def _set_excluded(self, excluded):
        ok = user32.SetWindowDisplayAffinity(self.hwnd, WDA_EXCLUDEFROMCAPTURE if excluded else WDA_NONE)
        if excluded:
            self.worker.excluded.set()
        print(f"화면 캡처에서 {'제외' if excluded else '보임'}{'' if ok else ' (설정 실패)'}", flush=True)

    def toggle(self):
        """번역 표시 켜기/끄기 (끄면 인식도 멈춤)."""
        self.visible = not self.visible
        self.worker.enabled = self.visible
        self.shown_items.clear()
        self.redraw()
        print("표시 켬" if self.visible else "표시 끔", flush=True)

    def tick(self):
        """30ms마다 (Tk 스레드): 끝낼지, 단축키, 일꾼이 보낸 결과 반영, 다시 그리기.

        한 번 예외가 나도 다음 tick은 꼭 예약한다. 예전에는 예외 하나로 tick이 멈춰 F10·게임 종료 감지·트레이 종료가
        모두 듣지 않았다 (창만 남고 끌 수도 없음).
        """
        try:
            if self._tick_once():
                return
        except Exception:  # noqa: BLE001
            self.tick_errors += 1
            if self.tick_errors <= 5 or self.tick_errors % 100 == 0:
                print(f"화면 반영 중 오류 ({self.tick_errors}번째, 계속 돎):", flush=True)
                traceback.print_exc()
        self.root.after(30, self.tick)

    def _finish(self):
        """끝내기: 저장할 것을 저장하고 창을 닫는다 (하나가 실패해도 나머지는 함)."""
        self.worker.running = False
        for close in ((self.memory.save if self.memory else None), self.worker.vocab.save, self.log.close,
                      self.trace_log.close):
            if close:
                try:
                    close()
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
        self.root.destroy()

    def _cursor_on_game(self):
        if not is_game_foreground(self.game):
            return False
        x, y, w, h = client_rect(self.game)
        cx, cy = win32gui.GetCursorPos()
        return x <= cx < x + w and y <= cy < y + h

    def _tick_once(self):
        """tick 한 번. 끝냈으면 True."""
        keys = self.hotkeys.poll(is_game_foreground(self.game))
        if VK_F10 in keys:
            self.exit_reason = "F10"
        elif not win32gui.IsWindow(self.game):
            self.exit_reason = "게임 종료"
        elif self.stop.is_set():
            self.exit_reason = "종료 요청"
        if self.exit_reason:
            self._finish()
            return True
        if VK_F9 in keys:
            self.toggle()
        if self.clicks.poll(self._cursor_on_game):
            self.worker.on_click()
            self.trace("클릭")

        # 게임이 맨 앞이 아니면 오버레이를 숨김 (보일 때도 포커스는 뺏지 않음)
        show = self.visible and game_active(self.game, self.always) and not self.push_broken
        if show != self.shown:
            win32gui.ShowWindow(self.hwnd, win32con.SW_SHOWNOACTIVATE if show else win32con.SW_HIDE)
            self.shown = show

        changed = False
        # 다른 프로그램 창이 게임 화면 일부를 덮으면 그 창과 겹치는 상자는 그리지 않는다
        cover = window_cover(self.game) if show and self.always else None
        cover = cover[0] if cover else None
        if cover != self.cover:
            self.cover = cover
            changed = True
        caps = []  # 이번에 상자를 바꾼 화면들을 찍은 시각 (그린 시각과 견줌)
        while not self.events.empty():
            kind, payload = self.events.get_nowait()
            if kind == "toggle":
                self.toggle()
            elif kind == "record":
                self.worker.recorder = Recorder(payload) if payload else None
                print(f"점검 기록 {'켬: ' + str(payload) if payload else '끔'}", flush=True)
            elif kind == "show_in_capture":
                self.set_show_in_capture(payload)
            elif kind == "interval":
                self.worker.interval = float(payload)
                print(f"화면 읽기 간격 {payload}초", flush=True)
            elif kind == "style":
                # 그리는 방식을 바꾸면 보이던 상자는 지우고 다음 인식 결과부터 새 방식으로 (원문 지운 조각을 새로 만듦)
                render.STYLE = payload
                changed |= bool(self.shown_items)
                self.shown_items.clear()
                self.worker.last_thumb = None
                print(f"그리는 방식: {payload}", flush=True)
            elif kind == "capture_mode":
                ok, err = payload
                self._set_excluded(not ok)
                self.capture_note = "켜짐" if ok else f"안 됨: {err}"
                print(f"방송·화면 공유에 보이기: {self.capture_note}", flush=True)
                if self.notify:
                    self.notify(self.capture_note)
            elif kind == "stats":
                self._log_stats(payload)
            elif self.screen_event(kind, payload):
                changed = True
                caps.append(payload[{"clear": 0, "fast": 4}.get(kind, 5)])
        if time.time() - self.settings_checked > 1.0:
            self.settings_checked = time.time()
            changed |= self._reload_settings()
        if self.memory:
            self.memory.maybe_save()
        if changed:
            self.redraw()
            now = time.time()
            self.draw_lat += [now - t for t in caps if t]
        return False

    def _log_stats(self, s):
        """STATS_EVERY초 요약 한 줄 (overlay_app_log.txt): 실사용에서 캡처·인식·표시가 얼마나 걸리는지 다음 점검의 근거로."""
        lat, self.draw_lat = sorted(self.draw_lat), []
        mem, self.mem_shown = self.mem_shown, 0
        cap, an = s["cap"], sorted(s["analyze"])
        why = s["why"]
        hit, total = s["ocr_hit"]
        print(f"통계 {s['span']:.0f}초: 캡처 {len(cap)}회 평균 {sum(cap) / len(cap):.0f}ms 최대 {max(cap):.0f}ms"
              f" | OCR {sum(why.get(k, 0) for k in ('변화', '안 멈춤', '클릭', '강제'))}회 (변화 {why.get('변화', 0)},"
              f" 안 멈춤 {why.get('안 멈춤', 0)}, 클릭 {why.get('클릭', 0)}, 강제 {why.get('강제', 0)}) 미룸 {why.get('미룸', 0)}"
              f" | 전환 {why.get('전환', 0)}, 부분 전환 {why.get('부분 전환', 0)}"
              f" | 인식 p50 {_pct(an, 0.5):.0f}ms p90 {_pct(an, 0.9):.0f}ms"
              f" | 글자 캐시 {hit / total if total else 0:.0%} | 기억으로 띄움 {mem} (찾음 {s['mem']})"
              f" | 표시까지 p50 {_pct(lat, 0.5) * 1000:.0f}ms p90 {_pct(lat, 0.9) * 1000:.0f}ms", flush=True)
        # 번역 기록이 실행 중에도 커지면 돌린다
        try:
            self.log.flush()
            if os.fstat(self.log.fileno()).st_size > LOG_MAX:
                self.log.close()
                self.log = open_log()
        except OSError:
            if self.log.closed:  # 돌리다 실패: 기록만 버리고 오버레이는 계속
                self.log = open(os.devnull, "w", encoding="utf-8")

    def _reload_settings(self):
        """settings.json이 바뀌었으면(설정 창·트레이 메뉴) 다시 읽어 바로 반영한다. 다시 그려야 하면 True."""
        try:
            mtime = SETTINGS.stat().st_mtime
        except OSError:
            return False
        if mtime == self.settings_mtime:
            return False
        self.settings_mtime = mtime
        s = load_settings()
        changed = False
        scale = float(s.get("text_scale", 1.0))
        if abs(scale - fit.SCALE) > 1e-6:
            fit.SCALE = scale
            for entry in self.shown_items.values():
                entry["layer_for"] = None  # 띄워 둔 글도 새 크기로 다시 그림
            changed = True
            print(f"글자 크기 {scale:.0%}", flush=True)
        self.worker.interval = float(s.get("capture_interval", INTERVAL))
        want_memory = bool(s.get("screen_memory", True))
        if want_memory != (self.memory is not None):
            if self.memory:
                self.memory.save()
            self.memory = screen_memory.ScreenMemory(self.worker.matcher.nickname) if want_memory else None
            self.worker.memory = self.memory
            print(f"화면 기억 {'켬' if want_memory else '끔'}", flush=True)
        style = s.get("render_style", "natural")
        if style != render.STYLE:
            render.STYLE = style
            changed |= bool(self.shown_items)
            self.shown_items.clear()
            self.worker.last_thumb = None
            print(f"그리는 방식: {style}", flush=True)
        capture = bool(s.get("show_in_capture"))
        if capture != self.worker.want_window_capture:
            self.set_show_in_capture(capture)
        return changed

    def screen_event(self, kind, payload):
        """일꾼이 보낸 화면 소식 하나를 반영한다. 바뀐 게 있으면 True.

        clear  (찍은 시각, 앞서 인식한 화면을 찍은 시각[, 바뀐 칸 표시]): 화면 전환. 표시(축소 화면 크기 bool)가 있으면
               화면 일부만 바뀐 것이라 그 자리(상자의 PARTIAL_CLEAR 넘게)의 상자만 지우고, 남은 상자는 그대로 둔다 (born도)
        fast   화면 기억으로 찾은 글 (일꾼이 OCR 전에 보냄, add_remembered)
        result OCR 인식 결과 (update_items)
        """
        if kind == "clear":
            t = payload[0]
            mask = payload[2] if len(payload) > 2 else None
            gone = [k for k, e in self.shown_items.items()
                    # 전환을 알린 화면보다 나중에 찍은 화면에서 띄운 글은 남긴다
                    if e.get("added", 0) < t
                    and (mask is None or self._animated_ratio(e["item"]["box"], mask) > PARTIAL_CLEAR)]
            if mask is None:
                self.last_clear = max(self.last_clear, t)
            if gone:
                self.trace(f"{'모두' if mask is None else '바뀐 자리만'} 지움(화면 전환) {len(gone)}개")
            for k in gone:
                self._remove(k)
            return bool(gone)
        if not self.visible:
            return False
        if kind == "fast":
            return self.add_remembered(*payload)
        if len(payload) > 5 and payload[5] < self.last_clear:
            return False  # 화면 전환 전에 찍은 화면의 인식 결과: 이미 사라진 화면이라 버림
        return self.update_items(*payload)

    def update_items(self, geometry, items, ms, img=None, animated=None, t_cap=None, gray=None):
        """새 인식 결과를 화면의 상자들과 합친다. 바뀐 게 있으면 True.

        img: 그 화면 (RGB 배열 또는 PIL 그림), gray: 같은 화면의 흑백 (일꾼이 이미 만든 것, 없으면 여기서).
        animated: 축소 화면 크기의 '늘 움직이는 부분' 표시 (Worker.motion). 그 위의 상자는 화면 비교로 지우지 않는다.
        """
        self.last_img = img
        arr = np.asarray(img) if img is not None else None
        if gray is None and arr is not None:
            gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        changed = False
        changed |= self._set_geometry(geometry)
        if self.memory:
            self.memory.use_size(geometry[2:])
        fp = scene = None  # 이 화면의 지문·기억 장면 번호: 처음 배울 글이 나올 때 한 번만 찾는다
        seen = set()
        for it in items:
            # 같은 문구가 여러 곳에 있을 수 있으므로 (목록의 '行动后' 등) 문구 + 가장 가까운 위치로 짝짓는다
            sid = self._match_shown(it, seen)
            cur = self.shown_items.get(sid)
            if cur is None:
                # 짧은 글자는 같은 자리에서 다른 번역이 두 번 연속 나와야 바꾼다 (OCR이 한 번 잘못 읽은 것으로 흔들리지 않게).
                # 다만 조각('想夜')으로 먼저 읽힌 글의 온전한 글('惊奇幻想夜')이면 기다리지 않는다
                old_sid = self._short_rival(it, seen)
                if old_sid is not None and not extends(self.shown_items[old_sid]["item"], it):
                    old = self.shown_items[old_sid]
                    if old.get("pending") == it["ko"]:
                        old["pending_n"] += 1
                    else:
                        old["pending"], old["pending_n"] = it["ko"], 1
                    if old["pending_n"] < 2:
                        seen.add(old_sid)
                        old["misses"] = 0
                        continue
            seen.add(sid)
            if cur is None:
                # 같은 자리의 상자를 바꾸는 것이면(숫자가 붙었다 떨어졌다 하는 '剩余可放置角色：7') 서서히 나타나지 않고 바로
                # 방금 지운 같은 글이 같은 자리로 돌아온 것도 바로 (_came_back)
                replaces = any(overlap_small(e["item"]["box"], it["box"]) >= 0.6 for e in self.shown_items.values())
                if arr is not None:
                    render.attach_patch(it, arr)  # 자연스럽게 그리기: 이 화면에서 원문을 지운 배경 조각
                self.shown_items[sid] = {"item": it, "misses": 0,
                                         "born": 0.0 if replaces or self._came_back(it) else time.time(),
                                         # 이 결과의 화면을 찍은 시각: 화면 전환(clear)·기억(fast) 판단과 같은 기준이어야 함.
                                         # 처리 시각으로 두면 다음 화면의 clear보다 늦어 앞 화면 상자가 한 번 더 남았음
                                         "added": t_cap if t_cap is not None else time.time(), "hits": 1,
                                         "crop": crop_of(gray, it["box"]) if gray is not None else None}
                self.log.write(f"[{it['how']}] {it['zh']}\t→ {it['ko']}\n")
                self.trace(f"새로 {it['zh'][:20]} {it['box']}")
                changed = True
                continue
            cur["misses"] = 0
            cur["pending"] = None  # 원래 번역이 다시 읽혔으므로 바꾸려던 후보는 버림
            cur["hits"] = cur.get("hits", 1) + 1
            if self.memory and gray is not None and cur["hits"] >= screen_memory.MIN_HITS and cur["item"]["ko"] == it["ko"]:
                # 두 번 넘게 같은 자리에 읽힌 글: 화면 기억에 넣는다. 상자마다 한 번만 배우고(mem_entry), 그 뒤로는 본 시각만 고친다
                # (예전에는 다시 읽힐 때마다 장면·글을 모두 훑어 상자 20개에 Tk가 0.2초씩 멈췄음)
                mem = cur.get("mem_entry")
                if mem:
                    mem["seen"] = time.time()
                elif mem is None:
                    if not screen_memory.learnable(it, self.memory.nick):
                        cur["mem_entry"] = False  # 배우지 않는 글 (숫자·대사·박사 이름 등): 다시 보지 않음
                    else:
                        crop = screen_memory.crop_of(gray, it["box"])
                        if crop is not None:  # 밋밋한 그림(나타나는 중)이면 다음에 다시
                            if scene is None:
                                fp = screen_memory.fingerprint(gray)
                                scene = self.memory.scene_for(fp)
                            cur["mem_entry"] = self.memory.learn(it, crop, fp, scene)
            # 번역이 같고 상자가 대부분 겹치면 처음 상자를 그대로 둔다. OCR이 옆 아이콘을 넣었다 뺐다 하며
            # 상자 크기가 바뀌어도(창고 위 '⏰5天' / '5天') 번역 상자가 흔들리지 않게
            # (긴 글인 말풍선·대사는 줄 합치기 결과에 따라 상자가 커질 수 있으므로 매번 새 상자를 따름)
            # 다만 새 상자가 더 넓거나(KEEP_GROW) 원문이 더 길면 새 상자로: 조각('想夜')으로 먼저 띄운 작은 상자가
            # 온전한 글('惊奇幻想夜')을 읽은 뒤에도 그대로 남아 번역이 좁은 자리에 작게 눌려 있었음
            a, b = cur["item"]["box"], it["box"]
            same_place = iou(a, b) >= SAME_PLACE_IOU or covered_ratio(a, b) >= 0.7 or covered_ratio(b, a) >= 0.7
            grows = area(b) > area(a) * KEEP_GROW or len(normalize(it["zh"])) > len(normalize(cur["item"]["zh"]))
            if cur["item"]["ko"] == it["ko"] and same_place and len(it["zh"]) <= SHORT_TEXT and not grows:
                changed |= self._fix_colors(cur, it, arr, animated)
                continue
            if extends(cur["item"], it):
                cur["born"] = 0.0  # 조각 → 온전한 글: 서서히 다시 나타나지 않고 바로 바꿈
            moved = max(abs(a - b) for a, b in zip(cur["item"]["box"], it["box"]))
            resized = abs(cur["item"]["line_h"] - it["line_h"]) > 3 or cur["item"].get("vertical") != it.get("vertical")
            if moved > MOVE_TOLERANCE or resized or cur["item"]["ko"] != it["ko"]:
                why = "번역" if cur["item"]["ko"] != it["ko"] else ("크기" if resized else f"이동{moved:.0f}")
                self.trace(f"바뀜({why}) {cur['item']['zh'][:20]} {cur['item']['box']} → {it['zh'][:20]} {it['box']}")
                if arr is not None:
                    render.attach_patch(it, arr)
                cur["item"] = it
                cur["crop"] = crop_of(gray, it["box"]) if gray is not None else None
                cur.pop("mem_entry", None)  # 자리·번역이 바뀌었으면 다음에 다시 배운다
                changed = True
        # 공개모집 패널은 원문 글자가 아니라 태그 무리 자리를 가리키므로 다른 상자를 지우는 판단에 쓰지 않는다
        seen_boxes = [self.shown_items[s]["item"]["box"] for s in seen if self.shown_items[s]["item"]["how"] not in render.PANELS]
        seen_ko = {self.shown_items[s]["item"]["ko"] for s in seen}
        now = time.time()
        for key in list(self.shown_items):
            entry = self.shown_items[key]
            if key in seen or (t_cap is not None and entry.get("added", 0) > t_cap):
                # 이 인식 결과의 화면보다 나중에 찍은 화면에서 띄운 글은 이 결과로 판단하지 않음.
                # 기억으로 띄운 글은 그 화면을 찍은 시각이 added라, 같은 화면의 OCR 결과로는 판단된다 (add_remembered)
                entry["unseen_since"] = None
                continue
            # 새로 그린 상자가 옛 상자 자리를 대부분 덮거나 같은 번역이 다른 자리에 새로 나왔으면 옛 상자는 바로 지운다
            # (대사가 바뀌었을 때 잔상 방지). 살짝 닿은 이웃 상자('5天' 아래 '仓库')는 해당 없음.
            # 같은 번역 비교는 긴 글만: 짧은 이름은 한 화면에 여럿 있을 수 있다 (기반시설의 숙소 4개를 OCR이 하나 놓칠 때마다 지워졌음)
            moved_text = len(entry["item"]["zh"]) > SHORT_TEXT and entry["item"]["ko"] in seen_ko
            if any(covered_ratio(entry["item"]["box"], b) >= 0.5 for b in seen_boxes) or moved_text:
                self.trace(f"지움(교체) {entry['item']['zh'][:20]} {entry['item']['box']}")
                self._remove(key)
                changed = True
                continue
            # 이번에 읽은 글자가 옛 상자에 조금이라도 걸치면(이벤트 설명 위로 나온 선택지, 다음 화면의 설명문),
            # 옛 글자 그림이 그 자리에 그대로 보일 때만 남긴다. 움직이는 자리라고 몇 초씩 기다리면 새 글자와 겹쳐 보임
            overlapped = any(overlap_small(entry["item"]["box"], b) >= OVERLAP_REPLACE for b in seen_boxes)
            entry["unseen_since"] = entry.get("unseen_since") or now
            # OCR이 이번에 못 읽었으면, 처음 그릴 때 저장한 원문 글자 그림을 주변에서 찾아 본다.
            # 찾으면 글자가 그대로 있는 것(메뉴판이 몇 픽셀 움직였으면 번역 상자도 따라 옮김), 전혀 다르면 바로 지움
            score = None
            if gray is not None and entry.get("crop") is not None:
                score, dx, dy = find_crop(gray, entry["item"]["box"], entry["crop"])
                if score >= MATCH_SAME and blurred(gray, entry["item"]["box"], entry["crop"], dx, dy):
                    # 창이 열리며 뒤 화면이 흐려진 것 (공개모집 태그 창 뒤의 '모집 중지'): 모양은 닮아도 글자는 가려졌음
                    score = 0.0
                if score >= MATCH_SAME:
                    if dx or dy:
                        x0, y0, x1, y1 = entry["item"]["box"]
                        entry["item"] = {**entry["item"], "box": (x0 + dx, y0 + dy, x1 + dx, y1 + dy)}
                        changed = True
                    continue
            # 그림으로 확인할 수 없거나(밋밋한 자리, Live2D 위 말풍선) 애매하면 OCR만 믿고 KEEP_UNSEEN초까지 둔다
            animated_place = animated is not None and self._animated_ratio(entry["item"]["box"], animated) > MOTION_ITEM
            if not animated_place:
                entry["misses"] += 1
            gone = score is not None and score < MATCH_GONE and not animated_place
            unsure_twice = score is not None and entry["misses"] >= MISSES_TO_REMOVE
            if overlapped or gone or unsure_twice or now - entry["unseen_since"] >= KEEP_UNSEEN:
                sc = "-" if score is None else f"{score:.2f}"
                why = "새 글자와 겹침" if overlapped else f"못 읽음 {entry['misses']}회"
                self.trace(f"지움({why}, 글자 그림 {sc}) {entry['item']['zh'][:20]}")
                self._remove(key)
                changed = True
        changed |= self._drop_nested()
        if changed:
            self.log.flush()
            print(f"인식+매칭 {ms:4.0f}ms, 표시 중 {len(self.shown_items)}개", flush=True)
        return changed

    def _fix_colors(self, entry, it, arr, animated):
        """다시 읽은 글(it)의 자리는 처음 상자(entry) 그대로 두되, 창이 나타나는 중에 띄워 색이 달라졌으면 원문을 다시 지우고
        글자색도 맞춘다. 고쳤으면 True.

        처음 한 번은 바로, 그 뒤로는 새 색이 두 번 잇달아 같을 때만: 기반시설의 '生产中'처럼 깜빡이는 글을 읽을 때마다 고치면
        번역도 깜빡인다. 늘 움직이는 배경 위도 같은 까닭으로 하지 않는다.
        """
        old = entry["item"]
        if arr is None or not old["ko"] or old["how"] in render.PANELS or not color_changed(old, it):
            entry["color_seen"] = None
            return False
        if animated is not None and self._animated_ratio(old["box"], animated) > MOTION_ITEM:
            return False
        # 다시 읽은 상자는 몇 px 달라 색도 조금 다르게 잴 수 있으니, 처음 상자 자리에서 잰 색으로 한 번 더 견준다
        new = recolor(old, arr)
        before, entry["color_seen"] = entry.get("color_seen"), new
        if not color_changed(old, new) or (entry.get("color_fixed") and (before is None or color_changed(before, new))):
            return False
        entry["item"], entry["color_fixed"] = render.attach_patch(new, arr), True
        self.trace(f"색 고침 {old['zh'][:20]}")
        return True

    def _set_geometry(self, geometry):
        if geometry == self.geometry:
            return False
        x, y, w, h = geometry
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.geometry = geometry
        return True

    def add_remembered(self, geometry, found, arr, gray, t):
        """화면 기억 결과: 기억한 글 중 아직 안 띄운 것을 바로 띄우고, 띄운 글 중 원문 모양이 사라진 것을 지운다.

        t = 그 화면을 찍은 시각. 띄운 상자의 added를 처리한 시각이 아니라 t로 두어, 곧 올 같은 화면의 OCR 결과가 이 상자도
        판단하게 한다 (예전에는 '나중에 띄운 글'로 보고 건너뛰어, 팝업 글에 70% 덮인 틀린 기억 상자가 그대로 남았음).
        """
        changed = self._set_geometry(geometry)
        animated = self.worker.motion >= MOTION_MAX
        # 원문 글자 모양이 두 번 잇달아 전혀 안 보인 상자는 지움 (다음 OCR 결과까지 기다리지 않음).
        # 보이면 자리를 따라 옮긴다 (홈 메뉴판은 마우스를 따라 조금씩 움직여, 옛 자리 둘레만 찾으면 놓침)
        for key, entry in list(self.shown_items.items()):
            it = entry["item"]
            if it["how"] in render.PANELS or entry.get("crop") is None or entry.get("added", 0) >= t:
                continue
            score, dx, dy = find_crop(gray, it["box"], entry["crop"])
            if score < MATCH_GONE:
                # 홈 메뉴판처럼 크게 움직였을 수 있으니 넓게 한 번 더 찾아 봄
                score, dx, dy = find_crop(gray, it["box"], entry["crop"], SHIFT_SEARCH * 4)
            if score >= MATCH_SAME:
                entry["fast_miss"] = 0
                if dx or dy:
                    x0, y0, x1, y1 = it["box"]
                    entry["item"] = {**it, "box": (x0 + dx, y0 + dy, x1 + dx, y1 + dy)}
                    changed = True
            elif score < MATCH_GONE and self._animated_ratio(it["box"], animated) <= MOTION_ITEM:
                entry["fast_miss"] = entry.get("fast_miss", 0) + 1
                if entry["fast_miss"] >= 2:
                    self.trace(f"지움(빠른 확인, 글자 그림 {score:.2f}) {it['zh'][:20]}")
                    self._remove(key)
                    changed = True
        now = time.time()
        used = set()
        for it in found:
            crop = it.pop("mem_crop", None)
            sid = self._match_shown(it, used)
            if sid in self.shown_items:
                used.add(sid)
                continue
            # 다른 번역이 이미 그 자리에 있으면 OCR 쪽을 믿음
            if any(covered_ratio(it["box"], e["item"]["box"]) >= 0.5 or covered_ratio(e["item"]["box"], it["box"]) >= 0.5
                   for e in self.shown_items.values() if e["item"]["how"] not in render.PANELS):
                continue
            it = render.attach_patch(recolor(it, arr), arr)  # 색은 배울 때가 아니라 지금 화면 것으로
            # 글자 그림은 지금 화면이 아니라 기억에 저장된 것: 지금 화면 조각을 쓰면 그 자리가 가려져 있어도 늘 '그대로 있음'
            self.shown_items[sid] = {"item": it, "misses": 0, "born": 0.0 if self._came_back(it) else now,
                                     "added": t, "hits": 1, "crop": crop if crop is not None else crop_of(gray, it["box"])}
            self.mem_shown += 1
            used.add(sid)
            self.log.write(f"[mem] {it['zh']}\t→ {it['ko']}\n")
            self.trace(f"기억 {it['zh'][:20]} {it['box']} ({it.get('mem')})")
            changed = True
        return changed

    def _drop_nested(self):
        """같은 글을 두 상자가 겹쳐 보이면 오래된 쪽을 지운다. 바뀐 게 있으면 True.

        OCR이 '04:01:23 联络中'을 한 줄로 읽었다가 시각과 '联络中'을 따로 읽기도 해서, 두 번역이 겹쳐 '서칭 서칭 중'으로 보였음.
        한 상자가 다른 상자 안에 대부분 들어 있고 원문도 그 일부일 때만 해당.
        """
        changed = False
        # 띄운 순서로 (born은 바로 그린 상자가 0이라 나이로 쓰면 새 상자가 먼저 지워짐)
        entries = sorted(self.shown_items.items(), key=lambda kv: kv[1].get("added", kv[1].get("born", 0)))
        for key, entry in entries:
            a = entry["item"]
            if key not in self.shown_items or a["how"] in render.PANELS or not a["ko"]:
                continue
            za = normalize(a["zh"])
            for other_key, other in self.shown_items.items():
                b = other["item"]
                if other_key == key or b["how"] in render.PANELS or not b["ko"]:
                    continue
                zb = normalize(b["zh"])
                small, big = (a, b) if len(za) <= len(zb) else (b, a)
                if covered_ratio(small["box"], big["box"]) >= 0.6 and za != zb and \
                        normalize(small["zh"]) in normalize(big["zh"]):
                    # entries가 오래된 순이므로 지금 보는 쪽(key)이 더 오래됨
                    self.trace(f"지움(겹친 같은 글) {a['zh'][:20]} ↔ {b['zh'][:20]}")
                    self._remove(key)
                    changed = True
                    break
        return changed

    def _remove(self, key):
        """상자를 지운다. 곧 같은 글이 같은 자리로 돌아오면 바로 그리도록 잠시 기억해 둔다 (_came_back)."""
        entry = self.shown_items.pop(key)
        now = time.time()
        self.recent_gone = [g for g in self.recent_gone if now - g[0] < COME_BACK]
        self.recent_gone.append((now, entry["item"]["key"], entry["item"]["box"]))

    def _came_back(self, it):
        """방금(COME_BACK초 안) 지운 같은 글(key)이 같은 자리(±COME_BACK_DIST px)로 돌아왔는가: 그러면 서서히 나타나지 않는다."""
        now = time.time()
        return any(now - t < COME_BACK and key == it["key"]
                   and max(abs(p - q) for p, q in zip(box, it["box"])) <= COME_BACK_DIST
                   for t, key, box in self.recent_gone)

    def trace(self, msg):
        """상자가 바뀌거나 지워진 이유 (깜빡임 원인 점검용, overlay_trace.txt)."""
        now = time.time()  # 밀리초까지 (화면 기억으로 띄운 시각과 OCR 결과 시각을 견줄 수 있게)
        self.trace_log.write(f"{time.strftime('%H:%M:%S', time.localtime(now))}.{int(now * 1000) % 1000:03d} {msg}\n")
        self.trace_log.flush()

    def _short_rival(self, it, used):
        """같은 자리(많이 겹침)에 이미 보이는 다른 번역의 짧은 글자 상자 id. 없으면 None."""
        if len(it["zh"]) > SHORT_TEXT:
            return None
        for sid, entry in self.shown_items.items():
            old = entry["item"]
            if (sid not in used and old["ko"] != it["ko"] and len(old["zh"]) <= SHORT_TEXT
                    and iou(old["box"], it["box"]) >= SAME_PLACE_IOU):
                return sid
        return None

    def _animated_ratio(self, box, animated):
        """상자 자리 중 표시된 칸의 비율. animated = 축소 화면 크기 bool ('늘 움직이는 부분', 화면 전환의 바뀐 칸)."""
        if not self.geometry:
            return 0.0
        _, _, w, h = self.geometry
        th, tw = animated.shape
        x0, y0 = int(box[0] * tw / w), int(box[1] * th / h)
        x1, y1 = max(x0 + 1, int(box[2] * tw / w)), max(y0 + 1, int(box[3] * th / h))
        region = animated[y0:y1, x0:x1]
        return float(region.mean()) if region.size else 0.0

    def _match_shown(self, it, used, max_dist=60):
        """새 항목과 짝이 되는 기존 상자의 id. 없으면 새 id.

        - 같은 문구이면서 가장 가까운 상자, 또는
        - 번역문이 같고 위치가 겹치는 상자 (대사가 한 글자씩 나오며 원문은 길어져도 번역은 같음)
        """
        cx, cy = (it["box"][0] + it["box"][2]) / 2, (it["box"][1] + it["box"][3]) / 2
        best, best_d = None, max_dist
        for sid, entry in self.shown_items.items():
            if sid in used:
                continue
            old = entry["item"]
            b = old["box"]
            if old["key"] == it["key"]:
                d = abs((b[0] + b[2]) / 2 - cx) + abs((b[1] + b[3]) / 2 - cy)
            elif old["ko"] == it["ko"] and boxes_overlap(b, it["box"]):
                d = 0
            else:
                continue
            if d < best_d:
                best, best_d = sid, d
        if best is not None:
            return best
        self.next_id += 1
        return self.next_id

    def redraw(self):
        """보이는 상자들을 한 장의 그림으로 그려 창에 올린다. 서서히 나타나는 중이면 잠시 뒤 다시 그린다."""
        if not self.geometry:
            return
        x, y, w, h = self.geometry
        # 큰 상자부터 그려서 옆의 작은 글자('오퍼레이터 관리')가 큰 상자 바탕에 덮이지 않게 하고, 공개모집 패널은 맨 위에
        def order(entry):
            x0, y0, x1, y1 = entry["item"]["box"]
            return (entry["item"]["how"] in render.PANELS, -(x1 - x0) * (y1 - y0))

        now, layers, fading = time.time(), [], False
        for entry in sorted(self.shown_items.values(), key=order):
            if self.cover and any(boxes_overlap(entry["item"]["box"], c) for c in self.cover):
                continue
            # 상자 그림은 항목이 바뀔 때만 새로 그린다 (서서히 나타나는 동안 여러 번 올려도 가볍게)
            if entry.get("layer_for") is not entry["item"]:
                entry["layers"], entry["layer_for"] = render.item_layers(entry["item"]), entry["item"]
            alpha = min(1.0, (now - entry.get("born", 0)) / FADE_IN)
            fading |= alpha < 1
            layers += [(z, img, pos, alpha) for img, pos, z in entry["layers"]]
        # 원문 지우기(층 0)를 모두 먼저, 그 위에 글자(층 1), 정보 패널(층 2)
        layers.sort(key=lambda l: l[0])
        self.frame = render.compose((w, h), [(img, pos, a) for _, img, pos, a in layers])
        ok = self.layered.push(self.frame, x, y)
        if ok != (not self.push_broken):
            # 그림을 못 올리면 창이 회색 판으로 게임을 가리므로 숨긴다 (다음에 성공하면 다시 보임)
            self.push_broken = not ok
            print("번역 창에 그림을 못 올려 숨김" if self.push_broken else "번역 창 그리기 다시 됨", flush=True)
            if self.push_broken:
                win32gui.ShowWindow(self.hwnd, win32con.SW_HIDE)
                self.shown = False
        if fading and not self.fading:
            self.fading = True
            self.root.after(30, self._fade_step)
        if self.snapshot_dir and self.last_img is not None:
            self.save_snapshot()

    def _fade_step(self):
        self.fading = False
        self.redraw()

    def save_snapshot(self):
        """오버레이가 그린 그대로를 게임 화면 위에 합성해 저장 (오버레이 창은 화면 캡처에 안 잡히므로 점검용)."""
        now = time.time()
        if now - self.last_snapshot < 0.5:
            # 너무 자주 저장하지 않되, 마지막 상태는 잠시 뒤 꼭 저장한다
            if not self.snapshot_pending:
                self.snapshot_pending = True
                self.root.after(600, self.save_snapshot)
            return
        self.snapshot_pending = False
        self.last_snapshot = now
        img = self.last_img if isinstance(self.last_img, Image.Image) else Image.fromarray(self.last_img)
        img = img.convert("RGBA")
        if self.frame is not None and self.frame.size == img.size:
            img.alpha_composite(self.frame)
        img = img.convert("RGB")
        self.snapshot_count += 1
        img.save(self.snapshot_dir / "latest.png")
        if self.snapshot_count <= 2000:
            img.save(self.snapshot_dir / f"snap_{self.snapshot_count:04d}.png")

    def run(self):
        print("오버레이 시작. F9: 표시 켜기/끄기, F10: 종료", flush=True)
        self.root.mainloop()


def main():
    import argparse

    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("dict_path")
    ap.add_argument("--record", metavar="DIR", help="화면이 바뀔 때마다 게임 화면을 DIR에 저장 (점검용)")
    ap.add_argument("--always", action="store_true", help="게임이 맨 앞이 아니어도 동작 (게임을 다른 모니터에 띄웠을 때)")
    ap.add_argument("--snapshot", metavar="DIR", help="오버레이가 그린 결과를 게임 화면에 합성해 DIR에 저장 (점검용)")
    args = ap.parse_args()

    game = find_game_window()
    if not game:
        sys.exit(f"'{WINDOW_TITLE}' 창을 찾지 못했습니다. 게임을 창 모드로 켜 주세요.")
    t = time.perf_counter()
    matcher = Matcher(args.dict_path)
    print(f"사전 {len(matcher.keys):,}개 로드 ({time.perf_counter() - t:.1f}초)", flush=True)
    if args.record:
        print(f"기록 모드: {args.record}", flush=True)
    Overlay(game, matcher, args.record, args.snapshot, args.always).run()


if __name__ == "__main__":
    main()
