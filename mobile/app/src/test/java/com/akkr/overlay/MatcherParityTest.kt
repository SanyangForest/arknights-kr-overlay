package com.akkr.overlay

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.sql.Connection
import java.sql.DriverManager

/**
 * PC에서 같은 dict.db를 JDBC로 읽는 사전 (기기에서는 DictStore가 안드로이드 SQLite로 읽음).
 * 안드로이드 rawQuery처럼 ? 인자를 모두 글자로 넘긴다 (정수 비교를 ?로 넘기면 기기에서만 틀리는 것을 여기서도 잡게).
 */
class JdbcDict(path: String) : Dict {
    private val c: Connection = DriverManager.getConnection("jdbc:sqlite:$path")
    private fun upper(p: String) = p + '￿'

    private fun <T> query(sql: String, vararg args: Any, row: (java.sql.ResultSet) -> T): List<T> =
        c.prepareStatement(sql).use { st ->
            args.forEachIndexed { i, a -> st.setString(i + 1, a.toString()) }
            st.executeQuery().use { rs -> buildList { while (rs.next()) add(row(rs)) } }
        }

    override fun exact(key: String) = query("SELECT ko FROM entries WHERE key=?", key) { it.getString(1) }.firstOrNull()
    override fun firstWithPrefix(prefix: String) =
        query("SELECT key, ko FROM entries WHERE key>=? AND key<? ORDER BY key LIMIT 1", prefix, upper(prefix)) {
            it.getString(1) to it.getString(2)
        }.firstOrNull()
    override fun skelExact(key: String) = query("SELECT zh, ko FROM skel WHERE key=?", key) { it.getString(1) to it.getString(2) }.firstOrNull()
    override fun skelFirstWithPrefix(prefix: String) =
        query("SELECT key, zh, ko FROM skel WHERE key>=? AND key<? ORDER BY key LIMIT 1", prefix, upper(prefix)) {
            Triple(it.getString(1), it.getString(2), it.getString(3))
        }.firstOrNull()
    override fun bucket(head: String, minLen: Int, maxLen: Int, limit: Int) =
        query("SELECT key, ko FROM entries WHERE key>=? AND key<? AND length(key) BETWEEN $minLen AND $maxLen ORDER BY key LIMIT $limit", head, upper(head)) {
            it.getString(1) to it.getString(2)
        }
    override fun skelBucket(head: String, minLen: Int, maxLen: Int, limit: Int) =
        query("SELECT key, zh, ko FROM skel WHERE key>=? AND key<? AND length(key) BETWEEN $minLen AND $maxLen ORDER BY key LIMIT $limit", head, upper(head)) {
            Triple(it.getString(1), it.getString(2), it.getString(3))
        }
    override fun prefixKeys(head: String, minLen: Int, limit: Int) =
        query("SELECT key FROM (SELECT key FROM entries WHERE key>=? AND key<? ORDER BY key LIMIT $limit) WHERE length(key) >= $minLen", head, upper(head)) {
            it.getString(1)
        }
    override fun skelPrefixKeys(head: String, minLen: Int, limit: Int) =
        query("SELECT key FROM (SELECT key FROM skel WHERE key>=? AND key<? ORDER BY key LIMIT $limit) WHERE length(key) >= $minLen", head, upper(head)) {
            it.getString(1)
        }
    private val skelKeyList by lazy { query("SELECT key FROM skel ORDER BY key") { it.getString(1) } }
    override fun skelKeys() = skelKeyList
    override fun skelLine(key: String) = query("SELECT zh, ko FROM skel_line WHERE key=?", key) { it.getString(1) to it.getString(2) }.firstOrNull()
    override fun skelLineBucket(head: String, limit: Int) =
        query("SELECT key, zh, ko FROM skel_line WHERE key>=? AND key<? ORDER BY key LIMIT $limit", head, upper(head)) {
            Triple(it.getString(1), it.getString(2), it.getString(3))
        }
    override fun isTitle(key: String) = query("SELECT 1 FROM titles WHERE key=?", key) { it.getInt(1) }.isNotEmpty()
    override fun containing(q: String, limit: Int) =
        query("SELECT key, ko FROM entries WHERE instr(key, ?) > 0 LIMIT $limit", q) { it.getString(1) to it.getString(2) }
    override fun suffixBucket(tail: String, minLen: Int, maxLen: Int, limit: Int): List<Pair<String, String>> {
        val r = tail.reversed()
        return query(
            "SELECT r.key, e.ko FROM rev r JOIN entries e ON e.key = r.key WHERE r.rkey>=? AND r.rkey<? AND length(r.key) BETWEEN $minLen AND $maxLen LIMIT $limit",
            r, upper(r),
        ) { it.getString(1) to it.getString(2) }
    }
    override fun meta(k: String) = query("SELECT v FROM meta WHERE k=?", k) { it.getString(1) }.firstOrNull()
    override fun alias(ocr: String) = query(DictStore.ALIAS_SQL, ocr) { it.getString(1) }.firstOrNull()
    override fun levels(key: String) = query("SELECT sets FROM levels WHERE key=?", key) { it.getString(1) }.firstOrNull()
    override fun skelMulti(key: String) = query("SELECT 1 FROM skel_multi WHERE key=?", key) { it.getInt(1) }.isNotEmpty()
    override fun prefixAmbiguous(prefix: String) =
        query("SELECT count(*) FROM (SELECT 1 FROM entries WHERE key>=? AND key<? LIMIT 2)", prefix, upper(prefix)) { it.getInt(1) }.first() >= 2
    override fun skelPrefixAmbiguous(prefix: String) =
        query("SELECT count(*) FROM (SELECT 1 FROM skel WHERE key>=? AND key<? LIMIT 2)", prefix, upper(prefix)) { it.getInt(1) }.first() >= 2
}

/**
 * 휴대폰판 Matcher가 PC판과 같은 번역을 내는지: 녹화에서 실제로 읽힌 OCR 문구(cases.tsv, PC판 결과 포함)로 비교.
 * cases.tsv는 mobile/make_cases.py가 지금 PC판 Matcher로 다시 만든다 (PC판 규칙을 고친 뒤 돌릴 것).
 *
 * 핵심 규칙(PC판이 못 찾음, 또는 아래 core 방식으로 찾음)의 결과는 모두 같아야 한다. 일부러 다른 것은
 * parity_known.tsv(원문 \t 까닭)에 적어 둔다. 거기 없는 차이가 생기거나, 적어 둔 줄이 더는 다르지 않으면 실패.
 * 그 밖의 방식(segment·split·title·template·edge 등)은 번역 문구만 다를 수 있어 세기만 한다.
 */
class MatcherParityTest {
    @Test
    fun sameAsPc() {
        val db = File("src/main/assets/dict.db")
        // cases.tsv의 박사 이름 대사는 실제 이름 대신 TESTDOC으로 적어 둔다 (공개 저장소에 이름이 남지 않게)
        val m = Matcher(JdbcDict(db.absolutePath), TEST_NICKNAME)
        val core = setOf("exact", "prefix", "number", "confuse", "fuzzy", "fuzzy_number", "fuzzy_prefix", "icon", "alias", "rule", "logo")
        val known = resource("parity_known.tsv").filter { it.isNotBlank() && !it.startsWith("# ") }.associate { line ->
            val cols = line.split('\t')
            assertTrue("parity_known.tsv: 까닭이 없는 줄: $line", cols.size >= 2 && cols[1].isNotBlank())
            cols[0] to cols[1]
        }
        var same = 0; var coreTotal = 0; var coreSame = 0; var total = 0
        val diffs = mutableListOf<String>()
        val unexpected = mutableListOf<String>()
        val stale = known.keys.toMutableSet()
        for (line in resource("cases.tsv")) {
            val (text, how, ko) = line.split('\t').let { Triple(it[0], it.getOrElse(1) { "" }, it.getOrElse(2) { "" }) }
            val got = m.lookup(text)?.let { "${it.how}\t${it.ko.replace('\n', ' ')}" } ?: "\t"
            total++
            val ok = got.substringAfter('\t') == ko
            if (ok) same++
            // 핵심 밖 방식의 차이도 검토용으로 적는다 (시험은 실패하지 않음)
            if (!ok && how.isNotEmpty() && how !in core) diffs += "other\t$how\t$text\tPC=$ko\tPHONE=${got.replace("\t", " ").trim()}"
            if (how.isEmpty() || how in core) {
                coreTotal++
                if (ok) coreSame++
                else {
                    val row = "$how\t$text\tPC=$ko\tPHONE=${got.replace("\t", " ").trim()}"
                    if (stale.remove(text)) diffs += "known\t$row" else { diffs += "NEW\t$row"; unexpected += row }
                }
            }
        }
        File("build/parity_diffs.tsv").writeText(diffs.joinToString("\n"))
        println("전체 $same/$total 같음, 핵심 규칙 $coreSame/$coreTotal 같음, 알려진 차이 ${known.size - stale.size}개 (다른 것: build/parity_diffs.tsv)")
        assertTrue("parity_known.tsv에 없는 핵심 규칙 차이 ${unexpected.size}개:\n" + unexpected.joinToString("\n"), unexpected.isEmpty())
        assertTrue("parity_known.tsv에 있지만 이제 PC판과 같은 줄 (지울 것): $stale", stale.isEmpty())
    }

    private fun resource(name: String): List<String> =
        javaClass.classLoader!!.getResourceAsStream(name)!!.bufferedReader().readLines()

    /**
     * 공개 사전에서 박사 이름(meta nickname)을 뺀 뒤: 이름을 모르면 그 자리를 '박사'로.
     * 예전에는 빈 이름을 그대로 넣어 'Dr., 나는 여기 있어.'처럼 나왔다.
     */
    @Test
    fun nicknameFallback() {
        val base = JdbcDict(File("src/main/assets/dict.db").absolutePath)
        // meta nickname이 빈 사전 (공개 사전과 같음)
        val noName = object : Dict by base {
            override fun meta(k: String) = if (k == "nickname") null else base.meta(k)
        }
        val m = Matcher(noName)
        val dr = m.lookup("Dr.{@nickname}，我在。")?.ko
        println("이름 없음: $dr")
        assertEquals("박사, 나는 여기 있어.", dr)
        // 한섭 대사는 대개 '{@nickname} 박사': '박사 박사'가 되지 않게
        val (zh, ko) = titled(base)
        val got = m.lookup(zh)?.ko.orEmpty()
        println("이름 없음: ${ko.take(40)} → ${got.take(40)}")
        assertTrue("{@nickname}이 남음: $got", "{@nickname}" !in got && "Dr., " !in got && "박사 박사" !in got)
        assertTrue("박사가 빠짐: $got", "박사" in got)
        // 옛 사전에 meta nickname(만든 사람의 이름)이 남아 있어도 쓰지 않는다 (다른 사람 폰에 그 이름이 찍히지 않게)
        assertEquals("박사, 나는 여기 있어.", Matcher(base).lookup("Dr.{@nickname}，我在。")?.ko)
        // 앱 화면에서 이름을 넣었으면 그 이름으로 찾고 넣는다
        val named = Matcher(noName, TEST_NICKNAME).lookup("Dr.$TEST_NICKNAME，我在。")?.ko
        assertEquals("Dr.$TEST_NICKNAME, 나는 여기 있어.", named)
        // 이름 없이 실제 이름이 든 대사를 읽으면 번역을 못 하거나(null) '박사'로 나와야 한다 (빈 'Dr., '는 안 됨)
        val other = Matcher(noName).lookup("Dr.$TEST_NICKNAME，我在。")?.ko
        println("이름 없음, 다른 이름 대사: $other")
        assertTrue("빈 이름이 들어감: $other", other == null || ("Dr., " !in other && "{@nickname}" !in other))
    }

    /** 번역이 '{@nickname} 박사'로 시작하는 사전 문장 하나 (zh, ko). */
    private fun titled(d: JdbcDict): Pair<String, String> {
        val c = DriverManager.getConnection("jdbc:sqlite:" + File("src/main/assets/dict.db").absolutePath)
        return c.use {
            it.createStatement().use { st ->
                st.executeQuery("SELECT key, ko FROM entries WHERE ko LIKE '{@nickname} 박사%' AND key LIKE '%{@nickname}%' ORDER BY length(key) LIMIT 1").use { rs ->
                    rs.next()
                    rs.getString(1) to rs.getString(2)
                }
            }
        }.also { (zh, _) -> assertTrue(d.exact(zh) != null) }
    }

    companion object {
        const val TEST_NICKNAME = "TESTDOC"
    }

    /** 폰(ML Kit)에서 실제로 읽힌 문구들 (2026-10-31 폰 점검 기록) */
    @Test
    fun phoneReadings() {
        val m = Matcher(JdbcDict(File("src/main/assets/dict.db").absolutePath))
        val cases = listOf(
            "理智/210" to "이성/210",
            "感謝庆典" to null, "特別招募" to null, "0.视相博物館演化" to null,
            "新人向调组合包¥18" to null, "寻访现已开放、特定干员出率上升" to null,
            "师鐵完成" to null, "集戌战略" to null, "终" to "단말기", "建" to null, "好友档案" to "친구 · 파일",
            "你怎么又睡養了?起来起来,陪我去买点东西,快" to null,
            "《慈悲灯塔》14-23良夜将死幕间" to "<자비의 등대> 14-23 고요한 밤의 죽음 브릿지",
            "155古堡笔记MAX" to "155 고성의 노트 MAX", "进入主题》》" to null, "深蓝记录录仪" to null, "採素者的银凇止境," to null,
            "公开招募干员寻访采购中心" to null,
            "《冻土与火种》网页活动奖励发放" to null, "2026「感谢庆典」直播奖励" to "2026 「감사 축제」 방송 보상",
            "发电站1" to "발전소", "宿舍M0" to "숙소",
            "|2026「感谢庆典」直播奖励" to "2026 「감사 축제」 방송 보상", "|2026-10-26 25日后过期15000" to null,
            "利余10" to "남은 10", "聚台剂" to "중합제",
            "利余可放置角包:3" to "배치 가능 인원: 3",
            "乍战正常运行中" to "대리 작전 지휘 정상 진행 중",
            "快婕編队" to "빠른 편성", "凛御報灰" to "실버애쉬 더 레인프로스트", "赤刀明霄陈" to "첸 더 던스트릭", "第一蝙队" to "제1편성",
        )
        val misses = mutableListOf<String>()
        for ((text, want) in cases) {
            val got = m.lookup(text)
            println("$text → ${got?.how} ${got?.ko}")
            if (got == null || (want != null && got.ko != want)) misses += text
        }
        assertTrue("번역 못 한 것: $misses", misses.isEmpty())
        // PC판처럼 추측하지 않는 것: 덩어리 번역은 숫자 옆 한 글자('其')를 버리고 나머지만 번역하지 않는다 (2026-12 PC판 규칙 이식)
        for (text in listOf("其12废都安保派驻")) {
            val got = m.lookup(text)
            println("$text → ${got?.how} ${got?.ko}")
            assertTrue("$text: 번역하지 않아야 함 (${got?.ko})", got == null)
        }
    }

    /** 채용 결과 '직군 + 이름' (2026-11-15 PC 공개모집 시험에서 읽힌 것) */
    @Test
    fun className() {
        val m = Matcher(JdbcDict(File("src/main/assets/dict.db").absolutePath))
        val cases = listOf(
            "先锋之芬" to "뱅가드 팽", "先锋芬" to "뱅가드 팽", "洗锋芬" to "뱅가드 팽", "木师杜林" to "캐스터 두린",
            "特种A砾" to "스페셜리스트 그라벨", "辅助图梓兰" to "서포터 오키드", "近卫泡普泉" to "가드 포푸카",
            "近卫干员" to "가드 오퍼레이터",
        )
        val wrong = cases.mapNotNull { (text, want) ->
            val got = m.lookup(text)?.ko
            println("$text → $got")
            if (got != want) "$text=$got" else null
        }
        // 이름이 오퍼레이터가 아니면 직군 규칙을 쓰지 않음 ('医疗炎'의 炎은 세력, '先锋中'의 中은 '보통')
        for (text in listOf("医疗炎", "先锋中")) {
            val got = m.lookup(text)
            println("$text → ${got?.how} ${got?.ko}")
            if (got?.how == "rule") assertTrue("$text: 직군 규칙이 걸림 (${got.ko})", false)
        }
        assertTrue("틀림: $wrong", wrong.isEmpty())
    }

    /** 숫자 채우기 (2026-11-01 PC 점검: 이벤트 종료 시각, 화면에만 있는 단위, 잘린 설명문 변수, 비슷한 문장의 다른 날짜) */
    @Test
    fun numberFill() {
        val m = Matcher(JdbcDict(File("src/main/assets/dict.db").absolutePath))
        val cases = listOf(
            "作战结束时间2026/11/2203:59" to "작전 종료 시간 2026/11/22 03:59",
            "1天后解锁" to "1일 후 개방",  // PC판과 같음: 비슷한 숫자 틀 '{0}后解锁' + 화면의 단위
            "攻击造成法术伤害；遂成法术伤害时附带11%的灼燃损伤；停止攻击。" to "공격 시 마법 대미지를 입힘; 마법 대미지를 입힐 때 11%의 소각 손상을 추가로 줌",
            "被同波次的多个“簇火”命中时，后续“簇火”" to "같은 파동의 '떨기불' 여러 개에 맞으면 이후 '떨기불'의 대미지가 ?로 감소",
        )
        val wrong = cases.mapNotNull { (text, want) -> m.lookup(text)?.ko.takeIf { it != want }?.let { "$text → $it" } ?: if (m.lookup(text) == null) "$text → null" else null }
        assertTrue("다르게 나온 것: $wrong", wrong.isEmpty())
        // 스킬 설명: '%'를 '96'으로 읽어도 레벨 수치로 채움 (태블릿 2026-11-04, 안젤리나 더 멜로우 위시 3스킬)
        val skill = m.lookup("立刻起飞,攻击力+3096,获得65%的对空庇护,攻击范围扩大,且周围8格视作予愿")?.ko.orEmpty()
        assertTrue("스킬 수치: $skill", skill.startsWith("즉시 이륙, 공격력 +30%, 65%의 대공 가호 획득") && "380%" in skill)
        // 재능: 앞부분만 보이면 잠재 단계마다 다른 뒤 숫자는 '?' (탈룰라 제2재능)
        val talent = m.lookup("在场时，全场敌人灼燃损伤爆发后5秒内，于可")?.ko.orEmpty()
        assertTrue("재능 수치: $talent", "5초 동안" in talent && "?" in talent)
        // OCR이 날짜를 뭉개 읽은 것은 비슷한 문장의 다른 날짜(2023/01/07)를 보여 주지 않는다
        val garbled = m.lookup("战结束时间：2026/11/22:0359")?.ko.orEmpty()
        assertTrue("다른 날짜가 나옴: $garbled", "2023" !in garbled)
    }

    /**
     * PC판 overlay/test_matcher.py의 사전 찾기 검사를 폰 Matcher로 (2026-12 PC판 규칙 이식).
     * 번역 문구 전체가 아니라 PC판 시험과 같은 조건(숫자·낱말이 있고 없음)으로 본다.
     */
    @Test
    fun pcRules() {
        val m = Matcher(JdbcDict(File("src/main/assets/dict.db").absolutePath), TEST_NICKNAME)
        val fails = mutableListOf<String>()
        fun check(text: String, why: String, ok: (Matcher.Hit?, String) -> Boolean) {
            val hit = m.lookup(text)
            val ko = hit?.ko.orEmpty()
            println("$text → ${hit?.how} $ko")
            if (!ok(hit, ko)) fails += "$why: $text → ${hit?.how} $ko"
        }
        // '%'를 '9'로 읽은 숫자 고치기는 사전 틀의 같은 자리가 '%'일 때만
        check("攻击力+39%，攻击速度+40", "'+39%'는 그대로") { _, ko -> "+39%" in ko && "+3%" !in ko }
        check("【叙拉古】干员部署后攻击速度+59，持续49秒（受层数影响）", "공격 속도 '+59'는 %가 아님") { _, ko -> "+59" in ko && "+5%" !in ko }
        check("攻击力+399，攻击速度+40", "'+399'(틀 자리가 %)는 '+39%'") { _, ko -> "+39%" in ko && "+40" in ko }
        check("攻击力+259", "'+259'는 '+25%'") { _, ko -> "+25%" in ko }
        for (text in listOf("效果：攻击力+259", "特性：攻击力+259")) check(text, "라벨이 붙어도 '+25%'") { _, ko -> "+25%" in ko && "+259" !in ko }
        // 숫자 틀이 통째로 맞으면 같은 수치로 시작하는 긴 설명문보다 그쪽
        check("攻击力+50%", "'공격력 +50%'만") { _, ko -> ko == "공격력 +50%" }
        // 숫자 지키기 (라벨+문장 나눠 찾기, 앞 두 글자 떼기에서 숫자가 사라졌음)
        for ((text, num) in listOf("获得1资金" to "1", "等级16本局信息" to "16", "招募6个重装干员" to "6")) {
            check(text, "숫자 $num") { hit, ko -> hit != null && num in ko }
        }
        check("作战结束时间，2026/11/2203:59", "종료 시간") { _, ko -> "03:59" in ko && "2026/11/22" in ko }
        // 실제로 쓰이는 낱말을 다른 이름으로 고치지 않음, 부정 글자
        check("特定干员", "'特定干员' ≠ 스페셜리스트") { _, ko -> "스페셜리스트" !in ko }
        check("<获得时>", "'<获得时>' ≠ 획득 시간") { _, ko -> "획득 시간" !in ko }
        check("是那样的。", "'是那样的。' ≠ '그런 게 아니라'") { _, ko -> "아니라" !in ko }
        check("特种干员", "완전 일치") { _, ko -> ko == "스페셜리스트" }
        check("从林症结", "한 글자 오독 교정은 유지") { hit, _ -> hit?.zh == "丛林症结" }
        // '(( 더미 텍스트 ))' 번역은 쓰지 않음
        for (text in listOf("3天后刷新", "希望上限+3")) check(text, "더미 텍스트가 아님") { hit, ko -> hit != null && "더미" !in ko }
        check("视想博物馆", "폴리비전 박물관") { _, ko -> ko == "폴리비전 박물관" }
        check("乌尔比", "잘린 이름") { _, ko -> ko == "울피아누스" }
        check("理想城", "이상적인 도시") { _, ko -> ko == "이상적인 도시" }
        check("<第三段>", "번역 안 함") { hit, _ -> hit == null }
        check("技能开启时普通攻击会造成法不伤害", "'术'을 '不'로 읽은 오타는 부정 글자로 보지 않음") { _, ko -> "마법 대미지" in ko }
        check("确认准备吗？当前尚有未使用的指令，确认不使用指令进入战斗吗？本局不再提", "뒤에 붙은 다음 줄의 '不'은 세지 않음") { _, ko -> ko.startsWith("준비를 확정") }
        check("<战斗中>【伊比利亚】每叠加2层，本干员攻击力+1", "줄 끝에서 잘린 '+1'은 '+1%'") { _, ko -> "+1%" in ko }
        check("<战斗中>部署时【阿戈尔】盟约每叠加20", "뒤가 다른 틀의 숫자를 보이지 않음") { _, ko -> "10회" !in ko }
        check("攻击力+45%，停止攻击并专心", "숫자 한가운데를 자르지 않음") { _, ko -> "+45 " !in ko }
        check("手动触发022秒", "앞자리 0") { _, ko -> "22초" in ko }
        check("予愿安洁莉娜攻击628", "스탯 줄이 다른 설명문으로 가지 않음") { _, ko -> "대미지" !in ko && "628" in ko }
        // 숫자는 순서가 아니라 값·앞뒤 글자로 짝지음 (PC판 _align_numbers, _renumber)
        check("携带者每次造成伤害时，额外造成2次相当于自身攻击力30%的法术伤害", "값으로 짝짓기") { _, ko -> "30%에 해당" in ko && "2회" in ko }
        check("携带者每次造成伤害时，额外造成1次相当于自身攻击力2", "줄 끝에서 잘린 '2'는 값으로 쓰지 않음") { _, ko ->
            "1회" in ko && "2회" !in ko && "공격력의 2" !in ko
        }
        check("首次受到伤害后获得隐匿，持续1", "잘린 '持续1'을 '1초'로 단정하지 않음") { _, ko -> "1초" !in ko }
        check("<战斗中>每次开启技能时使已激活的【迅捷】【灵巧】层数+（每回合至多叠加4层）", "4는 최대 중첩 자리") { _, ko -> "최대 4" in ko && "+4" !in ko }
        check("2026/11/07 03:59剩余10天", "붙은 날짜·시각을 한 숫자로 보지 않음") { _, ko -> "2026/11/07 03:59" in ko && "10일" in ko }
        check("【沙洲梦魔】被动效果：获得3名【萨尔贡】干员后使当前调查看度中心升级消耗资金-3（当前进度0/3），调度中心每个等级至多生效1次",
            "'{@tag}' 자리에 숫자를 넣지 않음") { _, ko -> "-30" !in ko && "-3" in ko && "최대 1회" in ko }
        // 꼬리 줄 판정: 비슷하기만 한 다른 문장의 꼬리로 보지 않음
        val full = "【阿戈尔】盟约每叠加10层，使自身及周围四格的干员攻击力+1%，持续30秒"
        if (m.isTailOf("格的干员攻击速度+1，持续30秒", full)) fails += "isTailOf: 攻击速度 줄은 攻击力 문장의 꼬리가 아님"
        if (!m.isTailOf("格的干员攻击力+1%，持续30秒", full)) fails += "isTailOf: 같은 문장의 꼬리"
        if (!m.isTailOf("格的千员攻击力+1%，持续30秒", full)) fails += "isTailOf: 한 글자 OCR 오타 꼬리 (千/干)"
        // 숫자 자리 짝짓기에 쓰는 difflib 이식 (Python difflib.SequenceMatcher(None, a, b, autojunk=False)와 같은 결과)
        val blocks = Text.matchingBlocks("abxcd\u0000ef", "abcd\u0000xef")
        if (blocks != listOf(Triple(0, 0, 2), Triple(3, 2, 3), Triple(6, 6, 2))) fails += "matchingBlocks: $blocks"
        assertTrue("PC판 검사와 다름:\n" + fails.joinToString("\n"), fails.isEmpty())
    }
}
