"""설정 창 (트레이 '설정…'): 흩어져 있던 트레이 메뉴 설정을 한 창에서 바꾼다.

저장하면 settings.json에 쓰고, 켜져 있는 오버레이가 1초 안에 읽어 바로 반영한다 (Overlay._reload_settings).
박사 이름만 사전을 다시 불러와야 해서 앱을 다시 켜면 반영된다.

  text_scale        글자 크기 배율 (1.0 = 원문과 같은 높이). 방송 화면에서 안 읽히면 키움
  capture_interval  화면 읽기 간격 (초). 길수록 게임 부담이 줄고 번역은 늦게 바뀜
  screen_memory     화면 기억 (다시 본 화면은 OCR 없이 먼저 띄움)
  show_in_capture   방송·화면 공유(OBS·디스코드)에 보이기
  render_style      natural(원문을 지우고 한국어판처럼) / box(배경색 상자로 덮기)
  nickname          게임 속 박사 이름
"""

import json
import tkinter as tk
from tkinter import ttk

import paths

INTERVALS = (0.2, 0.4, 0.7, 1.0, 1.5)
FONT = ("Malgun Gothic", 10)
# 색: 폰 앱 화면·번역 상자처럼 어두운 바탕
BG, PANEL, TEXT, DIM, ACCENT, OK = "#121419", "#20232b", "#ecedf1", "#989ca7", "#ffb238", "#60cc7c"


def load():
    try:
        return json.loads(paths.SETTINGS.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def save(changes):
    """바꾼 값만 지금 파일에 덮어쓴다 (그 사이 트레이 메뉴로 바꾼 다른 값은 그대로)."""
    s = load()
    s.update(changes)
    paths.SETTINGS.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")


def open_window(title, on_close=None, info=None, on_save=None):
    """설정 창을 띄우고 닫힐 때까지 돈다 (부르는 스레드에서 Tk를 따로 씀).
    info: 맨 위에 보일 한 줄 (앱·사전 판, OCR 장치). on_save(바꾼 값): 저장한 뒤 (방송 보이기를 켜면 관리자 권한으로 다시 켬)."""
    s = load()
    root = tk.Tk()
    root.title(f"{title} 설정")
    root.attributes("-topmost", True)
    root.resizable(False, False)
    root.configure(bg=BG)
    root.option_add("*Font", FONT)
    root.option_add("*Background", BG)
    root.option_add("*Foreground", TEXT)
    root.option_add("*activeBackground", PANEL)
    root.option_add("*activeForeground", TEXT)
    root.option_add("*selectColor", PANEL)
    root.option_add("*highlightThickness", 0)

    v_scale = tk.IntVar(value=int(round(float(s.get("text_scale", 1.0)) * 100)))
    v_interval = tk.DoubleVar(value=float(s.get("capture_interval", 0.2)))
    v_memory = tk.BooleanVar(value=bool(s.get("screen_memory", True)))
    v_capture = tk.BooleanVar(value=bool(s.get("show_in_capture")))
    v_natural = tk.BooleanVar(value=s.get("render_style", "natural") == "natural")
    v_nick = tk.StringVar(value=s.get("nickname") or "")
    status = tk.StringVar(value="")

    row = 0
    if info:
        tk.Label(root, text=info, fg=DIM, anchor="w", font=(FONT[0], 9)).grid(row=row, column=0, columnspan=2, sticky="w",
                                                                             padx=12, pady=(10, 0))
        row += 1

    def label(text, note=None):
        nonlocal row
        tk.Label(root, text=text, anchor="w", font=(FONT[0], 10, "bold")).grid(row=row, column=0, sticky="w", padx=12,
                                                                               pady=(12, 0))
        if note:
            tk.Label(root, text=note, fg=DIM, anchor="w", font=(FONT[0], 9)).grid(row=row + 1, column=0, columnspan=2,
                                                                                 sticky="w", padx=12)
        row += 2

    label("글자 크기 (%)", "방송 화면에서 작아 보이면 키우세요. 100 = 원문 중국어와 같은 높이")
    # 어두운 화면에서 손잡이가 보이게 ttk(clam) 막대 + 옆에 지금 값
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("Dark.Horizontal.TScale", background=ACCENT, troughcolor=PANEL, bordercolor=BG,
                    lightcolor=ACCENT, darkcolor=ACCENT)
    scale_row = tk.Frame(root)
    scale_row.grid(row=row, column=0, columnspan=2, sticky="w", padx=12, pady=(4, 0))
    scale_text = tk.Label(scale_row, text=f"{v_scale.get()}%", width=5, anchor="w", font=(FONT[0], 10, "bold"), fg=ACCENT)

    def on_scale(value):
        v = int(round(float(value) / 5) * 5)  # 5% 단위
        v_scale.set(v)
        scale_text.config(text=f"{v}%")

    ttk.Scale(scale_row, from_=70, to=160, orient="horizontal", length=260, variable=v_scale, command=on_scale,
              style="Dark.Horizontal.TScale").pack(side="left")
    scale_text.pack(side="left", padx=(10, 0))
    row += 1

    label("화면 읽기 간격", "길수록 게임 부담이 줄고(버벅임↓), 번역은 조금 늦게 바뀝니다")
    box = tk.Frame(root)
    box.grid(row=row, column=0, columnspan=2, sticky="w", padx=12)
    for v in INTERVALS:
        tk.Radiobutton(box, text=f"{v}초", value=v, variable=v_interval).pack(side="left")
    row += 1

    def check(text, var, note):
        nonlocal row
        tk.Checkbutton(root, text=text, variable=var, anchor="w").grid(row=row, column=0, columnspan=2, sticky="w",
                                                                       padx=8, pady=(8, 0))
        tk.Label(root, text=note, fg=DIM, anchor="w", font=(FONT[0], 9)).grid(row=row + 1, column=0, columnspan=2,
                                                                             sticky="w", padx=32)
        row += 2

    check("화면 기억", v_memory, "한 번 번역한 화면은 다시 볼 때 OCR을 기다리지 않고 먼저 띄웁니다")
    check("방송·화면 공유(OBS·디스코드)에 보이기", v_capture, "켜고 저장하면 관리자 권한으로 다시 켜집니다 (확인 창 한 번)")
    check("한국어판처럼 그리기", v_natural, "원문 글자를 지우고 그 자리에 씁니다 (끄면 배경색 상자로 덮음)")

    label("박사 이름", "게임 속 이름 (Dr. 뒤). 대사에 이름이 든 문장을 찾을 때 씁니다. 앱을 다시 켜면 반영")
    tk.Entry(root, textvariable=v_nick, width=24, bg=PANEL, insertbackground=TEXT, relief="flat") \
        .grid(row=row, column=0, columnspan=2, sticky="w", padx=12, ipady=3)
    row += 1

    def do_save():
        changes = {"text_scale": round(v_scale.get() / 100, 2), "capture_interval": float(v_interval.get()),
                   "screen_memory": bool(v_memory.get()), "show_in_capture": bool(v_capture.get()),
                   "render_style": "natural" if v_natural.get() else "box", "nickname": v_nick.get().strip()}
        save(changes)
        status.set("저장했어요. 1초 안에 반영돼요.")
        if on_save:
            on_save(changes)

    def close():
        root.destroy()
        if on_close:
            on_close()

    buttons = tk.Frame(root)
    buttons.grid(row=row, column=0, columnspan=2, sticky="e", padx=12, pady=12)
    tk.Label(buttons, textvariable=status, fg=OK).pack(side="left", padx=(0, 12))
    tk.Button(buttons, text="저장", width=8, command=do_save, bg=ACCENT, fg="#1e180c", activebackground=ACCENT,
              relief="flat", font=(FONT[0], 10, "bold")).pack(side="left", padx=4, ipady=2)
    tk.Button(buttons, text="닫기", width=8, command=close, bg=PANEL, relief="flat").pack(side="left", ipady=2)
    root.protocol("WM_DELETE_WINDOW", close)
    root.mainloop()


if __name__ == "__main__":
    open_window("명일방주 한국어 오버레이")
