"""화면 기억: 한 번 번역한 글은 원문 글자 모양과 자리를 기억해 두었다가, 같은 모양이 다시 보이면 OCR 없이 바로 띄운다.

OCR(한 화면 0.3초 안팎)을 기다리지 않아 다시 본 화면은 0.1초 안에 번역이 뜬다. 오버레이 기록으로는 새로 그린 번역의
90%가 전에 나온 적 있는 글이었다 (메뉴·버튼 같은 고정 문구는 95~100%).

- 배우기(learn): OCR이 같은 자리에서 두 번 넘게 읽은 글만 (한 번 잘못 읽은 글을 기억하지 않게).
  숫자가 든 글('15天'), 스토리 대사, 줄바꿈 꼬리, 정보 패널, 박사 이름이 든 글은 기억하지 않는다 (숫자 하나 다른 그림도 거의 닮아 보임).
- 장면(scene): 기억한 글은 그때 화면의 작은 흑백 축소 그림(지문)과 함께 묶는다. 확인할 때는 지금 화면과 지문이
  가까운 장면들의 글만 맞춰 본다 (기억이 수천 개여도 한 번에 수십 개만 비교).
- 확인(lookup): 글자 그림을 원래 자리 근처(±SEARCH px)에서 찾아 MATCH 이상 닮으면 기억한 번역을 그 자리에 쓴다.
- 창 크기별로 따로 기억한다 (크기가 바뀌면 자리·글자 크기가 달라짐). user/data/screen_memory/<w>x<h>.pkl.gz
  기억은 이 컴퓨터의 게임 화면 조각이므로 배포판에 넣지 않는다. 박사 이름이 든 조각은 배우지 않고, 예전에 배운 것은 읽을 때 버린다.

빠르기 (오버레이 Tk 스레드가 결과마다 부르므로): 장면 지문은 한 배열에 쌓아 한 번에 거리를 재고, 글은 key → 목록 사전으로
찾는다. 예전에는 장면 1,500개·글 4,400개를 파이썬 반복으로 훑어 다시 읽힌 상자 20개에 0.16~0.25초씩 Tk가 멈췄다.
저장(0.5초)도 lock 안에서 복사만 하고 파일 쓰기는 따로 스레드에서 한다.
"""

import gzip
import pickle
import re
import threading
import time

import cv2
import numpy as np

import paths
from screens import STAR_MISREAD, is_card_misread

FOLDER = paths.USER_DATA / "screen_memory"
FP_SIZE = (48, 27)        # 장면 지문 크기 (가로, 세로)
SCENE_SAME = 10.0         # 지문 차이(픽셀 평균, 0~255)가 이보다 작으면 같은 장면으로 묶음
SCENE_NEAR = 45.0         # 이보다 가까운 장면들의 글을 맞춰 봄 (Live2D 배경은 지문이 꽤 흔들림)
SCENES_TRY = 4            # 가까운 장면을 몇 개까지 볼지
SEARCH = 16               # 기억한 자리에서 이만큼 둘레를 찾음 (홈 메뉴판이 마우스를 따라 조금 움직임)
MATCH = 0.88              # 이만큼 닮아야 같은 글로 봄 (오버레이가 상자를 유지할 때 쓰는 0.75보다 엄격하게)
# 글자 모양 비교(TM_CCOEFF_NORMED)는 밝기·대비에 무관해서, 팝업이 뜨며 뒤 화면이 어둡게 덮여도 '같은 글'로 나왔다.
# 지금 자리의 밝기 대비(표준편차)가 기억한 글자 그림의 이 배보다 작으면 가려진 것으로 보고 띄우지 않는다
CONTRAST_KEEP = 0.8
MIN_HITS = 2              # OCR이 이만큼 읽은 글만 기억
MAX_ENTRIES = 20000       # 창 크기 하나에 기억할 글 수 (넘으면 오래 안 본 것부터 버림)
LEARN_HOWS = {"exact", "label", "alias", "icon", "screen", "fuzzy"}
DIGIT = re.compile(r"[0-9０-９]")
SKIP_FIELDS = {"patch", "layers", "layer_for", "root_i", "mem_crop"}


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


def name_key(nickname):
    """박사 이름 비교용 (vocab.ScreenVocab.learn과 같은 기준: 소문자 앞 5글자, OCR이 뒷부분을 잘라 읽어도 걸리게)."""
    return (nickname or "").lower()[:5]


def has_name(item, nick):
    """박사 이름이 든 글인가. 원문뿐 아니라 번역에도 이름이 들어가므로(matcher.lookup이 '{@nickname}'을 채움) 함께 본다."""
    return bool(nick) and any(nick in str(item.get(k) or "").lower() for k in ("zh", "key", "full_zh", "ko"))


def learnable(item, nick=""):
    return (item.get("how") in LEARN_HOWS and item.get("ko") and not item.get("vertical")
            and not DIGIT.search(item.get("zh", "")) and not has_name(item, nick))


class ScreenMemory:
    def __init__(self, nickname=None):
        self.lock = threading.RLock()  # 오버레이(배우기)와 일꾼 스레드(확인)가 함께 씀
        self.save_lock = threading.Lock()  # 파일 쓰기: 따로 도는 저장과 끝낼 때의 저장이 겹치지 않게
        self.nick = name_key(nickname)
        self.size = None          # 지금 읽어 둔 창 크기 (w, h)
        self.entries = []         # {"item", "crop", "scene", "seen"}
        self.scenes = []          # {"fp", "ids": set, "used"} — fp는 self.fps의 한 줄 (같은 메모리)
        self.by_key = {}          # 글 key → 그 글의 entries 번호들
        self.fps = np.zeros((0, FP_SIZE[1], FP_SIZE[0]), np.float32)  # 장면 지문들 (앞 len(scenes)줄만 씀)
        self.dirty = False
        self.saved_at = time.time()
        self.saving = None        # 따로 도는 저장 스레드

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
            self._drop_names()
            self._drop_icon_misreads()
            self._reindex()

    def _drop_names(self):
        """예전에 배운 글 중 박사 이름이 든 것을 버린다 (이름 자체는 출력하지 않음). 버렸으면 다음 저장 때 파일에서도 빠진다."""
        keep = [i for i, e in enumerate(self.entries) if not has_name(e["item"], self.nick)]
        dropped = len(self.entries) - len(keep)
        if not dropped:
            return
        self._keep_entries(keep)
        self.dirty = True
        print(f"화면 기억: 박사 이름이 든 글 {dropped}개 버림", flush=True)

    def _drop_icon_misreads(self):
        """아이콘을 글자로 잘못 읽고 배운 것을 버린다: 전투 배치 카드 '来信'(편지), 클리어 별 '燃燃烧'(연소)
        (12-17 전에 배운 것, OCR 쪽은 screens.py)."""
        def misread(it):
            zh = it.get("zh", "")
            return is_card_misread(zh, it["box"][1], self.size[1]) or STAR_MISREAD.fullmatch(zh.strip())
        keep = [i for i, e in enumerate(self.entries) if not misread(e["item"])]
        dropped = len(self.entries) - len(keep)
        if dropped:
            self._keep_entries(keep)
            self.dirty = True
            print(f"화면 기억: 아이콘을 잘못 읽은 글 {dropped}개 버림", flush=True)

    def _keep_entries(self, keep):
        """entries 중 keep 번호들만 남기고 장면의 번호를 고친다."""
        keep = sorted(keep)
        remap = {old: new for new, old in enumerate(keep)}
        self.entries = [self.entries[i] for i in keep]
        for s in self.scenes:
            s["ids"] = {remap[i] for i in s["ids"] if i in remap}

    def _reindex(self):
        """읽거나 덜어 낸 뒤 찾기용 색인(key → 번호, 장면 지문 배열)을 다시 만든다."""
        self.by_key = {}
        for i, e in enumerate(self.entries):
            self.by_key.setdefault(e["item"]["key"], []).append(i)
        self._grow(max(64, len(self.scenes) * 2))

    def _grow(self, cap):
        """장면 지문 배열을 cap줄로 늘리고 장면마다 fp가 새 배열의 줄을 가리키게 한다."""
        buf = np.zeros((cap, FP_SIZE[1], FP_SIZE[0]), np.float32)
        for i, s in enumerate(self.scenes):
            buf[i] = s["fp"]
            s["fp"] = buf[i]
        self.fps = buf

    def save(self, force=False):
        """지금 바로 저장 (끝낼 때, 창 크기가 바뀔 때). 따로 도는 저장이 있으면 끝날 때까지 기다린다.

        기다리지 않으면 maybe_save가 막 복사해 간 내용(dirty가 이미 꺼짐)을 쓰는 daemon 스레드가 프로세스 종료와 함께 죽어,
        최대 5분 동안 배운 기억이 사라졌다 (검토에서 찾음).
        """
        t = self.saving
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=30)
        job = self._snapshot(force)
        if job:
            self._write(*job)

    def _snapshot(self, force=False):
        """저장할 내용을 lock 안에서 복사만 한다. 글 항목·글자 그림은 만든 뒤 바뀌지 않으므로 얕게,
        장면의 fp(제자리에서 고침)·ids(늘어남)와 글의 seen만 새로 복사한다."""
        with self.lock:
            if not self.size or not (self.dirty or force):
                return None
            data = {"entries": [dict(e) for e in self.entries],
                    "scenes": [{"fp": s["fp"].copy(), "ids": set(s["ids"]), "used": s["used"]} for s in self.scenes]}
            self.dirty = False
            self.saved_at = time.time()
            return self._path(self.size), data

    def _write(self, path, data):
        with self.save_lock:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp")
                with gzip.open(tmp, "wb", compresslevel=3) as f:
                    pickle.dump(data, f, protocol=pickle.HIGHEST_PROTOCOL)
                tmp.replace(path)
            except OSError as e:
                print(f"화면 기억 저장 실패: {e}", flush=True)
                self.dirty = True  # 다음에 다시

    def maybe_save(self, every=300):
        """Tk 스레드가 자주 부른다: 넘친 기억을 덜어 내고, 저장할 때가 되면 복사만 하고 파일 쓰기는 따로 스레드에서."""
        if len(self.entries) > MAX_ENTRIES:
            with self.lock:
                self._evict()
        if not self.dirty or time.time() - self.saved_at <= every:
            return
        if self.saving is not None and self.saving.is_alive():
            return
        job = self._snapshot()
        if job:
            self.saving = threading.Thread(target=self._write, args=job, daemon=True)
            self.saving.start()

    # ---- 배우기 ----
    def _dists(self, fp):
        """지문 fp와 모든 장면의 차이 (픽셀 평균)."""
        return np.abs(self.fps[:len(self.scenes)] - fp).mean(axis=(1, 2))

    def scene_for(self, fp):
        """지문 fp의 장면 번호 (없으면 새로 만듦). 인식 결과 하나에 한 번만 찾아 learn에 넘긴다."""
        with self.lock:
            n = len(self.scenes)
            if n:
                d = self._dists(fp)
                best = int(d.argmin())
                if d[best] < SCENE_SAME:
                    row = self.fps[best]
                    row *= 0.9
                    row += fp * 0.1
                    return best
            if n >= len(self.fps):
                self._grow(max(64, n * 2))
            self.fps[n] = fp
            self.scenes.append({"fp": self.fps[n], "ids": set(), "used": time.time()})
            return n

    def learn(self, item, crop, fp=None, scene=None):
        """OCR로 확인한 번역 하나를 기억한다. 기억한 항목(entries의 dict)을 돌려준다 (못 배우면 None).

        crop = 그 화면의 원문 글자 그림. scene = 그 화면의 장면 번호 (scene_for), 없으면 fp로 찾는다.
        오버레이는 상자가 처음 MIN_HITS번 읽힐 때 한 번만 부르고, 그 뒤로는 돌려받은 항목의 seen만 고친다.
        """
        if crop is None or not self.size or not learnable(item, self.nick):
            return None
        with self.lock:
            if scene is None or not 0 <= scene < len(self.scenes):
                # 장면 번호를 받지 못했거나, 그 사이 일꾼 스레드가 창 크기를 바꿔 기억을 갈아 끼웠으면 다시 찾는다
                if fp is None:
                    return None
                scene = self.scene_for(fp)
            box = item["box"]
            now = time.time()
            for i in self.by_key.get(item["key"], ()):
                e = self.entries[i]
                b = e["item"]["box"]
                if max(abs(p - q) for p, q in zip(b, box)) <= 8:
                    e["seen"] = now
                    self.scenes[scene]["ids"].add(i)
                    return e
            e = {"item": {k: v for k, v in item.items() if k not in SKIP_FIELDS}, "crop": crop, "scene": scene, "seen": now}
            self.entries.append(e)
            i = len(self.entries) - 1
            self.by_key.setdefault(item["key"], []).append(i)
            self.scenes[scene]["ids"].add(i)
            self.dirty = True
            # 넘친 기억은 maybe_save에서 덜어 낸다: 여기서 덜면 이 결과에서 찾아 둔 장면 번호가 어긋남
            return e

    def _evict(self):
        n = len(self.entries)
        keep = sorted(range(n), key=lambda i: self.entries[i]["seen"])[n - MAX_ENTRIES:]
        self._keep_entries(keep)
        self.scenes = [s for s in self.scenes if s["ids"]]
        self._reindex()
        self.dirty = True

    # ---- 확인 ----
    def lookup(self, gray, fp=None):
        """지금 화면(gray)에 보이는 기억한 글들: [항목 (box는 지금 자리로 옮김, mem_crop = 기억한 글자 그림)]."""
        if not self.entries:
            return []
        fp = fingerprint(gray) if fp is None else fp
        with self.lock:
            if not self.scenes:
                return []
            d = self._dists(fp)
            ids = set()
            now = time.time()
            for i in np.argsort(d)[:SCENES_TRY]:
                if d[i] <= SCENE_NEAR:
                    ids |= self.scenes[i]["ids"]
                    self.scenes[i]["used"] = now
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
            if region[my:my + h, mx:mx + w].std() < crop.std() * CONTRAST_KEEP:
                continue  # 모양은 같아도 대비가 확 줄었음: 팝업 뒤로 어둡게 가려진 글
            dx, dy = rx0 + mx - x0, ry0 + my - y0
            b = e["item"]["box"]
            it = dict(e["item"])
            it["box"] = (b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy)
            it["mem"] = round(float(score), 3)
            it["mem_crop"] = crop  # 오버레이가 이 상자를 확인할 때 쓸 글자 그림 (지금 화면 것이 아니라 기억한 것)
            e["seen"] = now
            found.append((score, it))
        # 같은 자리에 둘 이상 맞으면 더 긴 글, 길이가 같으면 더 닮은 쪽.
        # 조각('想夜')과 온전한 글('惊奇幻想夜')이 둘 다 맞으면 긴 글자 그림까지 맞은 온전한 글이 실제로 있는 것
        # (점수만 보면 작은 조각이 이겨 번역이 좁은 상자에 작게 눌렸음)
        found.sort(key=lambda t: (-len(t[1].get("zh", "")), -t[0]))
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
