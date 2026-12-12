package com.akkr.overlay

import android.graphics.RectF
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

/**
 * OCR 한 줄 (화면 픽셀 좌표). 좌표는 숫자로 들고 있다: 줄 합치기를 JVM 시험에서도 돌리려고
 * (시험용 android.jar의 RectF는 동작하지 않음). 화면 쪽 코드는 box(RectF)를 쓴다.
 */
data class OcrLine(val text: String, val left: Float, val top: Float, val right: Float, val bottom: Float) {
    constructor(text: String, r: RectF) : this(text, r.left, r.top, r.right, r.bottom)

    val box: RectF get() = RectF(left, top, right, bottom)
    val height: Float get() = bottom - top
    val centerX: Float get() = (left + right) / 2
    val centerY: Float get() = (top + bottom) / 2
}

/** 화면에 표시할 단위: 줄바꿈된 같은 문장은 여러 줄을 합친 것. noise: 아이콘+숫자 잡음 줄('区835')이라 위아래로 잇지 않음. */
class Block(private val first: OcrLine, val noise: Boolean = false) {
    var text = first.text
    private var left = first.left
    private var top = first.top
    private var right = first.right
    private var bottom = first.bottom
    val box: RectF get() = RectF(left, top, right, bottom)
    val boxLeft: Float get() = left
    val boxRight: Float get() = right
    val parts = mutableListOf(first)
    /** parts[i]를 같은 줄 조각으로 이었나 (앞부분만 다시 만들 때 같은 순서로 되풀이) */
    private val sameRow = mutableListOf(false)
    private val heights = mutableListOf(first.height)
    val lineH: Float get() = heights.sorted()[heights.size / 2]
    /** 줄 수 (같은 줄의 쪼개진 조각은 세지 않음, PC판 n_lines) */
    var lines = 1
        private set
    // 마지막 줄: 왼쪽·오른쪽 끝, 가운데, 글줄 높이 (같은 줄 조각을 이으면 오른쪽 끝만 늘어남, PC판 last_x1 등)
    var lastLeft = first.left
        private set
    var lastRight = first.right
        private set
    var lastCx = first.centerX
        private set
    var lastCy = first.centerY
        private set
    var lastLh = first.height
        private set

    /** 아랫줄을 잇는다. */
    fun add(line: OcrLine) {
        text += line.text
        left = min(left, line.left); top = min(top, line.top); right = max(right, line.right); bottom = max(bottom, line.bottom)
        parts += line
        sameRow += false
        heights += line.height
        lines++
        lastLeft = line.left; lastRight = line.right; lastCx = line.centerX; lastCy = line.centerY; lastLh = line.height
    }

    /** 마지막 줄을 OCR이 둘로 쪼갠 오른쪽 조각을 그 줄에 잇는다: 줄 수·글줄 높이·마지막 줄의 가운데는 그대로 (PC판과 같음). */
    fun addSameRow(line: OcrLine) {
        text += line.text
        right = max(right, line.right); bottom = max(bottom, line.bottom)
        lastRight = line.right
        parts += line
        sameRow += true
    }

    /** 앞의 k개 조각만 이은 모습 (이은 문장 전체를 사전에서 못 찾을 때 찾히는 앞부분까지만 남기려고). */
    fun prefix(k: Int): Block {
        val b = Block(first, noise)
        for (i in 1 until k) if (sameRow[i]) b.addSameRow(parts[i]) else b.add(parts[i])
        return b
    }
}

/**
 * ML Kit이 한 줄을 둘로 나눠 읽은 것(스토리 내레이션 등)을 다시 잇는다 (PC판 _join_same_line과 같은 일):
 *  - 높이가 비슷하고 세로로 대부분 겹치며, 앞 조각 끝과 뒤 조각 시작이 거의 붙어 있으면 한 줄.
 *  - 그보다 떨어지거나 글자 한 개만큼까지 겹쳐도(OCR 상자가 옆 상자와 겹침), 이은 문장이 사전 앞부분이면 한 줄
 *    (PC판: 위수 협의 설명 첫 줄 '…20层，' + '使自身及周围四'이 글자 0.7개 겹쳐 잇지 못하고 문단 전체가 번역 없이 남았음).
 */
fun joinRow(lines: List<OcrLine>, m: Matcher): List<OcrLine> {
    val rest = lines.sortedBy { it.left }.toMutableList()
    val out = mutableListOf<OcrLine>()
    while (rest.isNotEmpty()) {
        var cur = rest.removeAt(0)
        while (true) {
            val h = cur.height
            // 큰 숫자 줄과 한자 줄은 잇지 않는다 (홈의 이성 '496'과 단말기 로고 '终')
            val number = cur.text.length >= 2 && cur.text.all { it.isDigit() }
            val i = rest.indexOfFirst { b ->
                if (number && Text.hasHan(b.text)) return@indexOfFirst false
                // 숫자와 숫자가 맞닿으면 두 수가 한 수로 붙음: 사전 문장의 정확한 앞부분일 때만 (PC판 _join_same_line)
                if (digitsTouch(cur.text, b.text) && !m.canContinue(cur.text + b.text, fuzzy = false)) return@indexOfFirst false
                val bh = b.height
                val lo = min(h, bh)
                val overlap = min(cur.bottom, b.bottom) - max(cur.top, b.top)
                val gap = b.left - cur.right
                (max(h, bh) <= lo * 1.4f && overlap >= lo * 0.6f && gap >= -lo * 0.3f && gap <= lo * 0.8f) ||
                    // PC판 조건: 숫자만 있는 조각(알림 개수)은 옆 문구에 붙이지 않고, 이은 문장이 사전 앞부분일 때만
                    (Text.hasHan(cur.text) && overlap > 0.5f * lo && gap >= -bh && gap < bh * 2 && m.canContinue(cur.text + b.text))
            }
            if (i < 0) break
            val b = rest.removeAt(i)
            cur = OcrLine(cur.text + b.text, min(cur.left, b.left), min(cur.top, b.top), max(cur.right, b.right), max(cur.bottom, b.bottom))
        }
        out += cur
    }
    return out
}

/**
 * 위에서 아래로, 같은 줄(가운데 높이가 글자 반 높이 안)끼리는 왼쪽부터 (PC판 _reading_order).
 * 윗변만으로 줄 세우면 같은 줄의 오른쪽 조각이 1px 위에 있다고 먼저 처리돼, 왼쪽 조각이 붙기 전에 문단에서 떨어져 나갔음.
 */
fun readingOrder(lines: List<OcrLine>): List<OcrLine> {
    val out = ArrayList<OcrLine>()
    var row = ArrayList<OcrLine>()
    var rowCy = 0f
    for (b in lines.sortedWith(compareBy({ it.top }, { it.left }))) {
        val cy = b.centerY
        if (row.isNotEmpty() && abs(cy - rowCy) > 0.5f * min(b.height, row[0].height)) {
            out += row.sortedBy { it.left }
            row = ArrayList()
        }
        if (row.isEmpty()) rowCy = cy
        row += b
    }
    return out + row.sortedBy { it.left }
}

/**
 * 줄바꿈된 같은 문장을 하나로 합친다 (PC판 overlay/layout.py의 merge_lines를 옮긴 것). lines는 joinRow를 거친 줄.
 *
 * 바로 아래 줄이고 왼쪽 정렬(또는 가운데 정렬)이며 글자 높이가 비슷할 때,
 *  - 윗줄이 넓거나(대사창), 이은 문장이 사전 문장의 앞부분이면 합친다.
 *  - 각각 사전에 그대로 있는 두 줄은 이은 문장이 사전 문장의 '정확한' 앞부분일 때만 합친다.
 * 여러 줄 문단의 마지막 줄과 같은 높이에 있는 오른쪽 조각(OCR이 그 줄을 둘로 쪼갬)은 이은 문장이 사전 앞부분이면 그 줄에 잇는다
 * (한 줄짜리는 joinRow가 이미 봄. 문단 중간 줄 조각은 그 줄만으로는 사전 앞부분이 아니라 못 이었음).
 * 한자가 없는 줄·아이콘+숫자 잡음 줄은 위아래 어느 쪽으로도 잇지 않고, 숫자와 숫자가 맞닿는 합침은
 * 이은 문장이 사전 문장의 '정확한' 앞부분일 때만 (PC판과 같음: 개수 '108' 아래 '1.2倍声望&龙门币'를 이어 '1081.2배'가 나왔음).
 * 합친 문장을 사전에서 못 찾으면 찾을 수 있는 가장 긴 앞부분까지만 잇고, 남은 줄은 다시 합쳐 본다 (PC판과 같음).
 */
fun mergeLines(lines: List<OcrLine>, screenW: Int, m: Matcher): List<Block> {
    val merged = mutableListOf<Block>()
    for (b in readingOrder(lines)) {
        val lh = b.height
        val cy = b.centerY
        val bNoise = m.isNoiseLine(b.text)
        var joined = false
        for (u in merged) {
            if (!Text.hasHan(b.text) || !Text.hasHan(u.text) || bNoise || u.noise) continue
            if (digitsTouch(u.text, b.text) && !m.canContinue(u.text + b.text, fuzzy = false)) continue
            val lastLh = u.lastLh
            val ratio = lh / max(lastLh, 1f)
            val dy = cy - u.lastCy
            val unit = min(lh, lastLh)
            // 여러 줄 문단의 마지막 줄을 OCR이 둘로 쪼갠 오른쪽 조각 (PC판과 같음)
            val gap = b.left - u.lastRight
            if (u.lines > 1 && abs(dy) < 0.5f * unit && gap >= -unit && gap < unit * 2 && ratio > 0.7f && ratio < 1.45f &&
                m.canContinue(u.text + b.text)
            ) {
                u.addSameRow(b)
                joined = true
                break
            }
            if (dy < 0.6f * unit || dy > 2.2f * max(lh, lastLh)) continue
            val leftAligned = abs(u.boxLeft - b.left) < unit * 0.8f
            val centered = abs(u.lastCx - b.centerX) < unit * 2
            if (!leftAligned && !centered && b.text.length > 3) continue
            val text = u.text + b.text
            val exactKnown = m.canContinue(text, fuzzy = false)
            var joinedKnown = exactKnown || m.canContinue(text)
            if (joinedKnown && !exactKnown && m.isEntry(u.text) && m.isEntry(b.text)) joinedKnown = false
            val shortTail = b.text.length <= 3 && b.centerX in u.boxLeft..u.boxRight && ratio in 0.6f..1.6f && exactKnown
            var wide = leftAligned && u.lastRight - u.lastLeft >= screenW * 0.3f && ratio in 0.7f..1.45f
            if (wide && !joinedKnown && m.isEntry(b.text)) wide = false
            if (wide || shortTail || (centered && ratio in 0.7f..1.45f && joinedKnown) ||
                (leftAligned && ratio in 0.6f..1.7f && joinedKnown)
            ) {
                u.add(b)
                joined = true
                break
            }
        }
        if (!joined) merged += Block(b, bNoise)
    }
    return merged.flatMap { settle(it, screenW, m) }
}

/**
 * 합친 문장을 사전에서 못 찾으면(스탯 표의 '生命上限 1888' 아래 '攻击'처럼 잘못 합친 것) 찾히는 가장 긴 앞부분까지만 잇고
 * 남은 줄은 다시 합쳐 본다. 예전에는 모든 줄을 낱낱이 되돌려, 맞게 이은 앞부분까지 잃었다
 * (PC판: 한 글자씩 그려지는 스테이지 설명이 덜 그려진 조각 때문에 통째로는 못 찾고 첫 줄만 남았음).
 */
private fun settle(u: Block, screenW: Int, m: Matcher): List<Block> {
    if (u.parts.size == 1 || m.lookup(u.text) != null) return listOf(u)
    // 남길 앞부분 후보: 가장 긴 PREFIX_LONGEST개와, 그보다 짧으면 문장 끝에서 끊긴 것만, 모두 PREFIX_TRIES개까지
    // (PC판 layout.py와 같음). 모든 앞부분을 찾아보고 남은 줄로 되풀이하면 사전에 없는 넓은 줄 20개에 찾기 190번이 들었다
    var tries = 0
    for (k in u.parts.size - 1 downTo 2) {
        val p = u.prefix(k)
        val end = p.text.trimEnd().lastOrNull()
        if (u.parts.size - 1 - k >= PREFIX_LONGEST && (end == null || end !in SENT_END)) continue
        if (m.lookup(p.text) != null) return listOf(p) + mergeLines(u.parts.drop(k), screenW, m)
        if (++tries >= PREFIX_TRIES) break
    }
    // 위에 따로인 줄이 붙었을 수 있다 (PC판 녹화 424): 위 줄 1~LEAD_MAX개를 떼고 남은 줄 전체가 찾히면 그것만 다시 합침.
    // 그래도 못 찾으면 낱낱이
    for (j in 1..minOf(LEAD_MAX, u.parts.size - 2)) {
        if (m.lookup(u.parts.drop(j).joinToString("") { it.text }) != null) {
            return u.parts.take(j).map { Block(it) } + mergeLines(u.parts.drop(j), screenW, m)
        }
    }
    return u.parts.map { Block(it) }
}

private const val SENT_END = "。！？!?…」』”；;"
private const val PREFIX_LONGEST = 8
private const val PREFIX_TRIES = 12
private const val LEAD_MAX = 3

/** a 끝과 b 앞이 둘 다 숫자인가 (이으면 '108' + '1.2倍' → '1081.2倍'처럼 다른 수가 됨, PC판 digits_touch). */
fun digitsTouch(a: String, b: String): Boolean {
    val x = a.trim()
    val y = b.trim()
    return x.isNotEmpty() && y.isNotEmpty() && x.last().isDigit() && y.first().isDigit()
}
