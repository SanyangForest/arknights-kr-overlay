"""묶음마다 다르게 옮긴 이름을 하나로 맞춘다 (extra/claude_*.tsv).

원문에 그 이름이 있는 줄에서만 번역의 다른 표기를 정한 표기로 바꾸고,
받침이 달라지면 바로 뒤 조사(은/는, 이/가, 을/를, 과/와, 으로/로)도 맞춘다.
정한 표기와 근거는 chunks/NAME_NOTES.md 참고.

규칙이 공식 표기를 거꾸로 덮어쓰지 않게, 적용 전에 규칙마다 out/dict_zh_ko.tsv의 공식 문장(i18n/excel/story)에서
원문이 든 문장의 번역에 바꿀 표기(old)와 정한 표기(fixed)가 몇 번 나오는지 센다. 공식이 old를 더 많이 쓰면
그 규칙은 거부하고 보고한다 (예전에 고해 차량→고해차, 암갑수→록아머비스트처럼 공식과 반대로 바꾼 규칙이 있었음).
또 한 줄의 원문에 다른 용어가 있고 그 용어의 공식 번역이 old와 같으면 그 줄에서는 바꾸지 않는다
(邪魔 '붕괴체'→'데몬' 규칙이 같은 줄의 坍缩体(공식 '붕괴체')까지 데몬으로 바꿨던 일).

규칙 다음에는 번역문의 중국식 줄표 '——'를 공식 한국어판 관례대로 바꾼다 (fix_dashes, 아래 설명).

사용법: python unify_names.py [--dry] [--report] [--files 'claude_content_*.tsv']   (--files 기본: claude_*.tsv)
  --report: 규칙마다 공식 문장에서 old/fixed가 나온 수를 모두 보임
"""

import argparse
import re
import sys
from pathlib import Path

from tsvio import esc, unesc

ROOT = Path(__file__).parent

# (원문, 바꿀 표기, 정한 표기). 긴 표기를 먼저 둔다.
RULES = [
    ("大铁屯", "대철 마을", "대철둔"),
    # 위기 협약 '涤墨作战': KR 52.12.0 공식 표기 '적묵 작전'
    ("涤墨", "세묵", "적묵"),
    ("涤墨", "척묵", "적묵"),
    ("大涌泉镇", "대용천 마을", "큰 용솟는 샘물 마을"),
    ("太阳谷", "태양 계곡", "선밸리"),
    ("鼷兽", "생쥐 짐승", "무스비스트"),
    # 泡影国: 공식 '호우에이국' (공식 문장 124개 중 113개). 예전 규칙은 공식에 없는 '포영국'으로 바꿨다
    ("泡影国", "물거품 나라", "호우에이국"),
    ("泡影国", "포영국", "호우에이국"),
    ("黑流", "흑류 수해", "블랙 플로우 수해"),
    ("黑流", "흑류", "블랙 플로우"),
    # 통합 전략 6 '沉沦者的黑流树海': 공식 한국어가 없어 나무위키 표기를 따름 (문서 '침몰자의 블랙 플로우')
    ("黑流树海", "블랙 플로우 수해", "블랙 플로우"),
    ("黑流树海", "블랙 플로우 밀림", "블랙 플로우"),
    ("沉沦者", "가라앉은 자", "침몰자"),
    ("树海", "수해", "숲"),
    ("实托邦", "실토피아", "프랙토피아"),
    ("理想域", "이상역", "이상향 영역"),
    ("理想源", "이상원", "이상향 근원"),
    ("黑流地脉", "블랙 플로우 지맥", "블랙 플로우의 지맥"),
    ("症结之核", "병근의 핵", "병폐의 핵심"),
    ("猎犬proto", "하운드 proto", "사냥개 Proto"),
    ("猎犬Proto", "하운드 Proto", "사냥개 Proto"),
    ("访客", "방문자", "방문객"),
    ("埃斯特菲尼娅", "에스테피니아", "에스테파니아"),
    # 告解车: 공식 '고해 차량' (공식 문장 57개 모두). 예전 규칙은 거꾸로 '고해차'로 바꿨다
    ("告解车", "고해차", "고해 차량"),
    ("兽主", "짐승의 주인", "비스트 아리스토크랫"),
    # 생물 이름은 공식 '~비스트' 계열 표기로 (term_rules.tsv 참고)
    ("牙兽", "아수", "터스크비스트"),
    ("裂兽", "찢개수", "맹글러비스트"),
    # 岩甲兽: 공식 '암갑수' (공식 문장 14개 모두). 예전 규칙은 거꾸로 새로 정한 '록아머비스트'로 바꿨다
    ("岩甲兽", "록아머비스트", "암갑수"),
    ("钳兽", "집게 짐승", "글룸핀서"),
    ("角跳兽", "뿔뛰기 짐승", "레포리비스트"),
    ("牧兽", "목축 짐승", "스톡비스트"),
    ("瘤兽", "혹 짐승", "치스티비스트"),
    ("瘤兽", "혹짐승", "치스티비스트"),
    ("循兽", "순환 짐승", "백비스트"),
    ("循兽", "길잡이 짐승", "백비스트"),
    ("鼷兽", "마우스비스트", "무스비스트"),
    ("角兽", "뿔짐승", "혼비스트"),
    # 灵绒兽: 공식 '스피릿 벨벳비스트' (공식 문장 9개 모두 띄어 씀, 12-12 고침)
    ("灵绒兽", "영융수", "스피릿 벨벳비스트"),
    ("灵绒兽", "스피릿벨벳비스트", "스피릿 벨벳비스트"),
    ("绒绒兽", "보송보송 짐승", "벨벳비스트"),
    ("兽亲", "페로의 짐승 친척", "페로 비스트 스튜어드"),
    ("兽亲", "짐승 친족", "비스트 스튜어드"),
    ("苔生兽", "보송보송 짐승", "모스백비스트"),
    ("牙兽", "이빨 짐승", "터스크비스트"),
    ("牙兽", "투스비스트", "터스크비스트"),
    ("钳兽", "집게 비스트", "글룸핀서"),
    ("鳞兽", "비늘짐승", "린수"),
    ("绒绒兽", "융융수", "벨벳비스트"),
    ("岩甲兽", "바위갑옷 짐승", "암갑수"),
    ("兽亲转学生", "동물 친구 전학생", "비스트 스튜어드 전학생"),
    ("特别课外活动部", "특별 과외 활동부", "특별과외활동부"),
    # 일반 단어(새, 짐승, 친구)로 옮겨진 생물 이름. 문맥을 보고 한 줄씩 정한 것
    ("停留在种植园的羽兽", "새들과, 그 새들이", "파울비스트들과, 그 파울비스트들이"),
    ("羽兽玩偶", "새 인형", "파울비스트 인형"),
    ("几只羽兽正争抢着一条死循兽", "새 몇 마리가 죽은 짐승의", "파울비스트 몇 마리가 죽은 백비스트의"),
    ("“玻利瓦尔”的循兽", "이름의 이 짐승에게", "이름의 이 백비스트에게"),
    ("等待投食的羽兽", "새 떼처럼", "파울비스트 떼처럼"),
    ("溺水的循兽", "물에 빠진 짐승은", "물에 빠진 백비스트는"),
    ("惊起一片羽兽", "깃털 짐승 떼가", "파울비스트 떼가"),
    ("鳞兽的鳔", "물고기의 부레를", "린수의 부레를"),
    ("低飞的羽兽", "낮게 나는 날짐승은", "낮게 나는 파울비스트는"),
    ("被羽兽叼走了", "새가 물어 갔어요", "파울비스트가 물어 갔어요"),
    ("那头牙兽", "엄니 비스트는", "터스크비스트는"),
    ("菲林兽亲", "필라인 짐승들에게", "필라인 비스트 스튜어드들에게"),
    ("沃尔珀兽亲", "불포 짐승,", "불포 비스트 스튜어드,"),
    ("沃尔珀兽亲", "종이로 접은 불포 인형", "종이로 접은 불포 비스트 스튜어드"),
    ("佩洛兽亲", "페로 친구", "페로 비스트 스튜어드"),
    ("羽兽正轻盈地", "새들이 가볍게", "파울비스트들이 가볍게"),
    ("作羽兽散", "새들처럼 흩어져", "파울비스트들처럼 흩어져"),
    ("我的小循兽", "제 작은 동물 친구를", "제 작은 백비스트를"),
    # 생息演算2(沙洲遗闻) 용어: 한섭 52.2.0(2026-10-28)에 공식 번역이 들어옴. 남은 직접 번역 문장도 공식 표기로
    ("罗德岛新基地", "로도스 아일랜드 새 기지", "로도스 아일랜드 신기지"),
    ("罗德岛采集基站", "로도스 아일랜드 채집 기지국", "채집기지"),
    ("临时采集基站", "임시 채집 기지국", "임시 채집기지"),
    ("采集基站", "채집 기지국", "채집기지"),
    # 通讯基站은 공식도 갈림: 생息演算 건물 이름은 '통신기지', 스토리는 '통신 기지국'·'통신 기지'(공식 문장에서 '통신 기지국' 12번,
    # '통신기지' 5번). 문맥을 모르고 한쪽으로 몰면 공식과 어긋나므로 규칙을 두지 않는다
    ("核心能源基站", "핵심 에너지 기지국", "코어 에너지 스테이션"),
    ("整箱的医疗用品", "상자째 의료용품", "의료용품 상자"),
    ("整箱的饮料", "상자째 음료", "음료 상자"),
    ("整箱的能量剂", "상자째 에너지제", "활력제 상자"),
    ("整箱的武器", "상자째 무기", "무기 상자"),
    ("整箱的防护器具", "상자째 방어형 기구", "방호구 상자"),
    ("整箱的装备", "상자째 장비", "장비 상자"),
    ("整箱的工具", "상자째 공구", "공구 상자"),
    ("整箱的外勤用品", "상자째 외근 용품", "외근용품 상자"),
    ("整箱的器械", "상자째 기계 장비", "장치 상자"),
    ("整箱的口粮", "상자째 식량", "식량 상자"),
    ("木材能源转化装置", "목재 에너지 변환 장치", "목재 에너지 전환 장치"),
    ("被通缉的研究员", "수배된 연구원", "수배 중인 연구원"),
    ("营养液喷洒器", "영양액 살포기", "영양액 분사기"),
    ("酿造加工厂", "양조 가공 공장", "양조 가공소"),
    ("制备加工厂", "조제 가공 공장", "정제 가공소"),
    ("药品供给站", "의약품 보급소", "약품 공급소"),
    ("食品供给站", "식품 보급소", "식품 공급소"),
    ("补给车直行轨道", "보급차 직선 레일", "보급차 직선 궤도"),
    ("补给车轨道", "보급차 레일", "보급차 궤도"),
    ("待清理材料", "정리할 재료", "미정리 재료"),
    ("种植槽", "재배 상자", "재배용기"),
    ("灌溉装置", "물 대기 장치", "관개 장치"),
    ("清幽盆栽", "그윽한 분재", "고즈넉한 분재"),
    ("景观建筑", "조경 건물", "경관 시설"),
    ("统筹系统", "총괄 시스템", "통합 시스템"),
    ("拟树虫", "나무 의태충", "의목충"),
    ("建造评分", "건설 점수", "건설 평점"),
    ("建设值", "건설치", "건설 수치"),
    ("休整期", "정비 기간", "휴식기"),
    ("干亚麻", "마른 아마", "건조 아마"),
    ("引雷针", "유뢰침", "피뢰침"),
    ("农牧", "농목", "농축산"),
    # 자원 木板/布匹는 공식 '목판'/'원단'. 스토리의 나무판자·직물은 그대로 둔다
    ("份木板", "나무판", "목판"),
    ("份<color=#{0}>木板", "나무판", "목판"),
    ("交付木板", "나무판", "목판"),
    ("份布匹", "직물", "원단"),
    ("份<color=#{0}>布匹", "직물", "원단"),
    ("交付布匹", "직물", "원단"),
    ("称霸布匹", "직물", "원단"),
    # 생息演算의 图纸는 공식 '도면' (스토리 속 图纸는 '설계도'도 써서 줄을 골라 바꿈)
    ("支援起重机图纸", "지원 - 크레인 설계도", "크레인 도면"),
    ("支援轰隆隆图纸", "지원 - 럼블 설계도", "럼블 도면"),
    ("加工台图纸", "설계도", "도면"),
    ("盆栽图纸", "설계도", "도면"),
    ("初始获得：", "설계도", "도면"),
    ("图纸携带策略", "설계도", "도면"),
    ("售货部可购买图纸", "설계도", "도면"),
    ("包括图纸与粗制赤金", "설계도", "도면"),
    ("累计获得", "설계도", "도면"),
    ("随机图纸", "설계도", "도면"),
    # 예전 용어집(목록 순서로 짝지어 어긋남)에서 그대로 옮겨진 것
    ("确定性混沌", "구름 위의 자각몽", "결정론적 혼돈"),
    ("海渊巡游", "겁진고금", "심해 순회"),
    ("文艺复兴", "'규칙 파괴'", "'르네상스'"),
    # 11/1 업데이트(时间啊，向前！·기록 스토리): 공식 문장 속 표기로 맞춤 (2026-11-01, out/dict_zh_ko.tsv 공식 문장에서 확인)
    ("萨卡兹", "사르카즈", "살카즈"),
    ("伦蒂尼姆", "론디니움", "런디니움"),
    ("中央集团军", "중앙 군단", "중앙군단"),
    ("首都卫戍军团", "위수 군단", "위수군단"),
    ("圣骏堡", "그라이퍼부르크", "디에티 그라이퍼부르크"),
    ("远北", "극북", "크라이니 세베르"),
    ("涅瓦湖", "네바 호", "네바 호수"),
    ("纠察队", "규찰대", "감시팀"),
    ("菲奥莉特", "피올레트", "피올렛"),
    ("扎莫列斯", "자모레스", "자모레스크"),
    ("图利斯卡亚", "툴리스카야", "툴스카야"),
    ("拉齐萨拉", "라치사라", "라치자라"),
    ("拉齐萨尔", "라치사르", "라치자르"),
    ("雅特利亚斯", "아르투리아스", "아르토리우스"),
    ("纳斯佳", "나스챠", "나스탸"),
    ("赫拉托夫", "헬라토프", "흐라토프"),
    ("拉辛", "라신", "라진"),
    ("科罗萨", "코로사", "콜로살"),
    ("彼得拉设夫斯基", "페트라셰프스키 모임", "페트라솁스키 팀"),
    ("彼得拉设夫斯基", "페트라셰프스키", "페트라솁스키"),
    ("灰厅", "회색 홀", "그레이홀"),
    ("再来一杯", "'한 잔 더'", "'딱 한 잔만 더'"),
    ("女妖河谷", "밴시 계곡", "밴시 협곡"),
    ("河谷", "계곡", "협곡"),
    ("德蒙塔诺", "데몬타노", "데 몬타노"),
    ("蒙特卢佩", "몬테루페", "몬텔루페"),
    ("贝尔莎", "베르타", "베르사"),
    ("精英及领袖", "엘리트 및 리더", "정예 및 리더"),
    ("精英及领袖", "엘리트 및 지도자", "정예 및 리더"),
    ("精英敌人", "엘리트 적", "정예 적"),
    ("“足迹”", "'발자취'", "'발자국'"),
    ("塞梦珂", "세묜코", "사이몬크"),  # 공식 스토리 표기 (사이몬크 시)
    # 이벤트 지역 이름(The Dying Light Ends): 한자음 그대로 옮겼던 것
    ("残照终尽", "잔조종진", "다하는 잔광"),
    # 邪魔: 공식은 '데몬' (공식 문장 170개). 묶음마다 붕괴체/사악한 마/사마/악마로 갈렸던 것
    ("邪魔", "사악한 마", "데몬"),
    ("邪魔", "사마", "데몬"),
    ("邪魔", "붕괴체", "데몬"),
    ("邪魔", "무시무시한 악마", "무시무시한 데몬"),
    # 테리토리야의 영역 '国度'는 공식 보스 텍스트의 [국가]. 코드네임을 밝히는 대사(…那个名词，“国度”)는 이름 그대로
    ("“国度”的扩散", "테리토리야", "국가"),
    ("“国度”还在蔓延", "테리토리야", "국가"),
    ("弥漫“国度”", "테리토리야", "국가"),
    ("不属于乌萨斯的“国度”", "테리토리야", "국가"),
    ("对“国度”内", "테리토리야", "국가"),
    ("“国度”无所谓", "테리토리야", "국가"),
    ("而是“国度”", "테리토리야", "국가"),
    ("就连“国度”", "테리토리야", "국가"),
    # 공식 번역이 없는 용어: 아카라이브 명일방주 채널의 11/1 신규 오퍼·이벤트 소개 번역글 표기
    ("触发型效果", "발동형 효과", "촉발성 효과"),
    ("狂躁损伤", "광조 피해", "광조 손상"),
    ("翻板", "회전판", "트랩 도어"),
    ("暗阱", "숨은 함정", "부비트랩"),
    ("暗阱", "암정", "부비트랩"),
    ("失效的记录", "효력을 잃은 기록", "유효하지 않은 기록"),
    ("地钻", "땅굴 드릴", "천공기"),
    ("卸石", "채석 인부", "석재 운반 노동자"),
    ("卸石", "채석 죄수", "석재 운반 죄수"),
    ("斯密特", "늙은 슈미트", "스미트 영감"),
    # 焰狐龙梓兰: 공식 '염호룡 오키드' (공식 문장 8개 모두). 예전엔 나무위키 '음양인 오키드'로 바꿨다
    ("焰狐龙梓兰", "화염 호룡 오키드", "염호룡 오키드"),
    ("焰狐龙梓兰", "타마미츠네 오키드", "염호룡 오키드"),
    ("焰狐龙梓兰", "음양인 오키드", "염호룡 오키드"),
    # 나무위키 표기 (오퍼레이터 문서). 스킬·재능 이름 자체는 extra/community_namu.tsv, 여기는 문장 속 인용
    ("焰狐龙", "화염 호룡", "염호룡"),
    ("“冲蚀”", "'침식'", "'부식'"),
    ("“与海为敌”", "'바다를 적으로'", "'바다에 맞서서'"),
    ("“以假乱真”", "'진짜 같은 가짜'", "'거짓으로 숨긴 진실'"),
    ("“危言耸听”", "'과장된 경고'", "'놀라운 허세'"),
    ("贵族血统", "'귀족 혈통'", "'고귀한 혈통'"),
    ("“座浅”", "'좌초'", "'착저'"),
    ("“触礁”", "'암초 충돌'", "'좌초'"),
    ("“塔纳托斯的囚锁”", "'타나토스의 족쇄'", "'타나토스의 사슬'"),
    ("“开辟明日的剑刃”", "'내일을 여는 칼날'", "'내일을 개척하는 칼날'"),
    ("“全弹发射”", "'전탄 발사'", "'전탄 전개'"),
    ("“启动狂宴模式”", "'광연 모드 가동'", "'오르기아 모드 기동'"),
    ("“龙卷箭”", "'회오리 화살'", "'사이클론 애로'"),
    ("“重力自定义”", "'중력 커스터마이즈'", "'중력 커스터마이징'"),
    ("还不走？", "'아직도 안 가?'", "'안 가고 뭐 해?'"),
    ("慢慢走~", "'살펴 가~'", "'천천히 가~'"),
    ("不准走！", "'못 가!'", "'가지 마!'"),
    ("“伞下乘荫”", "'우산 아래 그늘'", "'양산 아래의 그늘'"),
    ("“科技与传统仪式”", "'과학기술과 전통 의식'", "'기술과 전통 의식'"),
    ("“高压回填斩”", "'고압 충전 베기'", "'고압회전베기'"),
    ("“超高输出属性解放斩”", "'초고출력 속성 해방 베기'", "'초고출력 속성해방베기'"),
    ("“龙之箭”", "'용의 화살'", "'용화살'"),
    ("“临界瞬爆”", "'임계 순폭'", "'임계 폭발'"),
    ("“标记射击”", "'표식 사격'", "'표적 사격'"),
    # 2026-12-12 점검: 예전 묶음에 남은 비공식 용어. 비율은 out/dict_zh_ko.tsv 공식 문장 중 원문에 그 용어가 든 것에서 정한 표기가 나온 수
    # 联合政府(볼리바르): 공식 '연립정부' 44/48 (띄어 쓴 '연립 정부' 2 포함, '연합 정부' 3)
    ("联合政府", "연합 정부", "연립정부"),
    ("联合政府", "연합정부", "연립정부"),
    # 天灾: 공식 '재앙' 1650/1677 (천재지변 7, 천재 1, 재해 1). 天灾云 '재앙 구름', 小型天灾 '소규모 재앙'
    ("天灾", "천재지변", "재앙"),
    ("天灾", "천재", "재앙"),  # 天才(천재)가 같은 줄에 있으면 건너뜀 (RULE_EXCEPT)
    ("天灾", "재해", "재앙"),  # 灾害·灾难(재해)이 같은 줄에 있으면 건너뜀
    # 적 이름(괄호 표시, 통합 전략 문구): 공식 적 도감 이름 (enemy_handbook_table, 威龙은 공식 문장 속 <랩터>도 1)
    ("<寒霜>", "<서리>", "<프로스트>"),
    ("<霜锐>", "<서리칼날>", "<프로스트샤프>"),
    ("<威龙>", "<위룡>", "<랩터>"),
    ("<妖怪>", "<요괴>", "<요마>"),
    ("<御4>", "<어4>", "<디펜더-4>"),
    ("<屠夫>", "<도살자>", "<도축자>"),
    # 血债账款: 공식 '벤데타' 17/18
    ("血债账款", "혈채 장부", "벤데타"),
    # 杜林人: 공식 '두린족' 242/303 (나머지는 '두린')
    ("杜林人", "두린", "두린족"),
    # 瓦伊凡: 공식 '와이번' 152/153
    ("瓦伊凡", "바이번", "와이번"),
    # 眠兽: 공식 '슬럼버풋' 23/23
    ("眠兽", "잠자는 짐승", "슬럼버풋"),
    # 赏金猎人: 공식 '바운티 헌터' 176/184 (우리 묶음도 019는 바운티 헌터, 043만 현상금 사냥꾼)
    ("赏金猎人", "현상금 사냥꾼", "바운티 헌터"),
    # 생息演算 등 아이템·생물 이름: 공식 이름 항목과 공식 문장 (蟹壳碎片 21/21, 蟹钳 10/10, 碎壳螈 6/6 = '다이묘 쇄각원' 포함)
    ("蟹壳碎片", "게 껍데기 파편", "크랩 조각"),
    ("蟹钳", "게 집게", "크랩 집게"),
    ("蟹笼", "게 통발", "크랩 통발"),
    ("碎壳螈", "깨진 껍질 도롱뇽", "쇄각원"),
    ("碎壳螈", "껍질깨기 도롱뇽", "쇄각원"),
    # 引路人: '별님은 잠들기 싫어'의 롤랑 호칭. 묶음 사이 길잡이 16 / 안내인 4로 갈렸던 것을 길잡이로 (공식 문장도 길잡이 5로 가장 많음).
    # 스킬 이름 '길 잃은 자의 안내인'(迷途的引路人, 나무위키)은 그대로 (RULE_EXCEPT)
    ("引路人", "안내인", "길잡이"),
    # 术师: 공식 '캐스터' 1085 / '술사' 96 (그 96도 대부분 연금술사·점성술사 같은 합성어). 합성어 줄은 건너뜀 (RULE_EXCEPT)
    ("术师", "술사", "캐스터"),
    # 地毯: 공식 '카펫' 226/239. 卫兵: 공식 '위병' 163/185 (守卫·警卫 같은 다른 말이 든 줄은 건너뜀)
    ("地毯", "양탄자", "카펫"),
    ("卫兵", "경비병", "위병"),
    # 원문의 영문 코드네임을 영문 그대로 둔 줄: 공식 문장은 한글로 씀 (라이디언 177/179, 로고스 186/187, 만트라 100/100,
    # 터치 21/22, Miss.Christine '미스 크리스틴', Mechanist는 스토리 문장에서 '메커니스트')
    ("Raidian", "Raidian", "라이디언"),
    ("Mechanist", "Mechanist", "메커니스트"),
    ("Miss.Christine", "Miss.Christine", "미스 크리스틴"),
    ("Logos", "Logos", "로고스"),
    ("Touch", "Touch", "터치"),
    ("Mantra", "Mantra", "만트라"),
    # 같은 종류 (공식: 스톰아이 38/38, 샤프 64/64, 피스 24/24, 미저리 107/107, 가드 56/56, 메딕 8/8, 화이트스미스 9/9,
    # 에이스 87/89, 이샤-믈라, 보스 7/7). 机械师는 공식 스토리 문장이 '메커니스트' (우리 '메카니스트'와 섞였음)
    ("Stormeye", "Stormeye", "스톰아이"),
    ("Sharp", "Sharp", "샤프"),
    ("Pith", "Pith", "피스"),
    ("Misery", "Misery", "미저리"),
    ("Guard", "Guard", "가드"),
    ("Medic", "Medic", "메딕"),
    ("Whitesmith", "Whitesmith", "화이트스미스"),
    ("Ace", "Ace", "에이스"),
    ("Ishar-mla", "Ishar-mla", "이샤-믈라"),
    ("BOSS", "BOSS", "보스"),
    ("机械师", "메카니스트", "메커니스트"),
]

# 규칙을 쓰지 않을 줄: 원문에 이 말이 있으면 old가 그 말의 번역일 수 있어 그 줄은 건너뜀
RULE_EXCEPT = {
    ("天灾", "천재"): ("天才",),
    ("天灾", "재해"): ("灾害", "灾难"),
    ("引路人", "안내인"): ("迷途的引路人",),
    ("术师", "술사"): ("炼金术师", "魔术师", "占星术师", "咒术师", "幻术师", "秘术师", "奇术师", "巫术师", "战术师", "法术师", "医术师"),
    ("卫兵", "경비병"): ("守卫", "警卫", "门卫", "警备", "看守"),
    ("Guard", "Guard"): ("Guardian",),
    ("Sharp", "Sharp"): ("Sharpshooter",),
    ("Medic", "Medic"): ("Medical", "Medicine"),
    ("Ace", "Ace"): ("Aces",),
}


def excepted(zh, term, old):
    return any(x in zh for x in RULE_EXCEPT.get((term, old), ()))

# (받침 있을 때, 없을 때). 긴 것부터 찾는다.
PARTICLES = [
    ("으로", "로"), ("이에요", "예요"), ("이었", "였"), ("이야", "야"), ("이라", "라"),
    ("이랑", "랑"), ("이나", "나"), ("이다", "다"),
    ("은", "는"), ("이", "가"), ("을", "를"), ("과", "와"),
]
CLOSERS = ["</color>", "</>", ">", "」", "』", "》", "】", "]", ")", "'", "’", "\"", "”"]


def batchim(word):
    """마지막 글자의 받침: None(없음), 'ㄹ', 'other'."""
    c = word[-1]
    if not "가" <= c <= "힣":
        return None
    jong = (ord(c) - 0xAC00) % 28
    return None if jong == 0 else ("ㄹ" if jong == 8 else "other")


def particle_for(word, pair):
    with_b, without_b = pair
    b = batchim(word)
    if pair[0] == "으로":
        return "으로" if b == "other" else "로"
    return with_b if b else without_b


def replace_name(ko, old, new):
    out, i = [], 0
    while True:
        j = ko.find(old, i)
        if j < 0:
            out.append(ko[i:])
            return "".join(out)
        # 이미 정한 표기 안에 든 것(자모레스크 속 '자모레스')은 두 번 바꾸지 않는다
        o = next((o for o in range(len(new) - len(old) + 1)
                  if j - o >= i and new.startswith(old, o) and ko.startswith(new, j - o)), None)
        if o is not None:
            out.append(ko[i:j - o] + new)
            i = j - o + len(new)
            continue
        out.append(ko[i:j])
        out.append(new)
        k = j + len(old)
        # 이름을 감싼 닫는 기호(<채집기지>가, '원단'을) 뒤의 조사도 맞춘다
        while (close := next((c for c in CLOSERS if ko.startswith(c, k)), None)):
            out.append(close)
            k += len(close)
        for pair in PARTICLES:
            hit = next((p for p in pair if ko.startswith(p, k)), None)
            if hit:
                # '이' 뒤에 한글이 이어지면 조사가 아닌 다른 말일 수 있다 (예: '이번').
                nxt = ko[k + len(hit):k + len(hit) + 1]
                if hit == "이" and nxt and "가" <= nxt <= "힣":
                    break
                out.append(particle_for(new, pair))
                k += len(hit)
                break
        i = k


OFFICIAL_SOURCES = {"i18n", "excel", "story"}
DICT_TSV = ROOT / "out" / "dict_zh_ko.tsv"


def load_official(path=DICT_TSV):
    """build_dict.py가 만든 사전에서 공식 문장(출처에 i18n/excel/story가 있는 줄)만: [(zh, ko)]."""
    rows = []
    with open(path, encoding="utf-8", newline="") as f:
        next(f)
        for line in f:
            cols = line.rstrip("\n").split("\t")
            if len(cols) >= 4 and not OFFICIAL_SOURCES.isdisjoint(cols[3].split(",")):
                rows.append((unesc(cols[0]), unesc(cols[1])))
    return rows


def shadow_terms(official, rules):
    """old 표기 → 공식 번역이 바로 그 old인 다른 원문 용어들 (坍缩体 → '붕괴체' 같은 것)."""
    olds = {old for _, old, _ in rules}
    out = {}
    for zh, ko in official:
        if ko.strip() in olds:
            out.setdefault(ko.strip(), []).append(zh)
    return out


def shadowed(zh, term, old, shadows):
    """이 줄의 old가 다른 용어의 공식 번역일 수 있으면 True (그 줄에서는 이 규칙을 쓰지 않음).
    규칙 용어 안에 든 짧은 용어는 따로 나온 것만 센다 (杜林人 줄의 '杜林'(공식 '두린')은 다른 용어가 아님)."""
    return shadow_count(zh, term, old, shadows) > 0


def shadow_count(zh, term, old, shadows):
    """원문에 그런 다른 용어가 몇 번 나오는지."""
    rest = zh.replace(term, "\0")
    return sum(rest.count(t) for t in set(shadows.get(old, ())) if t != term)


def count_forms(ko, old, fixed):
    """번역에서 old와 fixed가 나온 수. 한쪽이 다른 쪽 안에 든 경우(자모레스/자모레스크)는 겹친 것을 빼고 센다."""
    n_old = ko.replace(fixed, "\0").count(old) if old in fixed else ko.count(old)
    n_fixed = ko.replace(old, "\0").count(fixed) if fixed in old else ko.count(fixed)
    return n_old, n_fixed


UNSEEN_MIN = 5  # 원문이 공식 문장에 이만큼 넘게 나오는데 정한 표기가 한 번도 없으면 '확인 필요'로 알림


def validate(official, rules, shadows):
    """규칙마다 공식 문장에서 (old 수, fixed 수)를 세어, 공식이 old를 더 쓰는 규칙을 골라낸다.
    돌려주는 값: (받아들인 규칙, [(규칙, old 수, fixed 수)] 거부한 것, [(규칙, 공식 문장 수)] 확인 필요).
    확인 필요: 공식이 old도 fixed도 아닌 제3의 표기를 쓰는 경우 (예전 泡影国 '포영국' 규칙, 공식은 '호우에이국').
    문맥 규칙(累计获得 → 도면)도 걸리므로 거부하지 않고 알리기만 한다."""
    terms = sorted({t for t, _, _ in rules})
    rows_by_term = {t: [] for t in terms}
    for zh, ko in official:
        for t in terms:
            if t in zh:
                rows_by_term[t].append((zh, ko))
    ok, rejected, unseen = [], [], []
    counts = {}
    for rule in rules:
        term, old, fixed = rule
        n_old = n_fixed = 0
        for zh, ko in rows_by_term[term]:
            if shadowed(zh, term, old, shadows) or excepted(zh, term, old):
                continue
            a, b = count_forms(ko, old, fixed)
            n_old += a
            n_fixed += b
        counts[rule] = (n_old, n_fixed, len(rows_by_term[term]))
        (rejected.append((rule, n_old, n_fixed)) if n_old > n_fixed else ok.append(rule))
        if n_fixed == 0 and len(rows_by_term[term]) >= UNSEEN_MIN:
            unseen.append((rule, len(rows_by_term[term])))
    validate.counts = counts
    return ok, rejected, unseen


# ---------------------------------------------------------------- 줄표 '——'
# 공식 한국어판은 중국어 '——'를 거의 옮기지 않는다. out/dict_zh_ko.tsv 공식 문장에서 잰 값(2026-12-12, '——'가 한 번 든 줄 기준):
#   줄 끝(끊긴 말)    스토리 10,513줄: '……' 84%, 줄표 없앰 16%, 줄표 유지 0.1%   (뒤의 !?는 그대로: '——！' → '……!')
#   줄 처음           스토리  2,037줄: '……' 87%, 없앰 12%, 유지 1%
#   문장 가운데        스토리  5,134줄: '……' 66%, 쉼표·띄어쓰기 등으로 고쳐 씀 34%, 유지 0.2%
#                     데이터  2,358줄: '……' 31%, 고쳐 씀 68%, 유지 1%   (기계적으로 고를 수 있는 것은 '……'뿐)
#   출처·서명 표기     데이터    625줄: 유지 99%  ('——켈시', '…했다.——스파노스케', '…”——의무부 비망록 발췌', '——《책》')
# 그래서: 출처·서명은 그대로 두고, 나머지는 '……'로 바꾼다. 문장 가운데는 '…… '(뒤에 띄어쓰기, 공식 3,857 대 1,714),
# 문장부호 바로 뒤('정말?——잘됐다')는 '? ……잘됐다'(새 말의 시작). 셋 이상 이어진 줄표(구분선 '————')는 건드리지 않는다.
DASH = re.compile(r"(?<!—)——(?!—)")
DASH_OPEN = "'\"‘“「『([《<"
DASH_CLOSE = "'\"’”」』)]》>!?.,~～！？。，"
DASH_NOSPACE = ".,!?…)]}>’”」』~～:;"
DASH_SENT = re.compile(r"[.!?。！？…♪~～]")
DASH_END = ".!?。！？"
DASH_QUOTE = "'\"’”」』)》"
DASH_SOURCE = re.compile(r"발췌|《|摘自|节选|选自")
DASH_TAG = re.compile(r"<[@$][^<>]{0,40}>|</>|</?color[^<>]{0,20}>|</?[ib]>")
DASH_SHORT_WORD = re.compile(r"(?:^|[\s.,!?…'\"(\[<>~])[가-힣]$")
LINE_BREAK = re.compile(r"(\r?\n|\\n)")


def dash_action(before, after):
    """한 줄 안에서 before——after의 '——'를 어떻게 할지: keep / end / start / after_punct / mid.
    before/after는 같은 줄(줄바꿈 사이)의 앞뒤 글. 원문(중국어)에도 똑같이 쓸 수 있다 (공식 문장으로 잰 방법)."""
    b = DASH_TAG.sub("", before).strip()
    a = DASH_TAG.sub("", after).strip()
    start = not b.strip(DASH_OPEN + " ")
    if not a.strip(DASH_CLOSE + " "):
        return "end"
    tail = a.rstrip(DASH_CLOSE)
    # 출처·서명: 뒤에 문장부호 없는 짧은 이름이 오고, 줄 처음이거나 앞 문장이 끝난 뒤 ('——켈시', '…했다.——스파노스케')
    attrib = not DASH_SENT.search(a) and len(tail) <= 40 and "——" not in a
    if (attrib or (start and DASH_SOURCE.search(a))) and (start or b[-1] in DASH_END + DASH_QUOTE):
        return "keep"
    if start:
        return "start"
    if b[-1] in DASH_END:
        return "after_punct"
    return "mid"


def _fix_dash_line(line):
    out, i = [], 0
    for m in DASH.finditer(line):
        act = dash_action(line[:m.start()], line[m.end():])
        seg, j = line[i:m.start()], m.end()
        if act == "keep":
            out.append(seg + "——")
            i = j
            continue
        if act != "start" or line[j:].lstrip(" ").startswith("…"):
            seg = seg.rstrip(" ") if act != "start" else seg
            while j < len(line) and line[j] == " ":
                j += 1
        nxt = line[j:j + 1]
        if act == "start":
            out.append(seg + ("" if nxt == "…" else "……"))
        elif act == "end":
            out.append(seg + ("" if seg.endswith("…") else "……"))
        elif act == "after_punct":
            out.append(seg + " " + ("" if nxt == "…" else "……"))
        elif nxt == "…":  # A——……B → A……B
            out.append(seg)
        elif seg.endswith("…"):  # A……——B → A…… B (줄 처음의 '……——B'는 '……B')
            out.append(seg + (" " if seg.rstrip("…").strip(DASH_OPEN + " ") else ""))
        else:
            # 짧은 말을 끊어 늘이는 것('캐——터——')은 띄우지 않는다 (공식 '말……안……해')
            space = nxt and nxt not in DASH_NOSPACE and not DASH_SHORT_WORD.search(seg)
            out.append(seg + "……" + (" " if space else ""))
        i = j
    out.append(line[i:])
    return "".join(out)


def fix_dashes(ko):
    """번역문의 '——'를 공식 한국어판 관례대로 바꾼다 (위 설명). 태그·변수·구분선은 그대로. 여러 번 돌려도 같다."""
    if "——" not in ko:
        return ko
    parts = LINE_BREAK.split(ko)
    parts[::2] = [_fix_dash_line(p) for p in parts[::2]]
    return "".join(parts)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry", action="store_true", help="파일을 고치지 않고 바뀔 줄만 보임")
    ap.add_argument("--files", default="claude_*.tsv", help="extra/ 안에서 고칠 파일 (glob)")
    ap.add_argument("--report", action="store_true", help="규칙마다 공식 문장 속 old/fixed 수를 보임")
    a = ap.parse_args()
    dry = a.dry
    if not DICT_TSV.exists():
        sys.exit(f"{DICT_TSV}가 없어 규칙을 공식 문장과 대조할 수 없습니다 (build_dict.py를 먼저 실행)")
    official = load_official()
    shadows = shadow_terms(official, RULES)
    rules, rejected, unseen = validate(official, RULES, shadows)
    print(f"자체 검증: 규칙 {len(RULES)}개를 공식 문장 {len(official):,}개와 대조, 거부 {len(rejected)}개")
    for (term, old, fixed), n_old, n_fixed in rejected:
        print(f"  거부: {term} '{old}'→'{fixed}' (공식 문장에서 '{old}' {n_old}번, '{fixed}' {n_fixed}번)")
    for (term, old, fixed), n in unseen:
        print(f"  확인 필요(적용은 함): {term} '{old}'→'{fixed}' — 원문이 든 공식 문장 {n}개에 '{fixed}'가 한 번도 없음")
    if a.report:
        for (term, old, fixed), (n_old, n_fixed, n_rows) in validate.counts.items():
            print(f"  {term} '{old}' {n_old} / '{fixed}' {n_fixed} (공식 문장 {n_rows}개)")
    total = dash_total = 0
    per_rule = {}
    skipped = []
    for tsv in sorted((ROOT / "extra").glob(a.files)):
        raw = tsv.read_bytes().decode("utf-8")
        nl = "\r\n" if "\r\n" in raw else "\n"  # 파일의 줄바꿈 방식을 그대로 둔다
        lines = raw.split(nl)
        changed = dashed = 0
        for n, line in enumerate(lines[1:], 1):
            cols = line.split("\t")
            if len(cols) < 2:
                continue
            zh, ko = unesc(cols[0]), unesc(cols[1])
            new = ko
            for term, old, fixed in rules:
                if term in zh and old in new:
                    n_shadow = shadow_count(zh, term, old, shadows)
                    if n_shadow:
                        # old가 그 용어 수보다 많으면 이 규칙이 고칠 곳도 섞여 있을 수 있어 알린다
                        if new.count(old) > n_shadow:
                            skipped.append(f"{tsv.name}:{n + 1} {term} '{old}'→'{fixed}'")
                        continue
                    if excepted(zh, term, old):
                        continue
                    newer = replace_name(new, old, fixed)
                    if newer != new:
                        per_rule[(term, old, fixed)] = per_rule.get((term, old, fixed), 0) + 1
                    new = newer
            dashes = fix_dashes(new)
            dashed += dashes != new
            new = dashes
            if new != ko:
                if dry and changed < 3:
                    print(f"  {ko[:60]!r}\n→ {new[:60]!r}")
                cols[1] = esc(new)
                lines[n] = "\t".join(cols)
                changed += 1
        if changed:
            print(f"{tsv.name}: {changed}줄 (줄표 {dashed}줄)")
            total += changed
            dash_total += dashed
            if not dry:
                tsv.write_bytes(nl.join(lines).encode("utf-8"))
    for (term, old, fixed), n in sorted(per_rule.items(), key=lambda x: -x[1]):
        print(f"  규칙 {term} '{old}'→'{fixed}': {n}줄")
    if dash_total:
        print(f"  줄표 '——' → 공식 관례: {dash_total}줄")
    if skipped:
        print(f"  다른 용어의 공식 번역이라 건너뜀 {len(skipped)}곳 (필요하면 직접 고칠 것):")
        for s in skipped:
            print(f"    {s}")
    print(f"합계 {total}줄" + (" (미리보기)" if dry else ""))


if __name__ == "__main__":
    main()
