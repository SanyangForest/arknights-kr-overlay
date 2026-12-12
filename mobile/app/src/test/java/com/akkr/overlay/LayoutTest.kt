package com.akkr.overlay

import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** 줄 합치기 (PC판 overlay/test_matcher.py 8번과 같은 입력: 좌표는 PC 녹화 화면 픽셀). */
class LayoutTest {
    private val m = Matcher(JdbcDict(File("src/main/assets/dict.db").absolutePath), MatcherParityTest.TEST_NICKNAME)

    private fun line(x0: Int, y0: Int, x1: Int, y1: Int, text: String) = OcrLine(text, x0.toFloat(), y0.toFloat(), x1.toFloat(), y1.toFloat())

    /** PC판 merge_lines와 같은 순서: 같은 줄 조각 잇기 → 줄 합치기. */
    private fun merge(screenW: Int, vararg lines: OcrLine): List<Block> {
        val blocks = mergeLines(joinRow(lines.toList(), m), screenW, m)
        println(blocks.map { it.text })
        return blocks
    }

    @Test
    fun keepsApart() {
        // 개수 '108' 아래 '1.2倍声望&龙门币'을 이으면 '1081.2배'
        assertTrue(merge(1600, line(356, 746, 408, 772, "108"), line(278, 799, 442, 826, "1.2倍声望&龙门币")).size == 2)
        // 아이콘+숫자 잡음 줄은 잇지 않음
        assertTrue(merge(1600, line(100, 100, 160, 130, "区835"), line(100, 140, 300, 170, "攻击速度")).size == 2)
    }

    @Test
    fun wrappedSentence() {
        val blocks = merge(1600, line(100, 100, 700, 130, "【阿戈尔】盟约每叠加10层，使自身及周围"), line(100, 140, 560, 170, "四格的干员攻击力+1%，持续30秒"))
        assertTrue(blocks.size == 1)
    }

    /** 같은 줄을 OCR이 둘로 쪼개 글자 0.7개만큼 겹친 상자 (녹화 app_20261205_1014/373) */
    @Test
    fun overlappingPiecesOfOneRow() {
        val blocks = merge(
            1280,
            line(24, 466, 315, 487, "<战斗中>部署时【阿戈尔】盟约每叠加20层，"),
            line(303, 468, 409, 486, "使自身及周围四"),
            line(24, 486, 228, 504, "格的干员攻击速度+1，持续30秒"),
        )
        assertTrue("문단 하나여야 함: ${blocks.map { it.text }}", blocks.size == 1)
    }

    /**
     * 문단 셋째 줄이 쪼개지고 오른쪽 조각이 1px 위 (녹화 app_20261205_1014/551): 왼쪽부터 이어 1040까지 한 문단,
     * 번역의 숫자도 화면 값.
     */
    @Test
    fun rightPieceOfMiddleRow() {
        val lines = arrayOf(
            line(273, 254, 451, 275, "所有干员生命值+48%（受层数影响）"),
            line(272, 276, 1010, 301, "<在场3名不同【坚守】干员>场上非【坚守】干员受到伤害时，所受伤害的40%由【坚"),
            line(274, 302, 390, 324, "守】干员平均承担"),
            line(389, 301, 1009, 325, "【坚守】干员受到伤害时，伤害来源受到1040点法术伤害（受层数影响，每0.2"),
            line(272, 325, 640, 349, "秒至多触发1次）和持续5秒的40%的脆弱效果"),
        )
        val blocks = merge(1280, *lines)
        assertTrue("문단 하나여야 함: ${blocks.map { it.text }}", blocks.size == 1 && "1040" in blocks[0].text)
        val ko = m.lookup(blocks[0].text)?.ko.orEmpty()
        println(ko)
        assertTrue("번역의 숫자: $ko", "1040" in ko && "?" !in ko)
        // 같은 줄 조각 잇기(joinRow)를 거치지 않고 줄 합치기만으로도 (PC판처럼 문단 안에서 오른쪽 조각을 이음)
        val direct = mergeLines(lines.toList(), 1280, m)
        assertTrue("줄 합치기만: ${direct.map { it.text }}", direct.size == 1 && "1040" in direct[0].text)
    }

    /**
     * 한 글자씩 그려지는 중인 스테이지 설명 (녹화 app_20261205_1014/56, PC판 test_matcher와 같은 입력): 덜 그려진 조각 때문에
     * 이은 문장 전체는 못 찾아도 찾히는 가장 긴 앞부분까지는 한 문단으로 남김 (예전에는 모든 줄을 낱낱이 되돌려 첫 줄만 남았음)
     */
    @Test
    fun keepsLongestKnownPrefix() {
        val blocks = merge(
            1280,
            line(962, 203, 1232, 224, "所以趁早出发吧。趁变成无趣的大人"), line(962, 226, 967, 247, "前"),
            line(1002, 226, 1003, 247, "，趁"), line(1034, 226, 1076, 247, "小仙女和魔"), line(1109, 226, 1128, 247, "法还在身边"),
            line(1163, 226, 1236, 247, "，趁目"), line(960, 245, 1009, 271, "之所及的"), line(1052, 245, 1128, 271, "整片天地都还属"),
            line(1159, 245, 1193, 271, "于你。"), line(960, 268, 1188, 292, "我方单位的技力恢复速度降低"),
            line(974, 289, 1089, 313, "“明晰梦域”>位于"), line(1111, 289, 1125, 313, "其上"), line(1179, 289, 1240, 313, "的干员获得"),
            line(962, 312, 1009, 336, "额外技力恢复"), line(1123, 312, 1127, 336, "，可以"), line(1170, 312, 1240, 336, "发起“梦境通讯”"),
            line(966, 334, 1085, 358, "“觉醒道标”>在周围生"), line(1212, 334, 1241, 358, "成“明晰梦"),
        )
        assertTrue("앞 문단: ${blocks.map { it.text.take(12) }}", "于你。" in blocks[0].text && m.lookup(blocks[0].text) != null)
    }

    /** 따로인 두 줄 아래 문단이 붙은 것 (녹화 app_20261205_1014/424, PC판 test_matcher와 같은 입력): 위 두 줄을 떼고 문단은 한 덩어리 */
    @Test
    fun dropsSeparateRowsAbove() {
        val blocks = merge(
            1280,
            line(285, 254, 753, 278, "携带装备的【维多利亚】干员伤害提升至125%（受层数影响）"),
            line(288, 280, 693, 301, "<每叠加25层>获得一件带有随机特殊效果的维式重锤"),
            line(287, 302, 999, 326, "<在场6名不同【维多利亚】干员>【维多利亚】干员每携带1件装备攻击力+40%携带进阶装"),
            line(286, 326, 388, 348, "备改为+80%"),
        )
        assertTrue("문단: ${blocks.map { it.text.take(14) }}",
            blocks.size == 3 && blocks[2].text.endsWith("备改为+80%") && m.lookup(blocks[2].text) != null)
    }

    /** 사전에 없는 넓은 줄 20개: 되돌릴 때 사전 찾기가 줄 수의 제곱으로 늘지 않음 (예전 190번, 12-12 검토). 낱낱이 20줄 */
    @Test
    fun unknownWideParagraphIsCheap() {
        val lines = (0 until 20).map { i ->
            line(100, 100 + 30 * i, 900, 124 + 30 * i, "这是字典里没有的第${i}行测试文字内容相当长一些" + if (i % 3 == 2) "。" else "")
        }
        val t0 = System.nanoTime()
        val blocks = merge(1280, *lines.toTypedArray())
        val ms = (System.nanoTime() - t0) / 1_000_000
        println("넓은 줄 20개: ${ms}ms")
        assertTrue("줄 ${blocks.size}", blocks.size == 20)
    }

    /** 위에서 아래로, 같은 줄은 왼쪽부터 (오른쪽 조각이 1px 위에 있어도) */
    @Test
    fun readingOrderRows() {
        val order = readingOrder(listOf(line(389, 301, 1009, 325, "B"), line(274, 302, 390, 324, "A"), line(272, 325, 640, 349, "C")))
        assertTrue(order.map { it.text } == listOf("A", "B", "C"))
    }
}
