"""PC 화면 읽기(OCR) 시점 규칙: 화면이 바뀌는 중에는 미루고, 멈추면 읽는다 (가라앉기). 시각은 초 (화면을 찍은 시각).

예전(~12-13)에는 지난번 OCR한 화면과 다르면 바로 OCR했다. 그래서
  - 글자가 한 자씩 그려지는 중(스테이지 설명·대사)이나 창이 미끄러져 들어오는 중에도 읽어, 덜 그려진 조각을 번역하려다
    엉뚱한 상자나 '?'가 잠깐 떴다 바뀌었고 (녹화 app_20261205_1014/56: 설명 첫 문장만 그려진 화면),
  - 전투처럼 쉬지 않고 바뀌는 화면은 OCR이 쉬지 않고 돌아 게임 부담이 컸고,
  - 멈춘 화면도 2초마다 꼬박꼬박 다시 읽었다.
폰판 CaptureScheduler(가라앉기·강제 간격 늘리기)와 같은 생각을 PC에 맞게 줄였다. 미루는 동안에도 일꾼은 찍은 화면을
오버레이에 보내 상자 아래 원문이 사라졌는지는 계속 확인한다 (화면 기억 'fast'와 같은 길).

순수 클래스라 게임 없이 시험한다 (test_screen_flow.py).
"""

SETTLE_MAX = 1.5   # 계속 바뀌어도 바뀌기 시작한 지 이만큼 지나면 읽음 (쉬지 않는 화면도 1.5초마다는 읽음)
FORCE_MIN = 2.0    # 바뀐 게 없어 보여도 이 시간마다 다시 읽음 (작은 글이 바뀐 것은 화면 비교로 못 잡을 수 있어서)
FORCE_MAX = 8.0    # 다시 읽은 결과가 직전과 같으면 강제 간격을 두 배씩 여기까지 늘림 (2→4→8초)


class ReadScheduler:
    def __init__(self):
        self.last_read = float("-inf")
        self.dirty_since = None   # 지난 OCR 화면과 달라지기 시작한 때
        self.force = FORCE_MIN    # 지금 강제로 다시 읽는 간격
        self.last_sig = None

    def decide(self, now, dirty, moving):
        """캡처 한 장마다: 지금 OCR할 까닭('변화'/'안 멈춤'/'강제') 또는 None(미룸·읽을 것 없음).
        까닭을 돌려주면 이 캡처를 읽은 것으로 친다 (OCR이 실패해도 캡처마다 다시 읽으려 들지 않게).

        dirty: 지난번 OCR한 화면과 다름. moving: 바로 앞 캡처와도 달라 아직 바뀌는 중.
        """
        why = None
        if dirty:
            if self.dirty_since is None:
                self.dirty_since = now
            if not moving:
                why = "변화"
            elif now - self.dirty_since >= SETTLE_MAX:
                why = "안 멈춤"
        else:
            self.dirty_since = None
            # 작은 변화(지난 OCR 화면과 다르다고 할 만큼은 아님)가 이어지는 중이면 강제로 읽는 것도 멈출 때까지 미룸
            # (한계 SETTLE_MAX)
            due = now - self.last_read
            if due >= self.force and (not moving or due >= self.force + SETTLE_MAX):
                why = "강제"
        if why:
            self.last_read = now
            self.dirty_since = None
        return why

    def on_read(self, sig):
        """읽은 결과의 서명(번역할 글 목록). 직전과 같으면 강제 간격을 두 배로, 다르면 처음으로."""
        self.force = min(self.force * 2, FORCE_MAX) if sig == self.last_sig else FORCE_MIN
        self.last_sig = sig

    def reset(self):
        """화면 전환: 늘려 둔 강제 간격을 처음으로."""
        self.force = FORCE_MIN
