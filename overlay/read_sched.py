"""PC 화면 읽기(OCR) 시점 규칙. 시각은 초 (화면을 찍은 시각).

  - 화면이 달라졌다가 멈추면 바로 읽는다 (가라앉기). 글자가 한 자씩 그려지거나 창이 미끄러져 들어오는 중에 읽으면 덜 그려진
    조각을 번역하려다 엉뚱한 상자나 '?'가 잠깐 떴다 바뀌었다 (~12-13, 녹화 app_20261205_1014/56).
  - 멈추지 않아도, 달라진 게 없어 보여도 1초마다는 읽는다 (READ_EVERY).
  - 게임을 클릭하면 약 0.1초 뒤에 읽고, 화면이 넘어가는 동안 잠시 0.3초마다 읽는다.

1초·클릭은 12-17 사용자 제안. 12-13에는 멈추기를 1.5초까지 기다리고 가만히 있는 화면은 2→4→8초로 늘려 가며 읽었는데, 이 게임은
배경·Live2D가 늘 움직여 '멈춤'이 드물어(289분 기록: OCR 7,585번 중 90%가 1.5초를 다 기다림) 새 화면의 첫 번역이 1.85초(중간값)나
걸렸다. 클릭은 마우스 버튼 상태를 읽기만 한다 (게임에 입력을 보내지 않음, overlay.ClickWatch).

미루는 동안에도 일꾼은 찍은 화면을 오버레이에 보내 상자 아래 원문이 사라졌는지는 계속 확인한다 (화면 기억 'fast'와 같은 길).
순수 클래스라 게임 없이 시험한다 (test_screen_flow.py).
"""

READ_EVERY = 1.0    # 바뀌는 중이어도, 바뀐 게 없어 보여도 이 시간마다는 읽음
CLICK_FIRST = 0.1   # 클릭하고 이만큼 지나 화면이 바뀌고 있으면 읽음 (클릭한 순간은 아직 옛 화면)
CLICK_GAP = 0.3     # 그 뒤 CLICK_WINDOW 동안은 바뀌는 중이라도 이만큼마다 읽음
CLICK_WINDOW = 1.5  # 클릭한 뒤 이 시간 동안은 화면이 넘어가는 중으로 봄
CLICK_POLL = 0.1    # 그동안 화면을 찍는 간격


class ReadScheduler:
    def __init__(self):
        self.last_read = float("-inf")
        self.dirty_since = None   # 지난 OCR 화면과 달라지기 시작한 때
        self.mid_change = False   # 지난번에 바뀌는 중인 화면을 읽었나 (덜 그려진 글일 수 있음)
        self.moved = False        # 지난번 읽은 뒤로 움직임이 있었나
        self.click_at = float("-inf")  # 마지막으로 게임을 클릭한 때

    def on_click(self, now):
        """게임을 클릭함 (오버레이 Tk 스레드가 부름): 곧 화면이 바뀔 테니 잠시 자주 읽는다."""
        self.click_at = now

    def in_click(self, now):
        return 0 <= now - self.click_at <= CLICK_WINDOW

    def decide(self, now, dirty, moving):
        """캡처 한 장마다: 지금 OCR할 까닭('변화'/'안 멈춤'/'클릭'/'강제') 또는 None(미룸·읽을 것 없음).
        까닭을 돌려주면 이 캡처를 읽은 것으로 친다 (OCR이 실패해도 캡처마다 다시 읽으려 들지 않게).

        dirty: 지난번 OCR한 화면과 다름. moving: 바로 앞 캡처와도 달라 아직 바뀌는 중.
        """
        why = None
        self.moved |= moving
        unread = self.click_at > self.last_read  # 클릭한 뒤로 아직 안 읽음
        if dirty:
            if self.dirty_since is None:
                # 쉬지 않고 바뀌는 화면이면 지난번 읽은 때부터 잰다 (OCR하느라 지난 시간만큼 늦어지지 않게)
                self.dirty_since = self.last_read if self.mid_change else now
            if not moving:
                why = "변화"
            elif self.in_click(now) and (now - self.click_at >= CLICK_FIRST if unread else now - self.last_read >= CLICK_GAP):
                why = "클릭"
            elif now - self.dirty_since >= READ_EVERY:
                why = "안 멈춤"
        else:
            self.dirty_since = None
            if self.mid_change and self.moved and not moving:
                # 바뀌는 중에 읽은 뒤 멈춤: 마지막 한두 글자만 더 그려진 것은 '다름'으로 안 잡히므로 한 번 더 읽음
                why = "변화"
            elif unread and now - self.click_at >= CLICK_GAP:
                # 화면 비교로 못 잡을 만큼 작게 바뀌었을 수 있으니 클릭마다 한 번은 읽음
                why = "클릭"
            elif now - self.last_read >= READ_EVERY:
                why = "강제"
        if why:
            self.last_read = now
            self.dirty_since = None
            self.mid_change, self.moved = moving, False
        return why
