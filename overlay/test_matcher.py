"""사전 찾기(matcher.py)·줄 합치기(layout.py) 시험. pytest 없이 직접 실행한다.

  .venv\\Scripts\\python.exe overlay\\test_matcher.py

게임 기록(overlay_log.txt)과 점검에서 찾은 '확신하며 틀리는 번역'을 기대값으로 담았다.
원칙: 확실하지 않으면 추측해 채우지 않는다 (번역 안 함 또는 '?').
실패가 하나라도 있으면 종료 코드 1. 출력에는 박사 이름을 가린다.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

import paths  # noqa: E402
from layout import merge_lines  # noqa: E402
from matcher import PERCENT_AS_9, Matcher  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ← {detail}" if detail else ""))
    if not ok:
        FAILS.append(name)


def quad(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def main():
    t = time.time()
    m = Matcher(paths.OUT / "dict_zh_ko.json")
    print(f"사전 읽기 {time.time() - t:.1f}초, 더미 번역 뺀 항목 {m.skipped_dummy}개")

    def shown(hit):
        if not hit:
            return "None"
        ko = hit[2].replace(m.nickname, "<박사>") if m.nickname else hit[2]
        return f"{hit[0]} {hit[3]} {ko[:60]!r}"

    def ko_of(text):
        hit = m.lookup(text)
        return hit, (hit[2] if hit else "")

    # 1) '%'를 '9'로 읽은 숫자 고치기는 사전 틀의 같은 자리가 '%'일 때만
    hit, ko = ko_of("攻击力+39%，攻击速度+40")
    check("'+39%'는 그대로 (+3%가 되지 않음)", "+39%" in ko and "+3%" not in ko, shown(hit))
    hit, ko = ko_of("【叙拉古】干员部署后攻击速度+59，持续49秒（受层数影响）")
    check("공격 속도 '+59'는 %가 아님", "+59" in ko and "+5%" not in ko, shown(hit))
    hit, ko = ko_of("攻击力+399，攻击速度+40")
    check("'+399'(틀 자리가 %)는 '+39%'", "+39%" in ko and "+40" in ko, shown(hit))
    hit, ko = ko_of("攻击力+259")
    check("'攻击力+259'는 사전 문장 '攻击力+25%'", "+25%" in ko, shown(hit))
    check("PERCENT_AS_9: 뒤에 %가 있으면 고치지 않음", PERCENT_AS_9.search("+29%") is None)
    # 라벨이 붙은 줄도 같은 교정 (검토에서 찾은 회귀: '+259'가 그대로 나왔음)
    for text in ("效果：攻击力+259", "特性：攻击力+259"):
        hit, ko = ko_of(text)
        check(f"'{text}'는 '+25%'", "+25%" in ko and "+259" not in ko, shown(hit))

    # 2) 숫자 틀이 통째로 맞으면 같은 수치로 시작하는 긴 설명문(앞부분 일치)보다 그쪽
    hit, ko = ko_of("攻击力+50%")
    check("'攻击力+50%'는 '공격력 +50%'만", ko == "공격력 +50%", shown(hit))

    # 3) 숫자 지키기 (라벨+문장 나눠 찾기, 앞 두 글자 떼기에서 숫자가 사라졌음)
    for text, num in (("获得1资金", "1"), ("等级16本局信息", "16"), ("招募6个重装干员", "6")):
        hit, ko = ko_of(text)
        check(f"'{text}'의 숫자 {num}", hit is not None and num in ko, shown(hit))

    # 4) 작전 종료 시간: 라벨 뒤 쉼표
    hit, ko = ko_of("作战结束时间，2026/11/2203:59")
    check("종료 시간에 '03:59'", "03:59" in ko and "2026/11/22" in ko, shown(hit))

    # 5) 한 글자 교정·비슷한 문장이 다른 낱말·반대 뜻으로 바꾸지 않음
    hit, ko = ko_of("特定干员")
    check("'特定干员' ≠ 스페셜리스트", "스페셜리스트" not in ko, shown(hit))
    hit, ko = ko_of("<获得时>")
    check("'<获得时>' ≠ 획득 시간", "획득 시간" not in ko, shown(hit))
    hit, ko = ko_of("是那样的。")
    check("'是那样的。' ≠ '그런 게 아니라'", "아니라" not in ko, shown(hit))
    # 고쳐도 원래 되던 것은 그대로
    hit, ko = ko_of("特种干员")
    check("'特种干员'은 스페셜리스트 (완전 일치)", ko == "스페셜리스트", shown(hit))
    hit, ko = ko_of("从林症结")
    check("'从林症结' → 丛林症结 (한 글자 오독 교정은 유지)", hit is not None and hit[1] == "丛林症结", shown(hit))

    # 6) '(( 더미 텍스트 ))' 번역은 쓰지 않음
    for text in ("3天后刷新", "希望上限+3"):
        hit, ko = ko_of(text)
        check(f"'{text}'가 더미 텍스트가 아님", hit is not None and "더미" not in ko, shown(hit))
    check("사전에 더미 번역이 남지 않음", not any("더미 텍스트" in ko for _, ko in m.table.values()))

    # 7) 꼬리 줄 판정: 비슷하기만 한 다른 문장의 꼬리로 보지 않음
    full = "【阿戈尔】盟约每叠加10层，使自身及周围四格的干员攻击力+1%，持续30秒"
    check("is_tail_of: 攻击速度 줄은 攻击力 문장의 꼬리가 아님",
          not m.is_tail_of("格的干员攻击速度+1，持续30秒", full))
    check("is_tail_of: 같은 문장의 꼬리는 그대로 참", m.is_tail_of("格的干员攻击力+1%，持续30秒", full))
    check("is_tail_of: 한 글자 OCR 오타 꼬리는 참 (千/干)", m.is_tail_of("格的千员攻击力+1%，持续30秒", full))

    # 8) 줄 합치기
    lines = merge_lines([(quad(356, 746, 408, 772), "108", 0.74), (quad(278, 799, 442, 826), "1.2倍声望&龙门币", 0.79)],
                        1600, m.can_continue, m.is_entry, lambda s: m.lookup(s) is not None)
    check("merge_lines: '108'과 '1.2倍声望&龙门币'을 합치지 않음", len(lines) == 2, str([ln["text"] for ln in lines]))
    lines = merge_lines([(quad(100, 100, 700, 130), "【阿戈尔】盟约每叠加10层，使自身及周围", 0.9),
                         (quad(100, 140, 560, 170), "四格的干员攻击力+1%，持续30秒", 0.9)],
                        1600, m.can_continue, m.is_entry, lambda s: m.lookup(s) is not None)
    check("merge_lines: 줄바꿈된 한 문장은 그대로 합침", len(lines) == 1, str([ln["text"] for ln in lines]))
    lines = merge_lines([(quad(100, 100, 160, 130), "区835", 0.9), (quad(100, 140, 300, 170), "攻击速度", 0.9)],
                        1600, m.can_continue, m.is_entry, lambda s: m.lookup(s) is not None)
    check("merge_lines: 아이콘+숫자 잡음 줄은 잇지 않음", len(lines) == 2, str([ln["text"] for ln in lines]))
    # 같은 줄을 OCR이 둘로 쪼개 글자 0.7개만큼 겹친 상자 (녹화 app_20261205_1014/373)
    lines = merge_lines([(quad(24, 466, 315, 487), "<战斗中>部署时【阿戈尔】盟约每叠加20层，", 0.9),
                         (quad(303, 468, 409, 486), "使自身及周围四", 0.9),
                         (quad(24, 486, 228, 504), "格的干员攻击速度+1，持续30秒", 0.9)],
                        1280, m.can_continue, m.is_entry, lambda s: m.lookup(s) is not None)
    check("merge_lines: 크게 겹친 같은 줄 조각도 이어 문단 하나로", len(lines) == 1, str([ln["text"] for ln in lines]))
    # 문단 셋째 줄이 쪼개지고 오른쪽 조각이 1px 위 (녹화 app_20261205_1014/551): 왼쪽부터 이어 1040까지 한 문단
    lines = merge_lines([(quad(273, 254, 451, 275), "所有干员生命值+48%（受层数影响）", 0.9),
                         (quad(272, 276, 1010, 301), "<在场3名不同【坚守】干员>场上非【坚守】干员受到伤害时，所受伤害的40%由【坚", 0.9),
                         (quad(274, 302, 390, 324), "守】干员平均承担", 0.9),
                         (quad(389, 301, 1009, 325), "【坚守】干员受到伤害时，伤害来源受到1040点法术伤害（受层数影响，每0.2", 0.9),
                         (quad(272, 325, 640, 349), "秒至多触发1次）和持续5秒的40%的脆弱效果", 0.9)],
                        1280, m.can_continue, m.is_entry, lambda s: m.lookup(s) is not None)
    check("merge_lines: 문단 중간 줄의 오른쪽 조각을 그 줄에 이음", len(lines) == 1 and "1040" in lines[0]["text"],
          str([ln["text"][:20] for ln in lines]))
    hit, ko = ko_of(lines[0]["text"])
    check("merge_lines: 이은 문단의 숫자가 화면 값(1040)", "1040" in ko and "?" not in ko, ko)
    # 한 글자씩 그려지는 중인 스테이지 설명 (녹화 app_20261205_1014/56): 덜 그려진 조각 때문에 이은 문장 전체는 못 찾아도
    # 찾히는 가장 긴 앞부분까지는 한 문단으로 남김 (예전에는 모든 줄을 낱낱이 되돌려 첫 줄만 남았음)
    p56 = [("所以趁早出发吧。趁变成无趣的大人", 962, 203, 1232, 224), ("前", 962, 226, 967, 247), ("，趁", 1002, 226, 1003, 247),
           ("小仙女和魔", 1034, 226, 1076, 247), ("法还在身边", 1109, 226, 1128, 247), ("，趁目", 1163, 226, 1236, 247),
           ("之所及的", 960, 245, 1009, 271), ("整片天地都还属", 1052, 245, 1128, 271), ("于你。", 1159, 245, 1193, 271),
           ("我方单位的技力恢复速度降低", 960, 268, 1188, 292), ("“明晰梦域”>位于", 974, 289, 1089, 313),
           ("其上", 1111, 289, 1125, 313), ("的干员获得", 1179, 289, 1240, 313), ("额外技力恢复", 962, 312, 1009, 336),
           ("，可以", 1123, 312, 1127, 336), ("发起“梦境通讯”", 1170, 312, 1240, 336),
           ("“觉醒道标”>在周围生", 966, 334, 1085, 358), ("成“明晰梦", 1212, 334, 1241, 358)]
    lines = merge_lines([(quad(x0, y0, x1, y1), t, 0.9) for t, x0, y0, x1, y1 in p56], 1280, m.can_continue, m.is_entry,
                        lambda s: m.lookup(s) is not None)
    check("merge_lines: 통째로 못 찾는 문단은 찾히는 앞부분까지 남김",
          "于你。" in lines[0]["text"] and m.lookup(lines[0]["text"]) is not None, str([ln["text"][:12] for ln in lines]))
    # 따로인 두 줄 아래 문단이 붙은 것 (녹화 app_20261205_1014/424): 위 두 줄을 떼고 문단은 한 덩어리로
    p424 = [("携带装备的【维多利亚】干员伤害提升至125%（受层数影响）", 285, 254, 753, 278),
            ("<每叠加25层>获得一件带有随机特殊效果的维式重锤", 288, 280, 693, 301),
            ("<在场6名不同【维多利亚】干员>【维多利亚】干员每携带1件装备攻击力+40%携带进阶装", 287, 302, 999, 326),
            ("备改为+80%", 286, 326, 388, 348)]
    lines = merge_lines([(quad(x0, y0, x1, y1), t, 0.9) for t, x0, y0, x1, y1 in p424], 1280, m.can_continue, m.is_entry,
                        lambda s: m.lookup(s) is not None)
    check("merge_lines: 위에 붙은 따로인 줄을 떼고 문단은 한 덩어리 (녹화 424)",
          len(lines) == 3 and lines[2]["text"].endswith("备改为+80%") and m.lookup(lines[2]["text"]) is not None,
          str([ln["text"][:14] for ln in lines]))
    # 사전에 없는 넓은 줄 20개: 되돌릴 때 사전 찾기가 줄 수의 제곱으로 늘지 않음 (예전 190번·8초, 12-12 검토)
    calls = []

    def counting(s):
        calls.append(s)
        return m.lookup(s) is not None
    wide = [(quad(100, 100 + 30 * i, 900, 124 + 30 * i), f"这是字典里没有的第{i}行测试文字内容相当长一些" + ("。" if i % 3 == 2 else ""), 0.9)
            for i in range(20)]
    lines = merge_lines(wide, 1280, m.can_continue, m.is_entry, counting)
    check("merge_lines: 못 찾는 넓은 문단 되돌리기의 사전 찾기 수", len(calls) <= 30 and len(lines) == 20,
          f"찾기 {len(calls)}번, 줄 {len(lines)}")

    # 8-1) 고친 규칙이 원래 맞던 것을 막지 않는지 (전후 비교에서 찾은 경우)
    hit, ko = ko_of("视想博物馆")
    check("'视想博物馆' → 폴리비전 박물관 (폰 시험 자료와 같음)", ko == "폴리비전 박물관", shown(hit))
    hit, ko = ko_of("乌尔比")
    check("잘린 이름 '乌尔比' → 울피아누스", ko == "울피아누스", shown(hit))
    hit, ko = ko_of("理想城")
    check("'理想城' → 이상적인 도시", ko == "이상적인 도시", shown(hit))
    hit, ko = ko_of("<第三段>")
    check("'<第三段>'은 번역 안 함 (폰 시험 자료와 같음)", hit is None, shown(hit))
    hit, ko = ko_of("技能开启时普通攻击会造成法不伤害")
    check("'术'을 '不'로 읽은 오타는 부정 글자로 보지 않음", "마법 대미지" in ko, shown(hit))
    hit, ko = ko_of("确认准备吗？当前尚有未使用的指令，确认不使用指令进入战斗吗？本局不再提")
    check("뒤에 붙은 다음 줄의 '不'은 세지 않음", ko.startswith("준비를 확정"), shown(hit))
    hit, ko = ko_of("<战斗中>【伊比利亚】每叠加2层，本干员攻击力+1")
    check("줄 끝에서 잘린 '+1'(뒤에 %)은 앞부분 일치로 '+1%'", "+1%" in ko, shown(hit))
    hit, ko = ko_of("<战斗中>部署时【阿戈尔】盟约每叠加20")
    check("뒤가 다른 틀이 여럿이면 다른 숫자('10회')를 보이지 않음", "10회" not in ko, shown(hit))
    hit, ko = ko_of("攻击力+45%，停止攻击并专心")
    check("라벨 나누기가 숫자 '45%' 한가운데를 자르지 않음", "+45 " not in ko, shown(hit))
    hit, ko = ko_of("手动触发022秒")
    check("앞자리 0은 같은 숫자로 봄 ('022秒' → 22초)", "22초" in ko, shown(hit))
    hit, ko = ko_of("予愿安洁莉娜攻击628")
    check("스탯 줄 '이름 攻击 628'이 다른 설명문으로 가지 않음", "대미지" not in ko and "628" in ko, shown(hit))

    # 9) 앞부분이 비슷한 문장이 여럿이어도 실행할 때마다 같은 결과 (_fuzzy_prefix 동점)
    fp = m._fuzzy_prefix("【阿戈尔】盟约每叠加10层，使自身及周围四格")
    check("_fuzzy_prefix: (점수, 키, 테이블, 동점) 모양", fp is None or len(fp) == 4, str(fp and (fp[0], fp[3])))

    # 10) 숫자는 순서가 아니라 값으로 짝지음 (한국어 어순이 달라 '1회'와 '25%'가 자리를 바꿨음)
    hit, ko = ko_of("携带者每次造成伤害时，额外造成2次相当于自身攻击力30%的法术伤害")
    check("값으로 짝짓기: '30%에 해당하는 … 2회'", "30%에 해당" in ko and "2회" in ko, shown(hit))
    hit, ko = ko_of("携带者每次造成伤害时，额外造成1次相当于自身攻击力2")
    check("줄 끝에서 잘린 '2'(사전 25%)는 값으로 쓰지 않음", "1회" in ko and "2회" not in ko and "공격력의 2" not in ko,
          shown(hit))
    hit, ko = ko_of("首次受到伤害后获得隐匿，持续1")
    check("잘린 '持续1'을 '1초'로 단정하지 않음", "1초" not in ko, shown(hit))
    # 앞 숫자가 가려 안 보이면 뒤 숫자를 첫 자리에 넣지 않음 (앞뒤 글자로 짝짓기)
    hit, ko = ko_of("<战斗中>每次开启技能时使已激活的【迅捷】【灵巧】层数+（每回合至多叠加4层）")
    check("'层数+（…叠加4层）': 4는 최대 중첩 자리", "최대 4" in ko and "+4" not in ko, shown(hit))
    hit, ko = ko_of("2026/11/07 03:59剩余10天")
    check("붙은 날짜·시각 '0703'을 한 숫자로 보지 않음", "2026/11/07 03:59" in ko and "10일" in ko, shown(hit))
    hit, ko = ko_of("【沙洲梦魔】被动效果：获得3名【萨尔贡】干员后使当前调查看度中心升级消耗资金-3（当前进度0/3），调度中心每个等级至多生效1次")
    check("'{@tag}' 자리에 숫자를 넣지 않음 (-30 아님)", "-30" not in ko and "-3" in ko and "최대 1회" in ko, shown(hit))

    # 11) 박사 이름을 모를 때 (배포판 첫 실행): '{@nickname} 박사' → '박사', 'Dr.{@nickname}' → '박사' (폰과 같음)
    from matcher import with_nickname
    check("이름 없음: '{@nickname} 박사' → '박사'", with_nickname("{@nickname} 박사, 안녕.", "") == "박사, 안녕.")
    check("이름 없음: 'Dr.{@nickname}' → '박사'", with_nickname("Dr.{@nickname}, 나는 여기 있어.", None) == "박사, 나는 여기 있어.")
    check("이름 있음: 그대로 넣음", with_nickname("{@nickname} 박사", "TESTDOC") == "TESTDOC 박사")
    saved, m.nickname = m.nickname, None
    try:
        zh = next(zh for zh, ko in m.table.values() if ko.startswith("{@nickname} 박사") and len(zh) > 12)
        hit, ko = ko_of(zh)
        check("이름 없음: 사전 대사에 '박사 박사'가 없음", bool(ko) and "박사 박사" not in ko and "{@nickname}" not in ko,
              ko[:40])
    finally:
        m.nickname = saved

    print()
    if FAILS:
        print(f"실패 {len(FAILS)}개: " + ", ".join(FAILS))
        sys.exit(1)
    print("모두 통과")


if __name__ == "__main__":
    main()
