"""화면 기억: 한 번 번역한 글은 원문 글자 모양과 자리를 기억해 두었다가, 같은 모양이 다시 보이면 OCR 없이 바로 띄운다.

OCR(한 화면 0.3초 안팎)을 기다리지 않아 다시 본 화면은 0.1초 안에 번역이 뜬다. 오버레이 기록으로는 새로 그린 번역의
90%가 전에 나온 적 있는 글이었다 (메뉴·버튼 같은 고정 문구는 95~100%).

- 배우기(learn): OCR이 같은 자리에서 두 번 넘게 읽은 글만 (한 번 잘못 읽은 글을 기억하지 않게).
  숫자가 든 글('15天'), 스토리 대사, 줄바꿈 꼬리, 정보 패널은 기억하지 않는다 (숫자 하나 다른 그림도 거의 닮아 보임).
- 장면(scene): 기억한 글은 그때 화면의 작은 흑백 축소 그림(지문)과 함께 묶는다. 확인할 때는 지금 화면과 지문이
  가까운 장면들의 글만 맞춰 본다 (기억이 수천 개여도 한 번에 수십 개만 비교).
- 확인(lookup): 글자 그림을 원래 자리 근처(±SEARCH px)에서 찾아 MATCH 이상 닮으면 기억한 번역을 그 자리에 쓴다.
- 창 크기별로 따로 기억한다 (크기가 바뀌면 자리·글자 크기가 달라짐). user/data/screen_memory/<w>x<h>.pkl.gz
  기억은 이 컴퓨터의 게임 화면 조각이므로 배포판에 넣지 않는다 (박사 이름이 든 조각도 있을 수 있음).
"""

import gzip
import pickle
import re
import threading
import time

import cv2
import numpy as np

import paths

FOLDER = paths.USER_DATA / "screen_memory"
FP_SIZE = (48, 27)        # 장면 지문 크기 (가로, 세로)
SCENE_SAME = 10.0         # 지문 차이(픽셀 평균, 0~255)가 이보다 작으면 같은 장면으로 묶음
SCENE_NEAR = 45.0         # 이보다 가까운 장면들의 글을 맞춰 봄 (Live2D 배경은 지문이 꽤 흔들림)
SCENES_TRY = 4            # 가까운 장면을 몇 개까지 볼지
SEARCH = 16               # 기억한 자리에서 이만큼 둘레를 찾음 (홈 메뉴판이 마우스를 따라 조금 움직임)
MATCH = 0.88              # 이만큼 닮아야 같은 글로 봄 (오버레이가 상자를 유지할 때 쓰는 0.75보다 엄격하게)
MIN_HITS = 2              # OCR이 이만큼 읽은 글만 기억
MAX_ENTRIES = 20000       # 창 크기 하나에 기억할 글 수 (넘으면 오래 안 본 것부터 버림)
LEARN_HOWS = {"exact", "label", "alias", "icon", "screen", "fuzzy"}
DIGIT = re.compile(r"[0-9０-９]")
SKIP_FIELDS = {"patch", "layers", "layer_for", "root_i"}


def fingerprint(gray):
    """장면 지문: 화면 전체를 아주 작게 줄인 흑백 그림."""
    return cv2.resize(gray, FP_SIZE, interpolation=cv2.INTER_AREA).astype(np.float32)


def crop_of(gray, box):
    """상자 자리의 원문 글자 그림. 너무 작거나 밋밋하면 None (overlay.crop_of와 같은 기준)."""
    x0, y0, x1, y1 = (int(v) for v in box)
    crop = gray[max(0, y0):y1, max(0, x0):x1]
    if crop.shape[0] < 6 or crop.shape[1] < 6 or crop.std() < 12:
        return None
    return crop.copy()


def learnable(item):
    return (item.get("how") in LEARN_HOWS and item.get("ko") and not item.get("vertical")
            and not DIGIT.search(item.get("zh", "")))


class ScreenMemory:
    def __init__(self):
        self.lock = threading.RLock()  # 오버레이(배우기)와 빠른 확인 스레드(확인)가 함께 씀
        self.size = None          # 지금 읽어 둔 창 크기 (w, h)
        self.entries = []         # {"item", "crop", "scene", "seen"}
        self.scenes = []          # {"fp", "ids": set, "used"}
        self.dirty = False
        self.saved_at = time.time()

    # ---- 창 크기별 파일 ----
    def _path(self, size):
        return FOLDER / f"{size[0]}x{size[1]}.pkl.gz"

    def use_size(self, size):
        """창 크기가 바뀌면 그 크기의 기억으로 바꾼다 (지금 것은 저장)."""
        size = tuple(int(v) for v in size)
        if size == self.size:
            return
        with self.lock:
            if size == self.size:
                return
            self.save()
            self.size, self.entries, self.scenes = size, [], []
            try:
                with gzip.open(self._path(size), "rb") as f:
                    data = pickle.load(f)
                self.entries, self.scenes = data["entries"], data["scenes"]
                print(f"화면 기억 {size[0]}x{size[1]}: 글 {len(self.entries):,}개, 장면 {len(self.scenes):,}개", flush=True)
            except (OSError, EOFError, pickle.PickleError, KeyError):
                pass

    def save(self, force=False):
        if not self.size or not (self.dirty or force):
            return
        with self.lock:
            data = {"entries": self.entries, "scenes": self.scenes}
            FOLDER.mkdir(parents=True, exist_ok=True)
            tmp = self._path(self.size).with_suffix(".tmp")
            with gzip.open(tmp, "wb", compresslevel=3) as f:
                pickle.dump(data, f, protocol=pickle.HIGHEST_PROTOCOL)
            tmp.replace(self._path(self.size))
            self.dirty = False
            self.saved_at = time.time()

    def maybe_save(self, every=300):
        if self.dirty and time.time() - self.saved_at > every:
            self.save()

    # ---- 배우기 ----
    def _scene_for(self, fp):
        best, best_d = None, SCENE_SAME
        for i, s in enumerate(self.scenes):
            d = float(np.abs(s["fp"] - fp).mean())
            if d < best_d:
                best, best_d = i, d
        if best is None:
            self.scenes.append({"fp": fp.copy(), "ids": set(), "used": time.time()})
            return len(self.scenes) - 1
        s = self.scenes[best]
        s["fp"] = s["fp"] * 0.9 + fp * 0.1
        return best

    def learn(self, item, crop, fp):
        """OCR로 확인한 번역 하나를 기억한다. crop = 그 화면의 원문 글자 그림, fp = 그 화면의 지문."""
        if crop is None or not learnable(item) or not self.size:
            return
        with self.lock:
            scene = self._scene_for(fp)
            box = item["box"]
            for i, e in enumerate(self.entries):
                b = e["item"]["box"]
                if e["item"]["key"] == item["key"] and max(abs(p - q) for p, q in zip(b, box)) <= 8:
                    e["seen"] = time.time()
                    self.scenes[scene]["ids"].add(i)
                    return
            self.entries.append({"item": {k: v for k, v in item.items() if k not in SKIP_FIELDS},
                                 "crop": crop, "scene": scene, "seen": time.time()})
            self.scenes[scene]["ids"].add(len(self.entries) - 1)
            self.dirty = True
            if len(self.entries) > MAX_ENTRIES:
                self._evict()

    def _evict(self):
        keep = sorted(range(len(self.entries)), key=lambda i: self.entries[i]["seen"])[len(self.entries) - MAX_ENTRIES:]
        remap = {old: new for new, old in enumerate(sorted(keep))}
        self.entries = [self.entries[i] for i in sorted(keep)]
        for s in self.scenes:
            s["ids"] = {remap[i] for i in s["ids"] if i in remap}
        self.scenes = [s for s in self.scenes if s["ids"]]

    # ---- 확인 ----
    def lookup(self, gray, fp=None):
        """지금 화면(gray)에 보이는 기억한 글들: [항목 (box는 지금 자리로 옮김)]."""
        if not self.entries:
            return []
        fp = fingerprint(gray) if fp is None else fp
        with self.lock:
            dists = sorted((float(np.abs(s["fp"] - fp).mean()), i) for i, s in enumerate(self.scenes))
            ids = set()
            for d, i in dists[:SCENES_TRY]:
                if d <= SCENE_NEAR:
                    ids |= self.scenes[i]["ids"]
                    self.scenes[i]["used"] = time.time()
            cands = [self.entries[i] for i in ids if i < len(self.entries)]
        H, W = gray.shape
        found = []
        for e in cands:
            crop = e["crop"]
            h, w = crop.shape
            x0, y0 = int(e["item"]["box"][0]), int(e["item"]["box"][1])
            rx0, ry0 = max(0, x0 - SEARCH), max(0, y0 - SEARCH)
            region = gray[ry0:min(H, y0 + h + SEARCH), rx0:min(W, x0 + w + SEARCH)]
            if region.shape[0] < h or region.shape[1] < w:
                continue
            res = cv2.matchTemplate(region, crop, cv2.TM_CCOEFF_NORMED)
            _, score, _, (mx, my) = cv2.minMaxLoc(res)
            if score < MATCH:
                continue
            dx, dy = rx0 + mx - x0, ry0 + my - y0
            b = e["item"]["box"]
            it = dict(e["item"])
            it["box"] = (b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy)
            it["mem"] = round(float(score), 3)
            e["seen"] = time.time()
            found.append((score, it))
        # 같은 자리에 둘 이상 맞으면 더 닮은 쪽
        found.sort(key=lambda t: -t[0])
        out = []
        for score, it in found:
            if any(_overlap(it["box"], o["box"]) > 0.5 for o in out):
                continue
            out.append(it)
        return out


def _overlap(a, b):
    """작은 쪽 넓이에 대한 겹친 넓이 비율."""
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return ix * iy / small if small > 0 else 0.0
