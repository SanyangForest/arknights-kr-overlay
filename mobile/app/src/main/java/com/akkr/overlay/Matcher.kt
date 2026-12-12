package com.akkr.overlay

/**
 * OCR로 읽은 중국어를 사전에서 찾는다. PC판 overlay/matcher.py의 순서와 규칙을 옮긴 것:
 *   별칭 → 규칙(요일·기록·구매·진행도) → 완전 일치 → (숫자 틀이 통째로 맞으면 그쪽) 앞부분 일치 → 숫자 틀
 *   → 헷갈리는 글자 → 두 문구 → 비슷한 문장 → 비슷한 숫자 틀 → 비슷한 앞부분
 *   → 이름+숫자(스탯) → 직군+이름 → 한 글자 틀린 이름 → 앞·뒤 아이콘 글자 떼기 → 잘린 문장 → 이름 틀 → 괄호 틀 → 라벨
 *   → 로고 → 흘러가는 문구 → 덩어리 번역
 * 원칙도 PC판과 같다: 확실하지 않으면 추측해 채우지 않는다 (번역 안 함 또는 '?').
 * PC판과 다른 것: 폰은 지금 화면을 모르므로 화면별 별칭을 모두 쓴다. 화면 가장자리에서 잘린 글(PC판 edge)은 없다.
 * 폰에만 있는 것: ML Kit 오독 고치기(PHONE_FIX·번체자, 메뉴 낱말의 한 글자 오독, 겹쳐 읽은 글자), 가격표·스토리 제목·
 * '이름/숫자'·쉼표로 붙은 두 문구, 큰 날수 거르기. 일부러 다른 결과는 시험 자료 parity_known.tsv에 까닭과 함께 적어 둔다.
 * 메모리 때문에 비슷한 문장은 PC판처럼 길이가 비슷한 모든 문장이 아니라 앞·뒤 글자가 같은 문장들 중에서 찾는다
 * (비슷한 숫자 틀은 PC판처럼 길이가 비슷한 틀 모두).
 */
class Matcher(private val dict: Dict, nickname: String = "") {

    data class Hit(val how: String, val zh: String, val ko: String)

    private val cache = object : LinkedHashMap<String, Hit?>(512, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, Hit?>?) = size > 2000
    }

    // 대사에 박사 이름이 들어가면 사전의 '{@nickname}' 자리로 바꿔 찾고 번역에 다시 넣는다 (PC판 settings.json).
    // 이름은 앱 화면의 선택 입력칸에서 받는다. 사전 meta의 nickname은 쓰지 않는다: 공개 사전에 든 만든 사람의 이름이
    // 다른 사람 폰의 번역에 그대로 찍혔음 (옛 사전이 남아 있어도 앱만 새로 깔면 바로 '박사'로)
    private val nickname = nickname.trim()
    private val nickNorm = PHONE_FIX.fold(Text.simplify(this.nickname)) { acc, (a, b) -> acc.replace(a, b) }

    // 흘러가는 안내 문구 (대리 지휘 전투 하단 등). 화면 끝에서 잘린 조각도 전체 문장으로 번역 (PC판 marquee)
    private val marquee = dict.meta("marquee").orEmpty().split('\n').filter { it.isNotEmpty() }

    // 오퍼레이터 이름 (채용 결과 '직군 + 이름' 규칙: 이름 쪽이 오퍼레이터일 때만)
    private val opNames = dict.meta("op_names").orEmpty().split('\n').filter { it.isNotEmpty() }.toSet()
    private val opSub: Map<String, List<String>> by lazy {
        val m = HashMap<String, MutableList<String>>()
        for (n in opNames) if (n.length >= 3) for (i in n.indices) m.getOrPut(n.substring(0, i) + "?" + n.substring(i + 1)) { mutableListOf() } += n
        m
    }

    // 숫자 틀 키를 길이별로 (비슷한 숫자 틀은 길이가 비슷한 틀을 모두 본다, PC판 skel_by_len). 사전이 바뀌면 다시 묶는다
    private var skelKeysSeen: List<String>? = null
    private var skelByLen: Map<Int, List<String>> = emptyMap()

    private fun skelOfLen(lo: Int, hi: Int): List<String> {
        val keys = dict.skelKeys()
        if (keys !== skelKeysSeen) {
            skelByLen = keys.groupBy { it.length }
            skelKeysSeen = keys
        }
        return (lo..hi).flatMap { skelByLen[it].orEmpty() }
    }

    // 덩어리 번역의 괄호 이름을 찾는 동안 다시 괄호 이름을 찾지 않게 (PC판 _in_span)
    private var inSpan = false

    /**
     * 채용 결과의 '직군 + 이름' ('先锋芬', 직군 아이콘이 끼어 '先锋之芬'·'术师A杜林') → '뱅가드 팽' (PC판 _class_name).
     * 연출 중이라 직군 한 글자가 틀리기도 함 ('洗锋芬', '木师杜林'): 남은 글자로 직군이 하나로 정해질 때만.
     * 이름은 오퍼레이터여야 하고, 세 글자 이상이면 한 글자 오독까지 ('泡普泉' = 泡普卡).
     */
    private fun className(q: String): Hit? {
        if (opNames.isEmpty()) return null
        val m = CLASS_NAME.matchEntire(q) ?: return null
        val head = m.groupValues[1]
        val cls = CLASS_KO[head] ?: run {
            if (dict.exact(head) != null) return null  // 앞 두 글자가 낱말이면 직군 오독이 아님 ('医生凯尔希')
            val cands = CLASS_KO.keys.filter { (it[0] == head[0]) != (it[1] == head[1]) }
            if (cands.size != 1) return null
            CLASS_KO[cands[0]]
        }
        val name = m.groupValues[3]
        val found = if (name in opNames) name else if (name.length >= 3) {
            name.indices.flatMap { i -> opSub[name.substring(0, i) + "?" + name.substring(i + 1)].orEmpty() }.distinct().singleOrNull()
        } else null
        val ko = found?.let { dict.exact(it) } ?: return null
        return Hit("rule", q, "$cls $ko")
    }

    fun lookup(text: String): Hit? = synchronized(cache) {
        if (cache.containsKey(text)) return cache[text]
        val t = PHONE_FIX.fold(Text.simplify(text)) { acc, (a, b) -> acc.replace(a, b) }
        // 이름도 원문과 같은 변환을 거친 값으로 견준다 (번체자가 섞인 이름이 바뀌지 않았음)
        val named = nickNorm.isNotEmpty() && nickNorm in t
        var hit = lookupFixed(if (named) t.replace(nickNorm, "{@nickname}") else t)
        // 이름이 흔한 말·오퍼레이터 이름(阿米娅, 博士 등)이면 그 글자가 든 모든 글이 '{@nickname}' 틀에 맞지 않아
        // 번역이 조용히 사라진다: 이름 자리로 바꿔 못 찾았으면 바꾸지 않고 다시 찾는다 (검토에서 찾음)
        if (hit == null && named) hit = lookupFixed(t)
        // 날짜와 시각이 붙은 것 ('만료 시간 2026/11/2303:59'): OCR이 사이 공백을 빼먹음 (PC판 DATETIME_GLUED)
        if (hit != null && DATETIME_GLUED.containsMatchIn(hit.ko)) hit = hit.copy(ko = DATETIME_GLUED.replace(hit.ko, "$1 $2"))
        if (hit != null && "{@nickname}" in hit.ko) hit = hit.copy(ko = withNickname(hit.ko))
        // OCR이 날짜와 시각 사이 공백을 빼먹어 번역에 '2026/11/2303:59'처럼 붙어 나온 것을 띄운다 (PC판과 같음)
        if (hit != null && DATE_TIME.containsMatchIn(hit.ko)) hit = hit.copy(ko = DATE_TIME.replace(hit.ko, "$1 $2"))
        cache[text] = hit
        hit
    }

    /** PC판 lookup()에서 이름 바꾸기 다음 부분: 경고 아이콘 '八' 떼기, 卫成 → 卫戍, '%'를 '9'로 읽은 숫자 고치기. */
    private fun lookupFixed(text: String): Hit? {
        var hit = find(text)
        // 경고 삼각형 아이콘이 '八'로 읽혀 앞에 붙은 문장 ('八检测到当前代理指挥作战…'): 못 찾았으면 떼고 다시
        val lead = text.trimStart()
        if (hit == null && lead.startsWith("八") && Text.hanCount(text) >= 6) hit = find(lead.substring(1))
        // 위수 협의의 '卫戍'를 OCR이 '卫成'으로 읽음 ('成功卫成', '最佳卫成奖杯')
        if (hit == null && "卫成" in text) hit = find(text.replace("卫成", "卫戍"))
        if ((hit == null || hit.how in PERCENT_RETRY) && PERCENT_AS_9.containsMatchIn(text)) {
            // OCR이 '+' 뒤 숫자의 '%'를 '9'로 읽은 경우 ('攻击力+259' = '攻击力+25%'). '%'로 바꿔 찾은 사전 문장에서
            // 같은 순번의 숫자 자리가 '%'로 끝날 때만 그쪽을 쓴다 ('攻击速度+59，持续49秒…'의 자리는 %가 아님: '+5%'가 됐었음)
            val at = percentAs9At(text)
            val fixed = find(PERCENT_AS_9.replace(text, "$1%"))
            if (fixed != null && slotsArePercent(fixed.zh, at)) {
                if (fixed.how == "exact" || fixed.how == "alias") hit = fixed
                // 숫자 틀에 통째로 맞은 원래 결과는 그 틀의 같은 자리도 '%'일 때만 바꾼다 ('攻击力+399' ↔ 틀 '攻击力+4%…')
                else if (fixed.how in PERCENT_TAKE && !(hit != null && hit.how == "number" && !slotsArePercent(hit.zh, at))) hit = fixed
            }
        }
        return hit
    }

    /**
     * 번역의 박사 이름 자리. 이름을 모르면 '박사'로: 예전에는 빈 이름을 그대로 넣어 'Dr., 나는 여기 있어.'처럼 나왔다.
     * 한섭 대사는 대개 '{@nickname} 박사'라 이름만 빼고('박사 박사'가 되지 않게), 'Dr.{@nickname}'은 통째로 '박사'.
     */
    private fun withNickname(ko: String): String {
        if (nickname.isNotEmpty()) return ko.replace("{@nickname}", nickname)
        return ko.replace(NICK_BEFORE_TITLE, "").replace(NICK_DR, "박사").replace("{@nickname}", "박사")
    }

    /** PC판 _lookup: 한 줄을 사전에서 찾는다. text는 번체자·폰 오독을 고친 원문. */
    private fun find(text0: String): Hit? {
        var text = text0
        var q = Text.normalize(text)
        if (!Text.hasHan(q) || isNoise(q)) return null
        // 시계 아이콘이 '?', 'Q', '0.' 등으로 읽혀 남은 날짜·시간 앞에 붙은 것 (Q5天, 0.4天 → 4天)
        ICON_NUM.matchEntire(q)?.let { m -> q = m.groupValues[1].ifEmpty { m.groupValues[2] }; text = q }
        // 아이콘·체크칸이 한자 한 글자로 읽힌 것 ('日', '口', '回'): 홀로 있으면 번역하지 않음
        Text.LEADING_JUNK.replace(q, "").let { if (it.length == 1 && it[0] in Text.LONE_ICON) return null }
        // 공지 날짜 칸 '12 / 11月'이 '121月'로 붙어 읽힘: 1~12월이 아니면 번역하지 않는다 ('121월'이 떴음, PC판과 같음)
        MONTH_ONLY.matchEntire(q)?.let { m -> if ((m.groupValues[1].toIntOrNull() ?: 99) !in 1..12) return null }
        // 괄호로 감싼 제목 '【中坚甄选】': 안의 낱말을 찾아 괄호째 (앞부분 맞추기로 그 낱말이 든 긴 문장이 잡혔음)
        BRACKETED.matchEntire(q)?.let { m ->
            if (dict.exact(q) == null) {
                find(m.groupValues[2])?.let { h ->
                    if (h.how in BRACKET_OK) return Hit(h.how, text, m.groupValues[1] + h.ko + m.groupValues[3])
                }
                return null  // 괄호 제목만 있는 줄: 그 낱말로 시작하는 긴 문장(앞부분 맞추기)으로 옮기지 않는다
            }
        }
        // 앞에 붙은 영문 장식 낱말 ('requirement从信用商店收取1次信用' = 임무 칸의 'requirement' 꼬리표 + 임무)
        LATIN_WORD_HEAD.find(q)?.let { m ->
            val rest = q.substring(m.value.length)
            if (dict.exact(q) == null && Text.hanCount(rest) >= 2) find(rest)?.let { return it }
        }
        // 숫자 하나가 시계 아이콘 등으로 앞에 붙은 제목 ('0限时复刻'): 뒤가 사전에 그대로 있을 때만
        DIGIT_HEAD.matchEntire(q)?.let { m ->
            val rest = m.groupValues[1]
            if (dict.exact(q) == null && rest[0] !in Text.UNIT_CHARS) {
                // 뒤가 사전에 그대로 있거나, 한 글자 오독·헷갈리는 글자로 찾히면 ('1行动结東' → 行动结束)
                dict.exact(rest)?.let { return Hit("icon", rest, it) }
                find(rest)?.let { h -> if (h.how in BRACKET_OK) return h }
            }
        }
        // 앞 글자(干 등)가 영문 몇 자로 읽힌 것 ('CF员寻访' → '员寻访'): 남은 글이 별칭에 있으면 그것으로 (폰)
        LATIN_HEAD.find(q)?.let { m ->
            val rest = q.substring(m.value.length)
            if (dict.alias(q) == null && dict.alias(rest) != null) q = rest
        }
        dict.alias(q)?.let { zh ->
            // '='로 시작하면 그 뒤가 바로 번역 (PC판 ocr_aliases.tsv와 같음)
            return if (zh.startsWith("=")) Hit("alias", text, zh.substring(1)) else lookupFixed(zh)?.copy(how = "alias")
        }
        // 기반시설 방 이름 옆 레벨 막대를 OCR이 '000'·'!'·'…'로 읽은 것 ('制造站000' → 制造站)
        ROOM_BARS.matchEntire(q)?.let { m ->
            if (dict.exact(q) == null) dict.exact(m.groupValues[1])?.let { return Hit("icon", m.groupValues[1], it) }
        }
        WEEKDAY.matchEntire(q)?.let { m ->
            if (dict.exact(q) == null) return Hit("rule", text, m.groupValues[1].map { WEEKDAY_KO[it] }.joinToString("·") + " 개방")
        }
        // 세 자리 넘는 날수('207天', '2091天')는 아이콘·옆 숫자가 붙어 읽힌 것 (오리지늄 207+, 알림 20 + 창고 1天) (폰)
        if (BIG_DAYS.matches(q)) return null
        // 배너의 가격표가 붙은 상품 이름 ('新人同调组合包¥18'): 가격을 떼고 찾은 뒤 다시 붙임 (폰)
        PRICE.matchEntire(q)?.let { m ->
            if (dict.exact(q) == null && Text.hasHan(m.groupValues[1])) find(m.groupValues[1])?.let { return it.copy(ko = "${it.ko} ¥${m.groupValues[2]}") }
        }
        // 스토리 제목 줄 '《慈悲灯塔》14-23良夜将死幕间': 장 이름·작전 번호·이름·구분을 각각 (폰)
        STORY_TITLE.matchEntire(q)?.let { m ->
            val (chapter, code, name, part) = m.destructured
            val chKo = dict.exact(chapter) ?: whole(chapter)?.ko
            val nameKo = dict.exact(name) ?: whole(name)?.takeIf { it.how != "fuzzy_prefix" }?.ko
            if (chKo != null && nameKo != null) {
                val partKo = if (part.isEmpty()) "" else " " + (dict.exact(part) ?: part)
                return Hit("rule", q, "<$chKo> $code $nameKo$partKo")
            }
        }
        // 통합 전략 결과 화면의 기록 줄: 您 Dr.이름 使用 분대 历时 00时40分21秒 于 날짜 시각 驻足在 엔딩 노드
        IS_RECORD.matchEntire(q)?.let { m ->
            val (dr, squad, h, mi, s, date, clock, place) = m.destructured
            val squadKo = whole(squad)?.ko ?: squad
            val placeKo = (whole(place) ?: title(place))?.ko ?: place
            return Hit("rule", text, "$dr 님은 ${squadKo}로 ${h}시간 ${mi}분 ${s}초 동안 탐험하여 $date $clock, ${placeKo}에서 발걸음을 멈췄습니다")
        }
        // 앞의 잡음('|' 등)을 뗀 글로 본다
        val clean = Text.LEADING_JUNK.replace(q, "")
        // 이벤트 화면 '作战结束时间 2026/11/22 03:59': 정규화로 공백이 빠져 날짜와 시각이 붙음. 옆의 '剩余17天'까지 한 줄로 읽기도 함 (PC판 END_TIME)
        END_TIME.matchEntire(clean)?.let { m ->
            val (op, y, mo, d, hh, mm, left) = m.destructured
            return Hit("rule", text, "${if (op.isNotEmpty()) "작전 " else ""}종료 시간 $y/$mo/$d $hh:$mm" + (if (left.isNotEmpty()) "  ${left}일 남음" else ""))
        }
        // 우편 유효기간: 날짜와 남은 날수가 붙어 읽힘 ('2026-10-2626日后过期' = 2026-10-26 + 26日后过期)
        EXPIRE.matchEntire(clean)?.let { m ->
            splitExpire(m.groupValues[1], m.groupValues[2], m.groupValues[3])?.let { (date, left) ->
                // 옆의 보상 개수가 붙어 읽힌 것('…过期15000')은 그대로 뒤에 둔다 (폰)
                val extra = m.groupValues[4].let { if (it.isEmpty()) "" else " $it" }
                return Hit("rule", text, "$date ${left}일 후 유효기간 만료$extra")
            }
        }
        // 통합 전략 상점의 구매 확인 ('8购买钝爪-典训？': 앞 숫자는 가격, 뒤는 물건 이름)
        PURCHASE.matchEntire(q)?.let { m ->
            if (dict.exact(q) == null) whole(m.groupValues[1])?.let { item ->
                return Hit("rule", text, "${item.ko}${objectParticle(item.ko)} 구매하시겠습니까?")
            }
        }
        // 끝에 붙은 진행도 (훈장 획득 방법 '…获得主题场景演化（0/1）'): 떼고 찾은 뒤 다시 붙인다
        PROGRESS.find(q)?.let { m ->
            val head = q.substring(0, m.range.first)
            if (dict.exact(q) == null && Text.hasHan(head)) lookupFixed(head)?.let { return it.copy(ko = "${it.ko} (${m.groupValues[1]})") }
        }
        // '이름/숫자' (홈의 '理智/210') (폰)
        LABEL_FRACTION.matchEntire(q)?.let { m ->
            dict.exact(m.groupValues[1])?.let { return Hit("number", m.groupValues[1], "$it/${m.groupValues[2]}") }
        }
        // 글머리표·아이콘 잡음을 먼저 떼고 찾는다 (잡음이 붙은 채로 비슷한 문장을 찾으면 엉뚱한 게 걸림)
        val stripped = clean
        var hit = if (Text.hasHan(stripped)) whole(stripped) else null
        // 이름만 사전에 그대로 있으면 '이름 숫자' (비슷한 문장 '法术抗性+15'로 찾으면 부호가 붙어 버림)
        LABEL_NUM.matchEntire(stripped)?.let { m ->
            val ko = dict.exact(m.groupValues[1])
            if (ko != null && (hit == null || hit!!.how.startsWith("fuzzy"))) hit = Hit("number", m.groupValues[1], "$ko ${m.groupValues[2]}")
        }
        // 비슷한 문장으로 찾은 게 이름 자리({0})가 있는 틀이면, 괄호 안 이름을 채워 넣는 쪽으로 다시 찾는다
        hit?.let { h -> if (h.how.startsWith("fuzzy") && "{0}" in h.zh) hit = bracketTemplate(stripped) ?: h }
        if (hit == null && stripped != q) hit = whole(q)
        // 아이콘 규칙보다 먼저: '先锋芬'의 '芬'을 끝에 붙은 아이콘으로 떼어 버리지 않게
        if (hit == null) hit = className(stripped)
        val titled = if (hit == null) title(stripped) else null
        if (hit == null) {
            // 한 글자만 다른 고유명사가 하나뿐이면 글자를 떼는 규칙보다 먼저 ('纯烟艾雅法拉' = 纯烬艾雅法拉).
            // 단, 맨 앞·맨 끝 한 글자만 바뀐 이름이고 그 글자를 떼면 사전 말이면 아이콘 쪽 ('口阿米娅'는 아이콘 + 阿米娅)
            hit = titled
            if (titled != null && titled.zh.length == stripped.length && (
                    (titled.zh.substring(1) == stripped.substring(1) && dict.exact(stripped.substring(1)) != null) ||
                        (titled.zh.dropLast(1) == stripped.dropLast(1) && dict.exact(stripped.dropLast(1)) != null))
            ) hit = null
        }
        // 앞의 아이콘이 한자로 잘못 읽힌 경우 (三攻击速度, 图较慢): 첫 글자를 빼고 완전 일치만.
        // 세 글자인데 끝 글자를 떼도 낱말이면('专精金' = 专精 + 금 아이콘) 앞 글자 아이콘으로 단정하지 않음
        if (hit == null && stripped.length >= 3) {
            val rest = stripped.substring(1)
            dict.exact(rest)?.let { ko ->
                if (stripped.length >= 4 || stripped[0] in Text.ICON_CHARS ||
                    (dict.firstWithPrefix(stripped) == null && dict.exact(stripped.dropLast(1)) == null)
                ) hit = Hit("icon", rest, ko)
            }
        }
        // 뒤의 아이콘이 한자로 읽힌 경우 (专精金): 끝 글자를 빼고 완전 일치만
        if (hit == null && stripped.length >= 3 && stripped.last() !in PARTICLES) {
            val rest = stripped.dropLast(1).trimEnd()
            dict.exact(rest)?.let { hit = Hit("icon", rest, it) }
        }
        // 제목 양옆 장식선·아이콘이 글자로 읽힌 경우 (很一休息一下, 一休息一下十): 앞 두 글자·뒤 한 글자까지 떼어 봄.
        // 떼는 앞 두 글자가 낱말이면 장식이 아님 ('教官奥尔佳的信物'), 숫자(+단위)면 수량 ('等级16本局信息': 숫자가 사라졌음)
        if (hit == null && stripped.length >= 5) hit = stripDecoration(stripped)
        if (hit == null) hit = titled
        // 긴 문장의 앞 몇 글자가 아이콘·따옴표 쪽으로 떨어져 나간 것 ('“希望”' + '可用于招募和进阶干员')
        if (hit == null && stripped.length >= 8) hit = cutHead(stripped)
        if (hit == null) hit = nameTemplate(stripped)
        if (hit == null) hit = bracketTemplate(stripped)
        if (hit == null) hit = labelValue(stripped)
        if (hit == null) hit = labelThenText(stripped)
        // 테마 로고 (앞에 붙은 장식 '0.'·'O.'은 떼고, 폰)
        if (hit == null) hit = logo(LOGO_JUNK.replace(stripped, "").trimEnd('.', ',', ':', ';', '!', '?'))
        if (hit == null && stripped.length >= 3 && marquee.isNotEmpty()) {
            // 흘러가는 안내 문구의 조각 (헷갈리는 글자 하나는 바꿔 봄: 乍战 → 作战)
            val variants = setOf(stripped) + stripped.indices.flatMap { i ->
                Text.CONFUSE[stripped[i]].orEmpty().filter { it != stripped[i] }.map { c -> stripped.substring(0, i) + c + stripped.substring(i + 1) }
            }
            marquee.firstOrNull { full -> variants.any { it in full } }?.let { full -> dict.exact(full)?.let { hit = Hit("marquee", full, it) } }
        }
        // 두 문구가 '、'·','로 붙어 한 줄로 읽힌 것 ('寻访现已开放、特定干员出率上升'): 둘 다 사전에 있으면 각각 번역 (폰)
        if (hit == null && (',' in stripped || '、' in stripped)) hit = joined(stripped)
        if (hit == null) hit = oneChar(stripped)
        if (hit == null) hit = doubled(stripped)
        if (hit != null) return hit
        var raw = Text.stripTags(text).trim { it.isWhitespace() }
        if (BRACKET_SPAN.find(raw)?.range?.first != 0) raw = Text.LEADING_JUNK.replace(raw, "")  // 맨 앞 괄호 이름('《时间啊…》')은 떼지 않는다
        return segments(raw)
    }

    /** 제목 양옆 장식선·아이콘이 글자로 읽힌 것: 앞 1~2글자·뒤 0~1글자를 떼어 완전 일치 (PC판 _lookup의 장식 떼기). */
    private fun stripDecoration(s: String): Hit? {
        for (a in 1..2) for (b in 0..1) {
            val rest = s.substring(a, s.length - b)
            if (a == 2 && dict.exact(s.substring(0, 2)) != null) continue
            val head = s.substring(0, a)
            if (head.any { it.isDigit() } && head.all { it.isDigit() || it in Text.UNIT_CHARS }) continue
            if (a + b >= 2 && rest.length >= 3) dict.exact(rest)?.let { return Hit("icon", rest, it) }
        }
        return null
    }

    /**
     * 한 글자만 다른(바뀜) 또는 한 글자가 빠진 고유명사가 하나뿐이면 그것 (PC판 _title: 从林症结 → 丛林症结).
     * 이름 목록은 사전의 titles 표 (PC판과 같은 목록). 후보는 앞 두 글자나 끝 두 글자가 같은 사전 문장에서 찾는다
     * (한 글자만 다르면 둘 중 하나는 반드시 같음).
     *
     * q가 실제로 쓰이는 다른 낱말이면 오독으로 보지 않는다: 사전에서 q가 든 문장들의 번역에 고칠 이름의 번역이
     * 대부분 없으면 q는 그 이름이 아니다 ('特定干员'은 '特定干员出率上升'에 있음 → 特种干员 아님).
     *   바뀜: q가 들어 있는 문장.  빠짐(세 글자): q로 시작하는 문장 ('获得时'는 '获得时…'(획득 시 …)도 있음).
     */
    private fun title(q: String): Hit? {
        if (q.length !in TITLE_MIN_LEN..TITLE_MAX_LEN || Text.hanCount(q) < q.length - 1) return null
        val n = q.length
        val sub = HashSet<String>()
        if (n >= 4) {  // 3글자 이름은 한 글자 바뀜까지 허용하면 엉뚱한 이름이 너무 많이 걸림
            for ((k, _) in dict.bucket(q.take(2), n, n) + dict.suffixBucket(q.takeLast(2), n, n)) {
                if (k != q && k.indices.count { k[it] != q[it] } == 1) sub += k
            }
        }
        val dele = HashSet<String>()
        for ((k, _) in dict.bucket(q.take(2), n + 1, n + 1) + dict.suffixBucket(q.takeLast(2), n + 1, n + 1)) {
            if (k.indices.any { i -> k.removeRange(i, i + 1) == q }) dele += k
        }
        sub.retainAll { dict.isTitle(it) }
        dele.retainAll { dict.isTitle(it) }
        val found = sub + dele
        if (found.size != 1) return null
        val key = found.first()
        val name = dict.exact(key) ?: return null
        val others = when {
            key !in dele -> dict.containing(q, 50).map { it.second }
            key !in sub && n == 3 -> dict.bucket(q, n, 100_000, 50).map { it.second }
            else -> emptyList()
        }
        // 절반 넘게 어긋나야 다른 낱말로 본다 (대사 번역이 이름을 빼고 옮긴 문장이 한둘 섞여 있음)
        if (others.count { name !in it } * 2 > others.size) return null
        return Hit("title", key, name)
    }

    /**
     * 짧은 메뉴 문구의 한 글자 오독 ('快婕编队' = 快捷编队, '第一蝙队' = 第一编队) (폰).
     * PC판은 이름 목록(title)에서만 고치지만 ML Kit은 메뉴 낱말도 한 글자씩 자주 틀린다. 다른 규칙이 모두 못 찾았을 때,
     * 길이가 같고 한자 한 글자만 다른 사전 문구가 하나뿐이면 그것. q가 실제로 쓰이는 다른 낱말이면 안 고친다 (title과 같은 검사).
     */
    private fun oneChar(q: String): Hit? {
        if (q.length !in 4..8 || Text.hanCount(q) < q.length - 1) return null
        // 앞뒤의 아이콘이 한자로 읽힌 것('十生命值', '狼诗怀雅')은 떼고 찾는 쪽(icon)이 맞다
        if (dict.exact(q.substring(1)) != null || dict.exact(q.dropLast(1)) != null) return null
        val cands = (dict.bucket(q.take(2), q.length, q.length, 500) + dict.suffixBucket(q.takeLast(2), q.length, q.length, 500))
            .distinctBy { it.first }
            .filter { (k, _) ->
                val diff = k.indices.filter { k[it] != q[it] }
                // 다른 글자는 한자끼리 (문장부호·숫자가 다르면 다른 문구)
                diff.size == 1 && k[diff[0]] in '一'..'鿿' && q[diff[0]] in '一'..'鿿'
            }
        val (key, ko) = cands.singleOrNull() ?: return null
        val others = dict.containing(q, 50).map { it.second }
        if (others.count { ko !in it } * 2 > others.size) return null
        return Hit("one_char", key, ko)
    }

    /** ML Kit이 같은 글자를 두 번 읽은 것 ('深蓝记录录仪' = 深蓝记录仪): 하나를 빼면 사전에 그대로 있을 때만 (폰). */
    private fun doubled(q: String): Hit? {
        if (q.length < 4) return null
        val found = (1 until q.length).filter { q[it] == q[it - 1] && q[it] in '一'..'鿿' }
            .mapNotNull { i -> q.removeRange(i, i + 1).let { k -> dict.exact(k)?.let { k to it } } }.distinct()
        val (key, ko) = found.singleOrNull() ?: return null
        return Hit("one_char", key, ko)
    }

    /**
     * 긴 문장의 앞 몇 글자가 떨어져 나가 끝부분만 읽힌 것 (PC판 _edge(q, 'left')): q로 끝나는 사전 문구 중
     * 가장 짧은 것이 하나뿐일 때만. 못 찾으면 헷갈리는 글자를 하나씩 바꿔 본다. 거꾸로 쓴 키 표가 24자 이하라 그 길이까지만.
     */
    private fun cutHead(q: String, confusable: Boolean = true): Hit? {
        if (q.length < 3 || !Text.hasHan(q) || q.startsWith("周") || q.endsWith("开放")) return null
        val cands = dict.suffixBucket(q, q.length, q.length + 4).map { it.first }
            .filter { it != q && it.endsWith(q) && Text.cnNums(it) == Text.cnNums(q) }
        if (cands.isEmpty()) {
            if (confusable) for (i in q.indices) for (c in Text.CONFUSE[q[i]].orEmpty()) {
                if (c != q[i]) cutHead(q.substring(0, i) + c + q.substring(i + 1), false)?.let { return it }
            }
            return null
        }
        val shortest = cands.minOf { it.length }
        val best = cands.filter { it.length == shortest }
        if (best.size != 1) return null
        return dict.exact(best[0])?.let { Hit("edge", best[0], it) }
    }

    /**
     * 띄어쓰기 없이 붙어 읽힌 메뉴 ('公开招募干员寻访采购中心'): 사전에 있는 2~6글자 단어로 빈틈없이 나눈다 (가장 적은 조각, 4조각까지).
     * PC판 _split_words와 같음. 번역 목록 또는 null.
     */
    private fun splitWords(run: String, maxWord: Int = 6, maxParts: Int = 4): List<String>? {
        val n = run.length
        if (n < 4) return null
        val best = arrayOfNulls<List<String>>(n + 1)
        best[0] = emptyList()
        for (i in 0 until n) {
            val cur = best[i] ?: continue
            if (cur.size >= maxParts) continue
            for (j in i + 2..minOf(n, i + maxWord)) {
                val ko = dict.exact(run.substring(i, j)) ?: continue
                val prev = best[j]
                if (prev == null || prev.size > cur.size + 1) best[j] = cur + ko
            }
        }
        return best[n]?.takeIf { it.size >= 2 }
    }

    /** 한자 덩어리 하나의 번역 (사전 그대로·숫자 틀 등, 앞부분 일치는 안 함. 안 되면 사전 낱말들로 빈틈없이 나눔). PC판 _run_ko. */
    private fun runKo(run: String, short: Boolean): String? {
        if (run.length >= 2 || short) whole(Text.normalize(run), minPrefix = 99)?.let { return it.ko }
        return splitWords(Text.normalize(run))?.joinToString(" ")
    }

    /**
     * 한자 덩어리마다 번역하고 숫자·영문·기호는 그대로 둔다 ('155古堡笔记MAX' → '155 고성의 노트 MAX', PC판 _segments).
     * 모든 한자 덩어리가 번역될 때만. 숫자 바로 뒤 한 글자 단위(天·次…)는 한국어 단위로.
     * 괄호로 묶인 이름('《时间啊,向前!》TL-5轰鸣的沉默')은 통째로 먼저: 안의 쉼표·느낌표에서 한자 덩어리가 끊겨 못 찾았음.
     */
    private fun segments(orig: String): Hit? {
        var text = orig
        val spans = ArrayList<String>()
        if (!inSpan) {
            inSpan = true
            try {
                text = BRACKET_SPAN.replace(text) { m ->
                    val h = find(m.value)
                    if (h != null && h.how in BRACKET_OK) { spans += h.ko; "\u0001${spans.size - 1}\u0002" } else m.value
                }
            } finally {
                inSpan = false
            }
        }
        val parts = ArrayList<Pair<Char, String>>()  // 'r' 원문 그대로, 'u' 단위, 'k' 번역
        var pos = 0
        // 아주 짧은 문구(예: 아이콘+'慢')는 한 글자 단어도 사전에서 찾음. 긴 문구에서는 오인식 위험이 커서 안 함
        val short = text.count { !it.isWhitespace() } <= 3
        for (m in SEG_RUN.findAll(text)) {
            parts += 'r' to text.substring(pos, m.range.first)
            val run = m.value
            val unit = SEG_UNITS[run]
            if (unit != null && !short) {
                parts += 'u' to unit
            } else {
                var ko = runKo(run, short)
                // 숫자 바로 뒤의 단위가 낱말 앞에 붙은 덩어리 ('招募6个重装干员'의 '个重装干员'): 통째로 못 찾으면
                // 단위는 숫자에 붙이고 나머지를 찾는다. '点'처럼 옮기지 않는 단위는 떼기만 ('额外获得3点技力' → 3 + 技力)
                if (ko == null && !short && text.getOrNull(m.range.first - 1)?.isDigit() == true) {
                    val u = SEG_UNIT_ORDER.firstOrNull { run.startsWith(it) && run.length > it.length }
                    ko = u?.let { runKo(run.substring(it.length), short) }
                    if (!ko.isNullOrEmpty()) parts += 'u' to SEG_UNITS.getValue(u!!)
                }
                if (ko.isNullOrEmpty()) return null
                parts += 'k' to ko
            }
            pos = m.range.last + 1
        }
        parts += 'r' to text.substring(pos)
        if (parts.all { it.first == 'r' } && spans.isEmpty()) return null
        // 번역문 앞뒤로만 띄어쓰기. 단위는 숫자에 붙임 (22秒 → 22초)
        val sb = StringBuilder()
        for ((kind, part0) in parts) {
            var part = part0
            if (part.isEmpty()) continue
            if (kind == 'r') {
                part = Text.punct(part)
                if (sb.isNotEmpty() && part[0] == sb.last() && !part[0].isLetterOrDigit()) part = part.substring(1)  // 번역문 끝의 ':'와 원문의 '：'가 겹침
                if (part.isEmpty()) continue
                if (sb.isNotEmpty() && part[0].isLetterOrDigit() && !sb.last().isWhitespace()) sb.append(' ')
            } else if (kind == 'k' && sb.isNotEmpty() && !sb.last().isWhitespace() && sb.last() !in "([<") {
                sb.append(' ')
            }
            sb.append(part)
        }
        var ko = sb.toString()
        spans.forEachIndexed { i, v -> ko = ko.replace("\u0001$i\u0002", " $v ") }
        return Hit("segment", orig, ko.replace(SPACES, " ").trim())
    }

    /**
     * 이름이 들어가는 틀 ('维什戴尔的基础证章' → 틀 '{0}的基础证章' + 이름 '维什戴尔', PC판 _name_template).
     * 틀은 '{0}' 하나가 맨 앞이나 맨 끝에 있고 나머지 고정 글자에 한자가 두 자 이상인 사전 문장.
     * 이름은 사전에 그대로(또는 한 글자 오독·헷갈리는 글자) 있어야 함.
     */
    private fun nameTemplate(q: String): Hit? {
        for (n in 2 until minOf(q.length - 1, 16)) {
            val pairs = listOf(Triple(q.takeLast(n), q.dropLast(n), "{0}" + q.takeLast(n)), Triple(q.take(n), q.drop(n), q.take(n) + "{0}"))
            for ((lit, name, key) in pairs) {
                if (Text.hanCount(lit) < 2 || '{' in lit || !Text.hasHan(name)) continue
                val tpl = dict.exact(key) ?: continue
                val hit = whole(name) ?: title(name)
                if (hit != null && hit.how in NAME_OK) return Hit("template", key, tpl.replace("{0}", hit.ko))
            }
        }
        return null
    }

    /**
     * 괄호 안 이름이 바뀌는 틀 ('<冻土与火种>网页活动奖励发放' → 틀 '<{0}>网页活动奖励发放' + 이름 번역, PC판 _bracket_template).
     * 앞에 붙은 연도('2026「感谢庆典」直播奖励')는 틀의 {1}에 넣는다. 사전에 없는 이름은 원문 그대로.
     */
    private fun bracketTemplate(q: String): Hit? {
        val m = NAME_BRACKET.find(q) ?: return null
        val g = m.groups[2]!!.range
        val key = q.substring(0, g.first) + "{0}" + q.substring(g.last + 1)
        val year = YEAR_HEAD.find(key)
        val keys = listOfNotNull(key to null, year?.let { "{1}" + key.substring(it.value.length) to it.value })
        for ((k, num) in keys) {
            val ko = dict.exact(k) ?: continue
            val inner = whole(m.groupValues[2]) ?: title(m.groupValues[2])
            val name = if (inner != null && inner.how in NAME_OK) inner.ko else m.groupValues[2]
            val out = ko.replace("{0}", name)
            return Hit("template", k, if (num != null) out.replace("{1}", num) else out)
        }
        return null
    }

    /** '라벨: 값'에서 값이 숫자·시간처럼 한자가 없는 것 ('库存更新倒计时：2D 06:23:15', PC판 _label_value). */
    private fun labelValue(q: String): Hit? {
        val m = LABEL_VALUE.matchEntire(q) ?: return null
        val label = m.groupValues[1]
        // 정규화로 지워진 띄어쓰기 복원: '2D06:23:15' → '2D 06:23:15'
        val value = LETTER_DIGIT.replace(m.groupValues[2].trim { it.isWhitespace() }, "$1 $2")
        for (key in listOf("$label:{0}", "$label:{1}")) {
            dict.exact(key)?.let { return Hit("split", key, it.replace("{0}", value).replace("{1}", value)) }
        }
        return dict.exact(label)?.let { Hit("split", label, "$it: $value") }
    }

    /**
     * 라벨과 설명이 한 줄로 붙어 읽힌 것 ('获得方式)-视相博物馆：…'): 앞 라벨과 뒤 문장을 따로 번역해 잇는다 (PC판 _label_then_text).
     * 숫자 한가운데서 자르지 않고, 뒤 문장의 숫자가 번역에서 사라지면 쓰지 않는다 ('等级16本局信息'이 '레벨 정보 확인'이 됐었음).
     */
    private fun labelThenText(q: String): Hit? {
        for (i in minOf(8, q.length - 3) downTo 2) {
            val head = q.substring(0, i)
            var rest = q.substring(i)
            if (head.last().isDigit() && (rest.firstOrNull()?.let { it == '%' || it == '.' || it.isDigit() } == true)) continue
            val headKo = dict.exact(head) ?: continue
            if (rest.firstOrNull()?.let { it in '一'..'鿿' } == true) continue
            rest = Text.LEADING_JUNK.replace(rest, "")
            val hit = if (Text.hasHan(rest)) lookupFixed(rest) else null
            // '%'를 '9'로 읽은 줄('攻击力+259' = +25%)은 같은 교정을 거친 숫자로 견준다
            if (hit != null && !Text.sameNumbers(rest, hit.ko) && !Text.sameNumbers(PERCENT_AS_9.replace(rest, "$1%"), hit.ko)) continue
            // 원문 칸에는 뒤 문장의 사전 원문 (줄바꿈된 꼬리 판단에 씀)
            if (hit != null) return Hit("split", hit.zh, "$headKo ${hit.ko}")
        }
        return null
    }

    /**
     * 우편 유효기간에서 붙어 읽힌 받은 날짜와 남은 날수 나누기 ('2026-8-188' = 8-1 + 88일). PC판 split_expire와 같음:
     * (오늘 + 남은 날수) - 받은 날짜 = 보관 기간이 흔한 값(30일, 180일 …)에 가까운 쪽.
     */
    private fun splitExpire(y: String, mo: String, rest: String): Pair<String, String>? {
        val today = java.time.LocalDate.now()
        var best: Triple<Double, String, String>? = null
        for (k in listOf(2, 1)) {
            if (rest.length <= k) continue
            val day = rest.substring(0, k)
            val left = rest.substring(k)
            if (left.startsWith("0")) continue
            val got = runCatching { java.time.LocalDate.of(y.toInt(), mo.toInt(), day.toInt()) }.getOrNull() ?: continue
            if (got.isAfter(today.plusDays(1))) continue
            val total = java.time.temporal.ChronoUnit.DAYS.between(got, today) + left.toLong()
            val score = MAIL_VALIDITY.minOf { v -> kotlin.math.abs(total - v).toDouble() / v }
            if (best == null || score < best.first) best = Triple(score, "$y-$mo-$day", left)
        }
        return best?.let { it.second to it.third }
    }

    private fun joined(q: String): Hit? {
        val parts = q.split(',', '、').map { it.trim() }.filter { it.isNotEmpty() }
        if (parts.size !in 2..4 || parts.any { Text.hanCount(it) < 2 }) return null
        val kos = parts.map { p -> dict.exact(p) ?: whole(p)?.takeIf { it.how != "fuzzy_prefix" }?.ko ?: return null }
        return Hit("segment", q, kos.joinToString(", "))
    }

    /** 꾸민 글씨 로고 (통합 전략 테마, 이벤트 배너): OCR이 매번 다르게 읽어도 글자가 충분히 겹치면 같은 로고. */
    private fun logo(s: String): Hit? {
        if (s.length !in 3..8 || Text.hanCount(s) != s.length) return null
        val chars = s.toSet()
        val logos = LOGO_TITLES.filter { t ->
            val shared = (chars intersect t.toSet()).size
            s.last() in t && s.length <= t.length + 1 && dict.exact(t) != null &&
                ((s[0] in t || Text.CONFUSE[s[0]].orEmpty().any { it in t }) && shared >= 2 ||
                    s.length >= t.length - 2 && shared >= maxOf(3.0, t.length / 2.0))
        }
        return if (logos.size == 1) Hit("logo", logos[0], dict.exact(logos[0])!!) else null
    }

    /** 아이콘이 한자 한 글자로 읽히고 나머지는 숫자뿐인 것 (区835, 仓16). 번역할 것이 없음. q는 정규화한 글. */
    private fun isNoise(q: String): Boolean {
        val han = Text.HAN.findAll(q).map { it.value[0] }.toList()
        if (han.size != 1 || !(q.first() == han[0] || q.last() == han[0]) || !Text.DIGITS.containsMatchIn(q)) return false
        return han[0] in Text.NOISE_CHARS ||
            (han[0] !in Text.UNIT_CHARS && q.first() == han[0] && q.substring(1).all { it.isDigit() })
    }

    /** 아이콘+숫자 잡음 줄인가 ('区835'): 줄 합치기에서 위아래로 잇지 않으려고 (PC판 Matcher.is_noise). */
    fun isNoiseLine(text: String): Boolean = Text.normalize(Text.simplify(text)).let { it.isNotEmpty() && isNoise(it) }

    /** 앞부분이 같은 사전 문장 후보들 중 하나 (PC판 _pick_among). cands는 (키, 번역), 사전 순. (고른 것, 점수) 또는 null. */
    private fun pickAmong(cands: List<Pair<String, String>>, qlen: Int): Pair<Pair<String, String>, Int>? {
        if (cands.size == 1) return cands[0] to 100
        // 번역이 숫자만 다르면 첫 후보 (안 보이는 숫자는 fill이 '?'로)
        val shapes = cands.map { Text.skeleton(it.second) }
        if (shapes.toSet().size == 1) return cands[0] to 100
        // 가장 짧은 번역이 나머지 번역들의 앞부분이면 (같은 문장 뒤에 더 붙은 판) 그것
        val loose = shapes.map { Text.loose(it) }
        val base = cands.indices.minWith(compareBy<Int>({ loose[it].length }, { cands[it].first.length }, { cands[it].first }))
        if (loose[base].isNotEmpty() && loose.all { it.startsWith(loose[base]) }) return cands[base] to 90
        // 아니면 길이가 q에 가장 가까운 후보가 q의 1.3배 이하일 때만. 그 밖에는 추측하지 않는다
        val shortest = cands.minOf { it.first.length }
        val near = cands.filter { it.first.length == shortest }
        if (near.size == 1 && shortest <= qlen * 1.3) return near[0] to 80
        return null
    }

    /** q로 시작하는 사전 문장 (줄이 잘렸거나 대사가 다 나오기 전). 여럿이면 pickAmong으로 고르고, 못 고르면 null (PC판 _prefix_hit). */
    private fun prefixHit(q: String): Hit? {
        // 숫자 비교는 정규화한 키로 (원문의 서식 태그 이름 <$ba.dt.burning2>의 숫자를 세지 않게)
        val nq = Text.digits(q)
        val cands = dict.bucket(q, q.length, Int.MAX_VALUE, BUCKET_MAX).filter { Text.digits(it.first).take(nq.size) == nq }
        if (cands.isEmpty()) return null
        val (k, ko) = pickAmong(cands, q.length)?.first ?: return null
        // 같은 앞부분으로 시작하는 문장이 여럿이면(재능 잠재 단계별 수치) 안 보이는 뒤 숫자는 어느 것인지 모름
        val ambiguous = cands.size > 1
        val out = when {
            // 줄이 잘려 앞부분만 보이는 스킬 설명: 번역 틀의 변수({same_wave_repeat_damage_scale:0%})를 날것으로 보이지 않게
            PLACEHOLDER.containsMatchIn(ko.replace("{@nickname}", "")) -> fill(k, ko, q)
            ambiguous && Text.NUMBER.containsMatchIn(ko) -> fill(k, ko, q, ambiguous = true)
            else -> ko
        } ?: ko
        return Hit("prefix", k, out)
    }

    /** PC판 _whole: 완전 일치 → 앞부분 → 숫자 틀 → 헷갈리는 글자 → 두 문구 → 비슷한 문장 → 비슷한 숫자 틀 → 비슷한 앞부분. */
    fun whole(q: String, minPrefix: Int = MIN_PREFIX): Hit? {
        dict.exact(q)?.let { return Hit("exact", q, it) }
        val sq = Text.skeleton(q)
        val numeric = '#' in sq && Text.hasHan(sq)
        // 숫자 틀이 통째로 맞으면('攻击力+50%' = 틀 '攻击力+#') 앞부분 일치보다 그쪽. 앞부분 일치로 가면 같은 수치로
        // 시작하는 긴 설명문('攻击力+50%，自身造成物理和法术伤害时…')이 나왔다. 여러 줄 항목의 한 줄 틀도 통째로 같으면 인정
        val skelExact = if (numeric) dict.skelExact(sq) ?: dict.skelLine(sq) else null
        // 단, q가 숫자로 끝나고 사전에 그 뒤로 숫자·'%'가 이어지는 문장이 있으면 줄 끝에서 숫자가 잘렸을 수 있다
        // ('<战斗中>【伊比利亚】每叠加2层，本干员攻击力+1' + 다음 줄 '%'): 이때는 앞부분 일치를 먼저 본다
        val numberFirst = skelExact != null && !(q.last().isDigit() && q.length >= minPrefix &&
            dict.prefixKeys(q, q.length + 1).any { it[q.length] in "%.0123456789" })
        if (q.length >= minPrefix && !numberFirst) prefixHit(q)?.let { return it }
        if (numeric) {
            var pick: Pair<String, String>? = skelExact  // (원문 틀, 번역 틀)
            var nCands = 1
            if (skelExact == null && sq.length >= minPrefix) {
                // 앞부분만 맞는 틀도 여럿이면 앞부분 일치와 같은 규칙으로 고른다 ('<战斗中>部署时【阿戈尔】盟约每叠加20'은
                // 뒤가 '攻击力+1%'인 틀과 '攻击速度+1'인 틀이 있어, 한쪽 틀의 다른 숫자('10회')가 나왔다)
                val cands = dict.skelBucket(sq, sq.length, Int.MAX_VALUE, BUCKET_MAX)
                val p = if (cands.isEmpty()) null else pickAmong(cands.map { it.first to it.third }, sq.length)
                if (p != null) {
                    pick = cands.first { it.first == p.first.first }.let { it.second to it.third }
                    nCands = cands.size
                } else {
                    // 여러 줄 항목의 한 줄 틀의 앞부분 ('…攻击速度+51，持续45秒'까지만 보인 첫 줄). 위 후보들이 모두 그 줄로
                    // 시작할 때만 (뒤 줄만 다른 문장들). 위 후보끼리 첫 줄부터 다르면 이 줄 틀도 추측이다
                    val lcands = dict.skelLineBucket(sq, BUCKET_MAX)
                    val lp = if (lcands.isEmpty()) null else pickAmong(lcands.map { it.first to it.third }, sq.length)
                    if (lp != null && cands.all { it.first.startsWith(lp.first.first) }) {
                        pick = lcands.first { it.first == lp.first.first }.let { it.second to it.third }
                        nCands = lcands.size
                    }
                }
            }
            // 앞부분만 맞는 틀이 둘 이상이면(재능 잠재 단계별 '4(+1)초' 등) 안 보이는 숫자는 어느 것인지 모름
            if (pick != null) return Hit("number", pick.first, fill(pick.first, pick.second, q, ambiguous = nCands > 1) ?: pick.second)
        }
        // 헷갈리는 글자 교정 (한 글자만 바꿔 보고, 후보가 하나일 때만). 한 글자짜리는 안 함 (홈 로고 '干' → 于 '에')
        if (q.length in 2..12) {
            val variants = q.indices.flatMap { i -> Text.CONFUSE[q[i]].orEmpty().filter { it != q[i] }.map { c -> q.substring(0, i) + c + q.substring(i + 1) } }.toSet()
            val found = variants.mapNotNull { v -> dict.exact(v)?.let { v to it } }
            if (found.size == 1) return Hit("confuse", found[0].first, found[0].second)
            // 숫자 틀로 맞는 것 ('利余10' → 剩余{0} → 남은 10) (폰)
            if (found.isEmpty()) {
                val byNum = variants.mapNotNull { v -> Text.skeleton(v).takeIf { '#' in it }?.let { dict.skelExact(it) }?.let { v to it } }
                if (byNum.size == 1) fill(byNum[0].second.first, byNum[0].second.second, byNum[0].first)?.let { return Hit("confuse", byNum[0].second.first, it) }
            }
        }
        // 두 문구가 한 줄로 붙어 읽힘 ('寻访现已开放' + '特定干员出率上升', 배너 두 줄): 둘 다 사전에 그대로 있을 때만 (PC판과 같음)
        if (q.length in 6..40) {
            for (i in 3..q.length - 3) {
                val a = q.substring(0, i)
                val b = q.substring(i)
                val ka = dict.exact(a) ?: continue
                val kb = dict.exact(b) ?: continue
                if (!Text.hasHan(a) || !Text.hasHan(b)) continue
                return Hit("split", q, "$ka $kb")
            }
        }
        fuzzy(q)?.let { return it }
        fuzzyNumber(q)?.let { return it }
        return fuzzyPrefixHit(q)
    }

    /**
     * 비슷한 문장 (OCR 오타, PC판 _whole의 fuzzy). 첫 두 글자(헷갈리는 글자로 바꾼 것 포함)·끝 두 글자가 같은 사전 문장과,
     * 앞이나 끝에 잡음 한 글자가 붙은 것('览群书组合包子')을 위해 그 글자를 뺀 머리·꼬리가 같은 문장 중에서 찾는다.
     * 숫자·로마 숫자·한자 숫자·괄호 안 이름이 다르면 다른 문장, 부정 글자가 다르면 아주 비슷할 때만.
     */
    private fun fuzzy(q: String): Hit? {
        if (q.length < FUZZY_MIN_LEN) return null
        val span = maxOf(2, q.length / 5)
        val lo = q.length - span
        val hi = q.length + span
        val keys = HashSet<String>()
        // 맨 앞 말줄임표를 OCR이 빼먹은 대사도 ('……要是…' → '要是…', 사전 키는 '.要是…')
        for (h in heads(q, 2) + heads(q.substring(1), 2)) {
            dict.bucket(h, lo, hi).mapTo(keys) { it.first }
            dict.bucket(".$h", lo, hi).mapTo(keys) { it.first }
        }
        dict.suffixBucket(q.takeLast(2), lo, hi).mapTo(keys) { it.first }
        dict.suffixBucket(q.dropLast(1).takeLast(2), lo, hi).mapTo(keys) { it.first }
        // PC판 process.extractOne과 같은 순서 (짧은 것부터, 같은 길이는 사전 순)에서 가장 먼저 나온 최고점
        var best: String? = null
        var bestScore = 0.0
        for (k in keys.sortedWith(compareBy<String>({ it.length }, { it }))) {
            val s = Text.ratioF(q, k)
            if (s >= FUZZY_CUTOFF && (best == null || s > bestScore)) { best = k; bestScore = s }
        }
        val k = best ?: return null
        // OCR 문구가 사전 문장보다 꽤 길면 뒷부분 뜻이 빠지므로 쓰지 않음 (精英阶段1后解锁 ≠ 精英阶段1后)
        // 차이에 부정 글자가 있으면 뜻이 반대일 수 있어 아주 비슷할 때만 ('是那样的。' ≠ '不是那样的……' 91점)
        if (k.length < q.length * 0.85 || Text.digits(k) != Text.digits(q) || Text.romans(k) != Text.romans(q) ||
            Text.cnNums(k) != Text.cnNums(q) || !Text.bracketsAgree(q, k) || (bestScore < 95 && Text.negationDiffers(q, k))
        ) return null
        return dict.exact(k)?.let { Hit("fuzzy", k, it) }
    }

    /** 숫자가 든 짧은 문구의 OCR 오타 ('剩余气收置角色：9'): 숫자를 #로 바꾼 틀끼리, 길이가 비슷한 틀 모두와 비교 (PC판과 같음). */
    private fun fuzzyNumber(q: String): Hit? {
        val sq = Text.skeleton(q)
        if ('#' !in sq || sq.length < FUZZY_MIN_LEN) return null
        val span = maxOf(1, sq.length / 5)
        // 짧은 틀은 두 글자만 틀려도 점수가 78쯤으로 떨어진다. 숫자 자리 수까지 같아야 하므로 조금 낮춰 줌
        val cutoff = if (sq.length <= 12) 75.0 else FUZZY_CUTOFF.toDouble()
        var best: String? = null
        var bestScore = 0.0
        for (k in skelOfLen(sq.length - span, sq.length + span)) {
            val s = Text.ratioF(sq, k)
            if (s >= cutoff && (best == null || s > bestScore)) { best = k; bestScore = s }
        }
        val key = best ?: return null
        // 낮춘 기준으로 잡혔으면 첫 글자와 끝 두 글자는 같아야 함 (精英阶段#后更新 ≠ 精英阶段#后解锁)
        if (bestScore < FUZZY_CUTOFF) {
            val a = sq.replace("#", ""); val b = key.replace("#", "")
            if (a.isEmpty() || b.isEmpty() || a[0] != b[0] || a.takeLast(2) != b.takeLast(2)) return null
        }
        if (sq.count { it == '#' } != key.count { it == '#' } || Text.cnNums(key) != Text.cnNums(sq)) return null
        if (bestScore < 95 && Text.negationDiffers(sq, key)) return null
        val (zh, ko) = dict.skelExact(key) ?: return null
        return fill(zh, ko, q, strict = true)?.let { Hit("fuzzy_number", zh, it) }
    }

    /** 비슷한 앞부분의 결과: 점수, 키, 숫자 틀 표인가, 동점 종류(null·"numbers"·"differs"). */
    class FuzzyPrefix(val score: Double, val key: String, val skel: Boolean, val kind: String?)

    /**
     * 비슷한 앞부분: 줄바꿈된 긴 문장의 첫 줄에 OCR 오타가 섞인 것 (PC판 _fuzzy_prefix). 문장 표와 숫자 틀 표를 함께 본다.
     * 첫 4글자(헷갈리는 글자로 바꾼 것 포함)·첫 3글자·머리의 말줄임표를 빼먹은 것('嗯博士是')으로 후보를 찾는다.
     * 최고점 후보가 여럿이면: 번역이 숫자만 다르거나 가장 짧은 번역이 나머지의 앞부분이면 kind "numbers"
     * (안 보이는 숫자는 '?'), 번역이 서로 다르면 "differs" (고를 근거가 없음).
     */
    fun fuzzyPrefix(q: String, cutoff: Int = 85): FuzzyPrefix? {
        if (q.length < FUZZY_PREFIX_MIN_LEN) return null
        fun prefixHeads(k: String): Set<String> {
            val starts = heads(k, 4)
            val hs = HashSet(starts)
            for (h in starts) {
                hs += h.take(3)
                for (i in 1..2) hs += h.take(i) + "." + h.drop(i).take(3 - i)
            }
            return hs
        }
        var best = -1.0
        val tied = HashSet<Pair<String, Boolean>>()
        fun scan(k: String, skel: Boolean, hs: Set<String>) {
            // 점수가 기준을 넘을 수 없는 짧은 문장은 미리 뺀다 (공통 부분열 ≤ 문장 길이 m: 200m/(n+m) ≥ cutoff)
            val minLen = (cutoff * k.length + (200 - cutoff) - 1) / (200 - cutoff)
            for (head in hs) {
                for (key in if (skel) dict.skelPrefixKeys(head, minLen) else dict.prefixKeys(head, minLen)) {
                    val s = Text.ratioF(k, key.take(k.length))
                    if (s < cutoff) continue
                    if (s > best) { best = s; tied.clear(); tied += key to skel } else if (s == best) tied += key to skel
                }
            }
        }
        val sq = Text.skeleton(q)
        scan(q, false, prefixHeads(q))
        scan(sq, true, prefixHeads(sq))
        // 대사 맨 앞의 말줄임표를 OCR이 빼먹은 것 ('……要是在这里' → '要是在这里', 사전 키는 '.要是…'): 다른 후보가 없을 때만 (폰)
        if (tied.isEmpty()) scan(q, false, heads(q, 3).map { ".$it" }.toSet())
        if (tied.isEmpty()) return null
        // 같은 점수면 짧은(q에 가까운) 문장, 그다음 글자 순서로: 실행마다 같은 결과
        val order = compareBy<Pair<String, Boolean>>({ it.first.length }, { it.first }, { it.second })
        var pick = tied.minWith(order)
        var kind: String? = null
        if (tied.size > 1) {
            val shapes = tied.associateWith { (k, skel) -> Text.skeleton((if (skel) dict.skelExact(k)?.second else dict.exact(k)).orEmpty()) }
            kind = "numbers"
            if (shapes.values.toSet().size > 1) {
                // 가장 짧은 번역이 나머지의 앞부분이면(같은 문장 뒤에 더 붙은 판) 그것을 쓰고, 아니면 고를 근거가 없음
                val loose = shapes.mapValues { Text.loose(it.value) }
                pick = tied.minWith(compareBy<Pair<String, Boolean>>({ loose.getValue(it).length }).then(order))
                val base = loose.getValue(pick)
                if (base.isEmpty() || !loose.values.all { it.startsWith(base) }) kind = "differs"
            }
        }
        return FuzzyPrefix(best, pick.first, pick.second, kind)
    }

    /** _whole 끝의 비슷한 앞부분 (PC판과 같은 거르기). */
    private fun fuzzyPrefixHit(q: String): Hit? {
        val fp = fuzzyPrefix(q, 88) ?: return null
        // 짧은 글(라벨 두 개가 합쳐진 '移动速度三攻击速度')이 아주 긴 문장의 앞부분으로 잡히면 엉뚱한 설명문이 나옴.
        // 숫자 틀로 비교했으면 틀 길이로 ('予愿安洁莉娜攻击628'(스탯 줄)은 틀 9글자로 재능 설명의 앞부분에 걸렸음)
        val k = if (fp.skel) Text.skeleton(q) else q
        if (k.length < 10 && fp.key.length > 2 * k.length) return null
        // 최고점 후보가 여럿이고 번역이 서로 다르면 고를 근거가 없음
        if (fp.kind == "differs") return null
        // 부정 글자 비교는 겹치는 앞부분끼리 (q가 사전 문장보다 길면 뒤에 붙은 다음 줄 '本局不再提'의 不까지 세었음)
        val n = minOf(k.length, fp.key.length)
        if (fp.score < 95 && Text.negationDiffers(k.take(n), fp.key.take(n))) return null
        // 숫자만 다른 후보가 여럿이면(재능 잠재 단계별 수치) 안 보이는 숫자는 '?'
        val ambiguous = fp.kind == "numbers"
        if (fp.skel) {
            val (zh, ko) = dict.skelExact(fp.key) ?: return null
            return fill(zh, ko, q, strict = true, ambiguous = ambiguous)?.let { Hit("fuzzy_prefix", zh, it) }
        }
        val ko = dict.exact(fp.key) ?: return null
        if (Text.digits(fp.key).take(Text.digits(q).size) != Text.digits(q)) return null
        val out = when {
            PLACEHOLDER.containsMatchIn(ko.replace("{@nickname}", "")) -> fill(fp.key, ko, q, ambiguous = ambiguous)
            ambiguous && Text.NUMBER.containsMatchIn(ko) -> fill(fp.key, ko, q, ambiguous = true)
            else -> ko
        } ?: ko
        return Hit("fuzzy_prefix", fp.key, out)
    }

    /** 앞 n글자와, 그중 한 글자를 헷갈리는 글자로 바꾼 머리들 */
    private fun heads(q: String, n: Int): Set<String> {
        val h = q.take(n)
        return setOf(h) + h.indices.flatMap { i -> Text.CONFUSE[h[i]].orEmpty().filter { it != h[i] }.map { c -> h.substring(0, i) + c + h.substring(i + 1) } }
    }

    /** text가 사전의 어떤 문장의 앞부분인가 (줄바꿈된 문장 합치기 판단용). fuzzy면 OCR 오타는 조금 허용. */
    fun canContinue(text: String, fuzzy: Boolean = true): Boolean {
        var t = PHONE_FIX.fold(Text.simplify(text)) { acc, (a, b) -> acc.replace(a, b) }
        if (nickNorm.isNotEmpty() && nickNorm in t) t = t.replace(nickNorm, "{@nickname}")
        val q = Text.LEADING_JUNK.replace(Text.normalize(t), "")
        if (q.isEmpty()) return false
        if (dict.firstWithPrefix(q) != null || dict.skelFirstWithPrefix(Text.skeleton(q)) != null) return true
        return fuzzy && fuzzyPrefix(q) != null
    }

    /** 사전에 그대로 있는 완결된 문구인가 (따로 완결된 두 줄을 붙이지 않으려고). */
    fun isEntry(text: String): Boolean {
        val q = Text.normalize(Text.simplify(text))
        if (dict.exact(q) != null) return true
        val s = Text.LEADING_JUNK.replace(q, "")
        return dict.exact(s) != null || (s.length >= 3 && s[0] in Text.ICON_CHARS && dict.exact(s.substring(1)) != null)
    }

    /** text가 긴 문장 fullZh의 끝부분인가 (줄바꿈된 마지막 줄). */
    fun isEndOf(text: String, fullZh: String): Boolean {
        val q = Text.normalize(Text.simplify(text)).trimEnd('.', '!', '?', '"')
        val z = Text.normalize(fullZh).trimEnd('.', '!', '?', '"')
        return Text.hasHan(q) && z.length > q.length + 6 && z.endsWith(q)
    }

    /**
     * text로 시작하는 사전 문장들의 키(정규화한 원문). 앞부분이 같은 문장이 여럿일 때(스테이지 효과 설명)
     * 아랫줄로 맞는 것을 고르려고 (PC판 Matcher.prefix_candidates).
     */
    fun prefixCandidates(text: String, limit: Int = 40): List<String> {
        val q = Text.normalize(PHONE_FIX.fold(Text.simplify(text)) { acc, (a, b) -> acc.replace(a, b) })
        if (q.isEmpty()) return emptyList()
        return dict.bucket(q, q.length, 100_000, limit).map { it.first }
    }

    /** text가 윗줄에서 이미 통째로 번역한 문장(fullZh)의 일부인가 (줄바꿈된 꼬리 줄, PC판 is_tail_of). */
    fun isTailOf(text: String, fullZh: String): Boolean {
        val q = PROGRESS.replace(Text.normalize(Text.simplify(text)), "")
        val full = Text.normalize(fullZh)
        // 한자 없이 숫자·괄호만 남은 마지막 줄 ('…降低至攻击力的5' + '0%）'). 숫자만 있는 줄은 별개 글자일 수 있으므로 문장부호가 섞인 것만
        if (!Text.hasHan(q)) return q.length >= 2 && q.any { !(it in '0'..'9' || it in 'A'..'Z' || it in 'a'..'z') } && full.endsWith(q)
        // 한 글자만 남은 마지막 줄 ('…今天想买点什么' + '吗？'): 윗문장이 그것으로 끝날 때만 (PC판과 같음)
        // 짧은 세로 로고('终/端')는 아래 한 글자만 따로 읽혀도 꼬리 (PC판과 같음)
        if (Text.hanCount(q) < 2) return (q.length >= 2 || full.length <= 4) && full.endsWith(q)
        if (full.contains(q)) return true
        // 숫자·변수를 #로 바꿔 비교 (사전 문장은 '{n}', 화면은 '3'). OCR 오타가 섞인 꼬리 줄('颧外' ↔ '额外')은
        // 같은 길이 구간과 아주 비슷하면 꼬리
        val sq = Text.skeleton(q)
        val sFull = Text.skeleton(full)
        if (sFull.contains(sq)) return true
        if (Text.hanCount(q) < TAIL_FUZZY_MIN) return false
        if ((0..maxOf(0, sFull.length - sq.length)).none { i -> Text.ratioF(sq, sFull.substring(i, minOf(sFull.length, i + sq.length))) >= TAIL_FUZZY_CUTOFF }) return false
        // 비슷하기만 해서는 안 됨: '格的干员攻击速度+1，持续30秒'은 '…干员攻击力+1%，持续30秒' 문장과 75점이 넘지만 다른 문장의 꼬리.
        // 꼬리의 한자 덩어리는 문장에 그대로 있어야 한다. OCR 오타는 세 글자 이상 덩어리에서 한 글자까지만 봐준다 (PC판과 같음)
        return HAN_RUN.findAll(sq).all { wordIn(it.value, sFull) }
    }

    /** word가 full에 그대로 있거나, 세 글자 이상이면 같은 길이 구간과 한 글자만 다른가 (PC판 _word_in). */
    private fun wordIn(word: String, full: String): Boolean {
        if (word in full) return true
        val n = word.length
        if (n < 3) return false
        return (0..full.length - n).any { i -> (0 until n).count { word[it] != full[i + it] } <= 1 }
    }

    private fun parseLevels(sets: String): List<Map<String, Double>> = sets.split('\n').map { line ->
        line.split(',').filter { '=' in it }.associate { it.substringBeforeLast('=') to it.substringAfterLast('=').toDouble() }
    }

    /**
     * 스킬 설명: 게임 데이터의 레벨별 수치 중 화면 숫자와 맞는 레벨로 채운다 (화면 숫자는 레벨을 고르는 데만 씀, PC판 _fill_levels).
     * 보이는 숫자로 레벨을 하나로 못 좁히면 레벨마다 다른 자리만 '?'. 보이는 숫자가 어느 레벨과도 안 맞으면 null.
     */
    private fun fillLevels(zh: String, ko: String, q: String, sets: List<Map<String, Double>>): String? {
        val pairs = TOKEN.findAll(zh).map { it.value }.toList().zip(Text.NUMBER.findAll(q).map { it.value }.toList())
        var good = sets
        if (pairs.isNotEmpty()) {
            val scored = sets.map { vals ->
                var hit = 0
                var miss = 0
                for ((tok, got) in pairs) {
                    val want = (if (tok.startsWith("{")) formatValue(tok, vals) else tok) ?: continue
                    if (ocrMatches(want, got)) hit++ else miss++
                }
                Triple(miss, hit, vals)
            }
            val least = scored.minOf { it.first }
            val best = scored.filter { it.first == least }
            if (least > 0 && best.none { it.second > 0 }) return null
            good = best.map { it.third }
        }
        return PLACEHOLDER.replace(ko) { m ->
            if (m.value == "{@nickname}") return@replace m.value
            val found = good.mapNotNull { formatValue(m.value, it) }.toSet()
            if (found.size == 1) found.first() else "?"
        }
    }

    /**
     * 숫자 틀로 찾은 문장: zh의 숫자·변수 자리에 화면의 숫자를 넣어 ko를 만든다 (PC판 _fill).
     * strict: 원문에 그대로 쓰인 숫자를 화면 숫자로 바꿀 수 없으면 null (비슷한 문장의 다른 날짜·수치를 그대로 보여 주지 않게).
     * ambiguous: 숫자만 다른 후보가 여럿 (안 보이는 숫자는 '?').
     */
    private fun fill(zh: String, ko0: String, q0: String, strict: Boolean = false, ambiguous: Boolean = false): String? {
        // 서식 태그 이름의 숫자(<$ba.dt.burning2>)를 수치로 세지 않게 먼저 지운다 (어차피 화면에는 안 보임)
        val ko = Text.stripTags(ko0)
        val plainZh = Text.stripTags(zh)
        dict.levels(Text.normalize(zh))?.let { sets -> fillLevels(plainZh, ko, q0, parseLevels(sets))?.let { return it } }
        // 날짜와 시각이 붙은 것('2026/11/0703:59')은 떼어 둔다: 한 숫자 '0703'으로 세면 뒤 자리가 모두 밀림
        val q = Q_DATETIME_GLUED.replace(q0, "$1 $2")
        // 아이콘이 0으로 읽혀 '05天'처럼 앞에 붙는 경우가 있어 정수의 앞자리 0은 뗀다. 단, 시각·날짜 안의 숫자(12:00, 2026/10/05)는 그대로
        val matches = Text.NUMBER.findAll(q).toList()
        val values = matches.map { m ->
            val before = q.getOrNull(m.range.first - 1); val after = q.getOrNull(m.range.last + 1)
            val keepZero = (before != null && before in ":/-") || (after != null && after in ":/") || '.' in m.value
            if (keepZero) m.value else m.value.trimStart('0').ifEmpty { "0" }
        }
        val spans = TOKEN.findAll(plainZh).toList()
        val tokens = spans.map { it.value }
        // 원문의 숫자·변수 자리마다 화면의 몇 번째 숫자인지: 앞뒤 글자로 맞춘다 (순서대로 짝지으면, 앞 숫자가 아이콘에
        // 가려 안 보일 때 '层数+（每回合至多叠加4层）'의 4가 첫 자리 '+4'로 들어갔음).
        // '{@tag}'·'{@nickname}'처럼 게임이 글을 넣는 자리는 숫자가 아니므로 짝짓지 않는다
        val numI = tokens.indices.filter { !tokens[it].startsWith("{@") }
        val qAt = arrayOfNulls<Int>(tokens.size)
        numI.zip(alignNumbers(plainZh, numI.map { spans[it] }, q, matches)).forEach { (i, j) -> qAt[i] = j }
        // '{@tag}'에 게임이 넣는 진행도 ('-3（当前进度0/3）'): 화면의 괄호 숫자만 옮긴다
        val progress = TAG_PROGRESS.find(q)
        val named = HashMap<String, String>()
        val namedAt = HashMap<String, Int>()
        for (i in tokens.indices) {
            val j = qAt[i] ?: continue
            if (tokens[i].startsWith("{")) { named[tokens[i]] = values[j]; namedAt[tokens[i]] = j }
        }
        // 한섭은 변수에 단위까지 넣어 쓰기도 함: 중섭 '{0}天后开放' / 한섭 '{0} 후 개방'. 원문 변수 뒤의 단위가 번역 틀에 없으면 붙인다
        val unitAfter = HashMap<String, String>()
        for (t in named.keys) {
            val after = plainZh.substring(plainZh.indexOf(t) + t.length)
            val unit = Text.UNITS.entries.firstOrNull { after.startsWith(it.key) }
                // 원문 틀에는 단위가 없고 화면 숫자 뒤에만 있는 것 ('1天后解锁' ↔ 틀 '{0}后解锁', 한섭 '{0} 후 개방')
                ?: q.substring(matches[namedAt.getValue(t)].range.last + 1).let { qa -> Text.UNITS.entries.firstOrNull { qa.startsWith(it.key) } }
            unit?.let { unitAfter[t] = it.value }
        }
        var out = PLACEHOLDER.replace(ko) { m ->
            val tok = m.value
            if (tok == "{@nickname}") return@replace tok  // 박사 이름은 lookup이 넣는다
            if (tok.startsWith("{@")) return@replace if (progress != null && tok == "{@tag}") "(${progress.groupValues[1]})" else ""
            var v = named[tok] ?: "?"
            val nxt = ko.getOrNull(m.range.last + 1)
            val unit = unitAfter[tok]
            // 번역 틀에서 변수 바로 뒤에 한글이 붙어 있으면('{0}초간', '{0}명') 이미 단위가 있는 것
            if (unit != null && !(nxt != null && nxt in '가'..'힣')) v += unit
            v
        }
        // 원문에 그대로 쓰인 숫자가 화면과 다르면(같은 틀의 다른 수치) 화면 값으로 바꿈
        val lit = tokens.indices.filter { !tokens[it].startsWith("{") }
        val literalZh = lit.map { tokens[it] }
        val literalQ = lit.map { i -> qAt[i]?.let { values[it] } }.toMutableList()  // 안 보이는 자리는 null
        // 줄 끝에서 잘린 숫자 ('…自身攻击力2' ↔ 사전 '…攻击力25%的法术伤害'): 화면 값이 아니라 안 보이는 값.
        // 같은 틀의 문장이 하나뿐이면 사전 값이 곧 그 값이고, 여럿이면 모름('?')
        val last = matches.size - 1
        if (last >= 0 && matches[last].range.last + 1 == q.trimEnd().length) {
            val j = lit.indices.firstOrNull { qAt[lit[it]] == last }
            if (j != null) {
                val z = literalZh[j]
                val v = literalQ[j]!!
                if (z != v && z.startsWith(v) && Text.hasHan(plainZh.substring(spans[lit[j]].range.last + 1))) {
                    literalQ[j] = if (dict.skelMulti(Text.skeleton(zh)) || ambiguous) null else z
                }
            }
        }
        val visible = literalQ.count { it != null }
        val differs = literalZh.indices.any { literalQ[it] != null && literalQ[it] != literalZh[it] }  // 화면에 보이는 숫자가 원문과 다름
        val nOut = Text.NUMBER.findAll(out).count()
        if (differs && visible == literalZh.size && literalZh.size == nOut) {
            out = renumber(out, literalZh, literalQ)
        } else if ((differs || ambiguous || dict.skelMulti(Text.skeleton(zh))) && (!strict || ambiguous) &&
            visible < literalZh.size && literalZh.size == nOut
        ) {
            // 일부만 보이는 문장 ('攻击力+25%，攻击速度' ↔ 사전 '攻击力+4%，攻击速度+4', 재능 잠재 단계별 문장):
            // 보이는 숫자는 화면 값, 안 보이는 숫자는 단계마다 다를 수 있으므로 '?'.
            // strict여도 숫자만 다른 후보가 여럿(ambiguous)이면 같은 방식 (어느 후보의 숫자도 고르지 않음)
            out = renumber(out, literalZh, literalQ)
        } else if (differs && strict) return null
        return out
    }

    /**
     * 원문 숫자·변수 자리(spans)마다 짝이 되는 화면 숫자(matches)의 번호, 없으면 null (PC판 _align_numbers).
     * 숫자를 표시로 바꾼 두 글을 글자 단위로 맞춰(difflib과 같은 방식) 같은 자리에 온 표시끼리 짝짓는다.
     * 화면 숫자 중 순서대로 짝지을 때보다 적게 맞으면(OCR이 글을 많이 망가뜨림) 순서대로.
     */
    private fun alignNumbers(plainZh: String, spans: List<MatchResult>, q: String, matches: List<MatchResult>): List<Int?> {
        val inOrder = spans.indices.map { if (it < matches.size) it else null }
        if (spans.isEmpty() || matches.isEmpty()) return inOrder
        fun marked(s: String, ms: List<MatchResult>): String {
            val parts = ArrayList<String>()
            var last = 0
            for (t in ms) {
                parts += Text.normalize(GAME_SLOT.replace(s.substring(last, t.range.first), ""))
                last = t.range.last + 1
            }
            parts += Text.normalize(GAME_SLOT.replace(s.substring(last), ""))
            return parts.joinToString(MARK.toString())
        }
        val zs = marked(plainZh, spans)
        val qs = marked(q, matches)
        val zNo = HashMap<Int, Int>()
        zs.forEachIndexed { k, c -> if (c == MARK) zNo[k] = zNo.size }
        val qNo = HashMap<Int, Int>()
        qs.forEachIndexed { k, c -> if (c == MARK) qNo[k] = qNo.size }
        val at = arrayOfNulls<Int>(spans.size)
        for (block in Text.matchingBlocks(zs, qs)) {
            val (a, b, size) = block
            for (k in 0 until size) if (zs[a + k] == MARK) at[zNo.getValue(a + k)] = qNo.getValue(b + k)
        }
        if (at.count { it != null } < minOf(spans.size, matches.size)) return inOrder
        return at.toList()
    }

    /**
     * 번역문 out의 숫자를 화면 값으로 바꾼다 (PC판 _renumber). qNums는 zhNums 자리마다 화면 값, 안 보이는 자리는 null('?').
     * 한국어는 어순이 달라 숫자 순서도 다르므로 값으로 짝짓는다: 사전 원문의 값 → 화면 값. 원문에 같은 값이 두 번 있는데
     * 화면 값이 다르거나, 번역문의 숫자가 원문 숫자와 다르면(번역이 수치를 바꿔 씀) 순서대로.
     */
    private fun renumber(out: String, zhNums: List<String>, qNums: List<String?>): String {
        fun unknown(tok: String) = "?" + if (tok.endsWith("%")) "%" else ""
        var table: HashMap<String, String?>? = HashMap()
        for ((z, v) in zhNums.zip(qNums)) {
            val t = table!!
            if (t.containsKey(z)) {
                if (t[z] != v) { table = null; break }
            } else t[z] = v
        }
        val byValue = table
        if (byValue != null && Text.NUMBER.findAll(out).map { it.value }.toList().sorted() == zhNums.sorted()) {
            return Text.NUMBER.replace(out) { m -> byValue[m.value] ?: unknown(m.value) }
        }
        val it = qNums.iterator()
        return Text.NUMBER.replace(out) { m -> (if (it.hasNext()) it.next() else null) ?: unknown(m.value) }
    }

    companion object {
        // 박사 이름을 모를 때: '{@nickname} 박사' → '박사', 'Dr.{@nickname}' → '박사'
        private val NICK_BEFORE_TITLE = Regex("\\{@nickname\\}\\s*(?=박사)")
        private val NICK_DR = Regex("Dr\\.\\s?\\{@nickname\\}")
        private const val MIN_PREFIX = 6
        private const val BUCKET_MAX = 3000  // PC판 FUZZY_PREFIX_MAX_CANDS (앞부분이 같은 후보를 보는 창)
        private const val TAIL_FUZZY_MIN = 6
        private const val TAIL_FUZZY_CUTOFF = 75  // 바로 아래 줄일 때만 보므로(위치 조건) 조금 너그럽게
        private const val FUZZY_MIN_LEN = 5
        private const val FUZZY_PREFIX_MIN_LEN = 8
        private const val FUZZY_CUTOFF = 85
        // 로고·제목처럼 짧은 고유명사의 한 글자 오독 교정 길이 (PC판 TITLE_MIN_LEN, TITLE_MAX_LEN)
        private const val TITLE_MIN_LEN = 3
        private const val TITLE_MAX_LEN = 10
        private val PLACEHOLDER = Regex("\\{[^{}]*\\}")
        private val VAR = Regex("\\{(-)?([^:{}]+)(?::([^{}]*))?\\}")

        /** 스킬 설명 변수({atk:0%}, {-move_speed:0%}, {duration:0.0})를 게임처럼 숫자로 (PC판 format_value). */
        fun formatValue(token: String, vals: Map<String, Double>): String? {
            val m = VAR.matchEntire(token) ?: return null
            val raw = vals[m.groupValues[2].lowercase()] ?: return null
            var v = java.math.BigDecimal(raw.toString())
            if (m.groupValues[1].isNotEmpty()) v = v.negate()
            var fmt = m.groupValues[3]
            val pct = fmt.endsWith("%")
            if (pct) {
                v = v.multiply(java.math.BigDecimal(100))
                fmt = fmt.dropLast(1)
            }
            val text = if (fmt.isNotEmpty()) {
                v.setScale(if ('.' in fmt) fmt.substringAfter('.').length else 0, java.math.RoundingMode.HALF_UP).toPlainString()
            } else {
                val s = v.stripTrailingZeros()
                if (s.scale() <= 0) s.toBigInteger().toString() else s.toPlainString()
            }
            return text + if (pct) "%" else ""
        }

        /** 화면 숫자가 데이터 수치와 같은가. OCR이 '%'를 9·96으로 읽은 것도 같다고 본다 (+30% → +3096). */
        fun ocrMatches(expected: String, got: String): Boolean {
            val e = expected.trimEnd('%').trimStart('+', '-')
            val g = got.trimEnd('%').trimStart('+', '-')
            return g == e || (expected.endsWith("%") && g.startsWith(e) && g.substring(e.length) in setOf("9", "96", "6"))
        }

        /** 사전 원문의 숫자 자리마다 '%'로 끝나는지 (화면 숫자와 같은 순서). {atk:0%}·'4%'·'{0}%'는 참 (PC판 percent_slots). */
        fun percentSlots(zh: String): List<Boolean> {
            val plain = Text.stripTags(zh)
            return TOKEN.findAll(plain).filter { it.value != "{@nickname}" }.map { m ->
                val tok = m.value
                if (tok.startsWith("{")) tok.dropLast(1).endsWith("%") || plain.getOrNull(m.range.last + 1).let { it == '%' || it == '％' }
                else tok.endsWith("%")
            }.toList()
        }

        /** '%'를 '9'로 읽은 것 같은 숫자들이 화면 숫자 중 몇 번째인지 (0부터). 셀 수 없으면 null (PC판 _percent_as_9_at). */
        private fun percentAs9At(text: String): List<Int>? {
            val q = Text.normalize(text)
            val starts = Text.NUMBER.findAll(q).map { it.range.first }.toList()
            val at = ArrayList<Int>()
            for (m in PERCENT_AS_9.findAll(q)) {
                val i = starts.indexOf(m.groups[1]!!.range.first + 1)  // 부호 다음이 숫자 시작
                if (i < 0) return null
                at += i
            }
            return at.ifEmpty { null }
        }

        /** 사전 원문 zh의 at번째 숫자 자리들이 모두 '%'로 끝나는가. */
        private fun slotsArePercent(zh: String, at: List<Int>?): Boolean {
            if (at.isNullOrEmpty()) return false
            val slots = percentSlots(zh)
            return at.all { it < slots.size && slots[it] }
        }

        /** 목적격 조사: 받침 있으면 '을', 없으면 '를' (한글이 아니면 '을(를)'). */
        private fun objectParticle(word: String): String {
            val c = word.trimEnd().lastOrNull() ?: '가'
            if (c !in '가'..'힣') return "을(를)"
            return if ((c.code - 0xAC00) % 28 != 0) "을" else "를"
        }

        private val TOKEN = Regex("\\{[^{}]*\\}|\\d+(?:\\.\\d+)?%?")
        // 게임이 글을 넣는 자리 ({@tag}, {@nickname}): 숫자 자리가 아님
        private val GAME_SLOT = Regex("\\{@[^{}]*\\}")
        private const val MARK = '\u0000'  // 숫자 자리 짝짓기에서 숫자 자리 표시
        // '{@tag}'에 게임이 넣는 진행도 ('-3（当前进度0/3）')
        private val TAG_PROGRESS = Regex("[(（][^()（）]*?(\\d+/\\d+)[)）]")
        // 화면 글에서 날짜·시각이 붙은 것 (연도 앞자리가 잘린 '6/11/2903:59'도)
        private val Q_DATETIME_GLUED = Regex("(\\d{1,4}/\\d{1,2}/\\d{2})(\\d{2}:\\d{2})")
        private val PARTICLES = "了的吗呢吧啊呀哦嘛么着过".toSet()
        // '+'/'-' 뒤 숫자의 '%'를 '9'로 읽은 자리 ('+259' = '+25%'). 뒤에 숫자가 이어지지 않는 9만.
        // 뒤에 '%'가 이미 있으면 9는 진짜 숫자 ('+29%'를 '+2%%'로 바꿔 '+2%'가 나왔음)
        private val PERCENT_AS_9 = Regex("([+\\-＋－]\\d+)9(?![\\d.:/%])")
        private val PERCENT_RETRY = setOf("number", "segment", "fuzzy_number")
        private val PERCENT_TAKE = setOf("number", "template", "fuzzy_number")
        // 자원 수집 화면의 요일 표시 (周一二五六开放 → 월·화·금·토 개방)
        private val WEEKDAY = Regex("周([一二三四五六日]+)开放")
        private val WEEKDAY_KO = "一二三四五六日".zip("월화수목금토일").toMap()
        private val MONTH_ONLY = Regex("(\\d+)月")
        private val BRACKETED = Regex("([\\[<「\"])([^\\[\\]<>「」\"]{2,20})([\\]>」\"])")
        private val BRACKET_OK = setOf("exact", "alias", "title", "confuse", "fuzzy", "icon")
        // 괄호 틀·직군 이름에서 이름으로 인정하는 찾기 방식
        private val NAME_OK = setOf("exact", "title", "confuse")
        // 문장 속 괄호 이름 ('《时间啊,向前!》TL-5轰鸣的沉默'): 덩어리 번역에서 통째로 (정규화 전 원문에 씀)
        private val BRACKET_SPAN = Regex("[《〈<\\[【「“\"][^《》〈〉<>\\[\\]【】「」“”\"]{2,20}[》〉>\\]】」”\"]")
        private val DIGIT_HEAD = Regex("\\d([\\u4e00-\\u9fff]{2}.*)")
        // 둘째: 앞에 붙은 숫자 1~3자리 + 점 ('0.4天', 홈 창고의 알림 '!2' + '6天' = '02.6天')
        private val ICON_NUM = Regex("[A-Za-z¥?.]+(\\d+(?:天|小时|分钟|分|秒|日))|\\d{1,3}[.,](\\d+(?:天|日))")
        // 채용 결과 '직군 + (직군 아이콘) + 이름' (PC판 CLASS_KO / CLASS_NAME·CLASS_LOOSE)
        private val CLASS_KO = mapOf("先锋" to "뱅가드", "近卫" to "가드", "重装" to "디펜더", "狙击" to "스나이퍼",
            "术师" to "캐스터", "医疗" to "메딕", "辅助" to "서포터", "特种" to "스페셜리스트")
        private val CLASS_NAME = Regex("([\\u4e00-\\u9fff]{2})(之|A|Δ|△|图)?([\\u4e00-\\u9fff]{1,12})")
        private val ROOM_BARS = Regex("(.+?(?:站|室|舍|中枢))[0-9OIlMm|!.]+")
        // 꾸민 글씨 로고 (사전 키 모양: ：→:)
        private val LOGO_TITLES = listOf(
            "傀影与猩红孤钻", "水月与深蓝之树", "探索者的银凇止境", "萨卡兹的无终奇语", "岁的界园志异", "沉沦者的黑流树海", "视相博物馆:演化",
        )
        // 짧은 이름 바로 뒤의 숫자 (스탯 '法术抗性15')
        private val LABEL_NUM = Regex("([一-鿿]{2,6})(\\d+(?:\\.\\d+)?%?)")
        private val LABEL_FRACTION = Regex("([一-鿿]{2,6})/(\\d+)")
        // '라벨: 값' (값에 한자가 없음) — '库存更新倒计时：2D 06:23:15'
        private val LABEL_VALUE = Regex("([^:]*[一-鿿][^:]*):([^一-鿿]+)")
        private val LETTER_DIGIT = Regex("([A-Za-z])(\\d)")
        private val STORY_TITLE = Regex("<(.+?)>([A-Z]{0,3}\\d{1,2}-\\d{1,2})(.+?)(幕间|行动前|行动后)?")
        // 덩어리 번역의 한자 덩어리 (안의 '，'·'、'까지 한 덩어리, 정규화 전 원문 기준) (PC판 HAN_RUN)
        private val SEG_RUN = Regex("[一-鿿](?:[一-鿿，、]*[一-鿿])?")
        // 꼬리 줄의 한자 덩어리 (PC판 HAN_WORD)
        private val HAN_RUN = Regex("[一-鿿]+")
        // 숫자 옆 한 글자 단위 (덩어리 번역 전용, PC판 UNITS: '点'은 옮기지 않음)
        private val SEG_UNITS = Text.UNITS + ("点" to "")
        private val SEG_UNIT_ORDER = SEG_UNITS.keys.sortedByDescending { it.length }
        private val SPACES = Regex("\\s+")
        // 폰 OCR이 늘 같은 식으로 틀리는 두 글자 낱말 (숫자가 붙은 글이라 별칭표로는 못 잡음: '利余可放置角包:3')
        private val PHONE_FIX = listOf("利余" to "剩余", "角包" to "角色")
        // 괄호 안 이름 (정규화 뒤 모양: 《》→<>, 【】→[], “”→"; 폰 OCR의 『』도)
        private val NAME_BRACKET = Regex("([<\\[「『\"])([^<>\\[\\]「」『』\"]{1,20})([>\\]」』\"])")
        private val YEAR_HEAD = Regex("^\\d+")
        private val EXPIRE = Regex("(\\d{4})-(\\d{1,2})-(\\d{2,})日后过期(\\d*)")
        private val DATE_TIME = Regex("(\\d{4}/\\d{1,2}/\\d{2})(\\d{2}:\\d{2})")
        private val DATETIME_GLUED = Regex("(\\d{4}[/-]\\d{1,2}[/-]\\d{2})(\\d{2}:\\d{2})")
        // 라벨 뒤 쉼표·점을 같이 읽기도 함 ('作战结束时间，2026/11/2203:59': 앞부분 맞추기로 '2026/11/2203'만 남았음), ':'를 1로 읽기도
        private val END_TIME = Regex("(作战)?结[束東]时间[:,，\\-_.1]?(\\d{4})/(\\d{1,2})/(\\d{2})[.\\s]?(\\d{2}):?(\\d{2})(?:剩?余(\\d*)天?)?[^\\p{L}\\p{N}_]*")
        // 통합 전략 결과 화면의 기록 줄, 상점의 구매 확인, 끝에 붙은 진행도 '(0/1)'
        private val IS_RECORD = Regex("您(.+?)使用(.+?)历时(\\d+)时(\\d+)分(\\d+)秒于(\\d{4}/\\d{1,2}/\\d{1,2})(\\d{1,2}:\\d{2}:\\d{2})驻足在(.+)")
        private val PURCHASE = Regex("[A-Za-z]?\\d*购买(.{2,20}?)\\?")
        private val PROGRESS = Regex("\\((\\d+/\\d+)\\)$")
        private val MAIL_VALIDITY = listOf(7, 10, 14, 15, 30, 60, 90, 180, 365)
        private val LATIN_HEAD = Regex("^[A-Za-z]{1,3}(?=[一-鿿])")
        private val LATIN_WORD_HEAD = Regex("^[A-Za-z][A-Za-z ._-]{3,}(?=[一-鿿])")
        private val BIG_DAYS = Regex("\\d{3,}[天日]")
        private val PRICE = Regex("(.+?)[¥￥](\\d+)")
        // 로고 앞에 붙은 장식이 '0.'·'O.'로 읽힌 것
        private val LOGO_JUNK = Regex("^[0-9A-Za-z][.,]")
    }
}
