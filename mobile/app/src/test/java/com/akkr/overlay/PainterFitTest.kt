package com.akkr.overlay

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.max
import kotlin.math.min

/**
 * 번역문 글자 크기 고르기(FitRule.choose) 시험. 기기의 StaticLayout 대신 고정 폭 가짜 잣대를 쓴다:
 * 한글·한자 한 글자 = 크기 × 1.0, 영문·숫자 = × 0.55, 띄어쓰기 = × 0.3, 한 줄 높이 = 크기 × 1.2.
 * 같은 잣대로 예전 규칙(칸 높이 × 1.25 고정)을 옮긴 legacy와 견줘 전후 숫자를 남긴다.
 */
class PainterFitTest {

    private fun charW(c: Char) = when {
        c == ' ' -> 0.3f
        c.code < 128 -> 0.55f
        else -> 1f
    }

    private fun textW(s: String, size: Float) = s.sumOf { charW(it).toDouble() }.toFloat() * size

    /** PC판 fit.wrap처럼 띄어쓰기 단위로 줄바꿈하고, 한 낱말이 폭보다 길면 글자 단위로 자른다. */
    private fun wrap(text: String, size: Float, width: Float): List<String> {
        val lines = mutableListOf<String>()
        var cur = ""
        for (raw in text.split(' ')) {
            var word = raw
            val joined = if (cur.isEmpty()) word else "$cur $word"
            if (textW(joined, size) <= width) { cur = joined; continue }
            if (cur.isNotEmpty()) { lines += cur; cur = "" }
            while (textW(word, size) > width && word.length > 1) {
                var cut = word.length - 1
                while (cut > 1 && textW(word.substring(0, cut), size) > width) cut--
                lines += word.substring(0, cut)
                word = word.substring(cut)
            }
            cur = word
        }
        lines += cur
        return lines
    }

    private fun measure(text: String) = { size: Float, width: Float ->
        val lines = wrap(text, size, width)
        Measured(lines.size, lines.size * size * 1.2f, lines.maxOf { textW(it, size) })
    }

    private val lineHeight = { size: Float -> size * 1.2f }

    private fun choose(ko: String, zh: String, w: Float, h: Float, lineH: Float, roomW: Float, roomH: Float, scale: Float) =
        FitRule.choose(ko, zh, w, h, lineH, roomW, roomH, scale, measure(ko), lineHeight)

    /** 예전 Painter.fit (원문 칸 높이 × 1.25 고정)을 같은 잣대로: 고른 글자 크기만. */
    private fun legacySize(ko: String, w: Float, h: Float, lineH: Float, roomW: Float, roomH: Float, scale: Float): Float {
        val ms = measure(ko)
        val boxW = max(w, 12f)
        val wider = max(boxW, min(boxW * 1.6f, roomW - 4f))
        val boxH = h * 1.25f
        val tallH = max(boxH, roomH - 4f)
        val base = min(lineH * 0.85f, 80f) * scale
        val smallest = base * 0.5f
        val word = ko.length in 2..8 && ko.none { it.isWhitespace() }
        fun unbroken(l: Measured) = !word || l.lines == 1 || (l.lines == ko.length && ko.length <= 4)
        val near = generateSequence(base) { it * 0.95f }.takeWhile { it >= base * 0.85f }.toList()
        val small = generateSequence(base * 0.85f * 0.95f) { it * 0.9f }.takeWhile { it > smallest }.toList() + smallest
        for (group in listOf(near, small)) {
            for (s in group) for (bw in listOf(boxW, wider)) ms(s, bw).let { if (unbroken(it) && it.height <= boxH) return s }
            for (s in group) ms(s, wider).let { if (unbroken(it) && it.height <= tallH) return s }
        }
        return smallest
    }

    @Test
    fun labelKeepsRequestedSize() {
        // 한 줄 버튼 '确认' (칸 120×40), 바로 아래 4px에 다른 글자 (아래로 줄을 늘릴 자리가 없음)
        var prev = 0f
        val report = mutableListOf<String>()
        for (scale in listOf(1.0f, 1.3f, 1.5f)) {
            val c = choose("확인", "确认", 120f, 40f, 40f, 1000f, 44f, scale)
            val want = FitRule.baseSize(40f, 120f, false, scale)
            val old = legacySize("확인", 120f, 40f, 40f, 1000f, 44f, scale)
            report += "배율 $scale: 요청 %.1f → 예전 %.1f(%.0f%%) 지금 %.1f(%.0f%%)".format(want, old, old / want * 100, c.size, c.size / want * 100)
            assertTrue("배율 $scale: 글자 크기 ${c.size} < 요청 $want × 0.95", c.size >= want * 0.95f)
            assertTrue("배율 $scale: 배율을 키웠는데 작아짐 (${c.size} < $prev)", c.size >= prev)
            assertEquals(1, c.m.lines)
            prev = c.size
        }
        println(report.joinToString("\n"))
    }

    @Test
    fun multiLineWithNeighborBelowStaysNear() {
        // 두 줄 설명 (칸 300×84, 줄 높이 40), 바로 아래에 다른 글자: 원래 두 줄 높이 안이면 작은 크기로 떨어지지 않는다
        val ko = "가나다 라마바 사아자 차카타"
        for (scale in listOf(1.0f, 1.3f, 1.5f)) {
            val c = choose(ko, "这是两行的说明文字内容", 300f, 84f, 40f, 1000f, 88f, scale)
            val want = FitRule.baseSize(40f, 300f, false, scale)
            val old = legacySize(ko, 300f, 84f, 40f, 1000f, 88f, scale)
            println("두 줄 배율 $scale: 요청 %.1f → 예전 %.1f(%.0f%%) 지금 %.1f(%.0f%%), %d줄".format(
                want, old, old / want * 100, c.size, c.size / want * 100, c.m.lines))
            if (scale <= 1f) assertTrue("배율 $scale: ${c.size}가 small 쪽 (요청 $want)", c.size >= want * FitRule.NEAR)
            assertTrue("배율 $scale: 원래 줄 수(2)를 넘음 ${c.m.lines}", c.m.lines <= 2)
            // 크게 키워도 아래 이웃(88px)까지의 높이를 넘지 않는다 (예전에는 1.5배에서 15px 겹쳤음, 검토에서 찾음)
            assertTrue("배율 $scale: 높이 ${c.m.height}가 아래 이웃까지(88)를 넘음", c.m.height <= 88f * 1.05f)
            // 원래 줄 수 그대로면 원문 줄 높이의 가운데
            assertEquals((84f - c.m.height) / 2f, c.dy, 0.01f)
        }
    }

    @Test
    fun grownLabelCentersOnOriginalLine() {
        val c = choose("확인", "确认", 120f, 40f, 40f, 1000f, 44f, 1.5f)
        assertTrue("칸보다 높은 글이 위로 나가지 않음: ${c.dy}", c.dy < 0f)
        assertEquals((40f - c.m.height) / 2f, c.dy, 0.01f)
    }

    @Test
    fun shortLabelIsCentered() {
        // 칸보다 좁은 라벨: 칸 가운데
        val a = choose("확인", "确认", 200f, 40f, 40f, 1000f, 1000f, 1f)
        assertEquals((200f - a.m.width) / 2f, a.dx, 0.01f)
        assertTrue(a.dx > 0f)
        // 칸보다 조금(1.4배까지) 넓은 라벨: 양쪽으로 반씩 나감
        val b = choose("설정 저장하기", "保存设置", 160f, 40f, 40f, 1000f, 1000f, 1f)
        assertEquals(1, b.m.lines)
        assertTrue("넓은 라벨: ${b.m.width}", b.m.width > 160f && b.m.width <= 160f * FitRule.CENTER_W)
        assertEquals((160f - b.m.width) / 2f, b.dx, 0.01f)
        // 원문이 긴 글(9자 이상)이나 여러 줄은 왼쪽 정렬 그대로
        val c = choose("긴 설명", "这是一个很长的说明文字", 400f, 40f, 40f, 1000f, 1000f, 1f)
        assertEquals(0f, c.dx, 0f)
        val d = choose("가나다 라마바 사아자 차카타", "说明", 150f, 84f, 40f, 160f, 1000f, 1f)
        assertTrue(d.m.lines > 1)
        assertEquals(0f, d.dx, 0f)
    }
}
