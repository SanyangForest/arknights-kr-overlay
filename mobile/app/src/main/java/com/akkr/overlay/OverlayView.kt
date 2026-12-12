package com.akkr.overlay

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import android.text.StaticLayout
import android.text.TextPaint
import android.text.TextUtils
import android.view.View
import kotlin.math.max
import kotlin.math.min

/**
 * 화면에 그릴 번역 상자. tail이면 윗줄에서 문장째 번역한 줄바꿈 꼬리라 원문만 가린다.
 * rows가 있으면 공개모집 확정 조합 패널 (box는 태그 무리 자리, 줄마다 (글, 등급)).
 */
data class Item(
    val box: RectF, val ko: String, val zh: String, val lineH: Float,
    val bg: Int, val fg: Int, val tail: Boolean = false, val rows: List<Pair<String, Int>>? = null,
)

/**
 * 그릴 준비가 된 번역 상자: 글자 배치와 실제로 덮는 자리(번역문이 길면 원문 칸보다 넓다).
 * textLeft·textTop: 글자를 그리기 시작할 자리 (짧은 라벨은 원문 칸 가운데, 원래 줄 수면 원문 줄 높이의 가운데).
 */
class Placed(
    val item: Item, val layout: StaticLayout?, val textTop: Float, val drawn: RectF,
    val textLeft: Float = item.box.left,
) {
    /** 원문이 (dx, dy)만큼 움직였을 때 따라 옮긴 상자 (홈 메뉴판의 기울기 효과). */
    fun moved(dx: Float, dy: Float) = Placed(
        item.copy(box = RectF(item.box).apply { offset(dx, dy) }), layout, textTop + dy,
        RectF(drawn).apply { offset(dx, dy) }, textLeft + dx,
    )
}

/** 글 배치를 잰 결과: 줄 수, 높이, 가장 긴 줄의 폭 (기기에서는 StaticLayout, 시험에서는 가짜 잣대). */
class Measured(val lines: Int, val height: Float, val width: Float)

/**
 * 고른 배치. size·wrapW = 글자 크기와 줄바꿈 폭. dx·dy = 원문 칸 왼쪽·위에서 글자 시작까지 (음수면 칸 밖으로 나감).
 * m = 그 배치를 잰 것.
 */
class FitChoice(val size: Float, val wrapW: Float, val dx: Float, val dy: Float, val m: Measured)

/**
 * 번역문 글자 크기·자리 고르기 (안드로이드 없이 PC에서 시험하는 순수 함수, PainterFitTest).
 * 원문 글자 높이에서 시작해 PC판 fit.layout과 같은 순서로 고른다:
 *  1. 원래 크기에 가깝게(NEAR까지): 원문 자리(원래 줄 수 높이) → 오른쪽으로 넓혀(이웃 앞까지) → 아래 빈자리까지 줄 늘려
 *  2. 그래도 안 되면 더 작게 줄여 같은 순서로
 * 원문 자리 높이는 PC판 fit.in_box처럼 max(칸 높이, 원래 줄 수 × 한 줄 높이) × 1.05.
 * 예전에는 칸 높이 × 1.25로 고정이라 '글자 크기'를 키우면 한 줄 라벨도 높이에 걸려 도로 줄었다
 * (130%를 골라도 117%, 150%는 121%. 아래에 이웃이 있으면 더 작게): 크기를 키워도 원래 줄 수면 늘 들어간다.
 */
object FitRule {
    const val NEAR = 0.85f   // 이만큼까지는 줄이기보다 옆·아래 빈자리를 먼저 씀
    const val CENTER_ZH = 8  // 원문이 이 글자 수 이하인 한 줄 라벨은 가운데 정렬
    const val CENTER_W = 1.4f

    /** 요청한 글자 크기: 원문 글자 높이(세로 칸은 폭)에 맞춘 크기 × 글자 크기 배율. */
    fun baseSize(lineH: Float, boxW: Float, vertical: Boolean, scale: Float) =
        min((if (vertical) boxW else lineH) * 0.85f, 80f) * scale

    /**
     * 세로로 쓴 짧은 글자 칸('干/员')인가. 예전에는 칸이 폭의 1.5배보다 높기만 하면 세로로 봐서,
     * 좁은 칸에 여러 줄을 합친 문단도 폭 기준 글자 크기로 아주 작게 그렸다. 원문 글자 수와 한 글자 높이까지 본다.
     */
    fun isVertical(zh: String, boxW: Float, boxH: Float): Boolean {
        val n = Text.hanCount(zh)
        return boxH > boxW * 1.5f && n in 1..6 && boxH / n < boxW * 1.6f
    }

    /**
     * roomW: 원문 칸 왼쪽에서 오른쪽 이웃(또는 화면 끝)까지, roomH: 원문 칸 위에서 아래 이웃까지.
     * measure(크기, 폭): 그 크기로 그 폭에 줄바꿈해 잰 것. lineHeight(크기): 한국어 한 줄의 실제 높이.
     */
    fun choose(
        ko: String, zh: String, boxW: Float, boxH: Float, lineH: Float, roomW: Float, roomH: Float, scale: Float,
        measure: (Float, Float) -> Measured, lineHeight: (Float) -> Float,
    ): FitChoice {
        val w0 = max(boxW, 12f)
        val vertical = isVertical(zh, boxW, boxH)
        // 세로 글자 칸('干/员')은 한국어가 한 줄에 들어가게 오른쪽 빈자리까지 더 넓힐 수 있다 (이웃 글자 앞까지)
        val wider = max(w0, min(w0 * (if (vertical) 3.5f else 1.6f), roomW - 4f))
        val lines0 = max(1, Math.round(boxH / max(lineH, 1f)))
        val memo = HashMap<Pair<Float, Float>, Measured>()
        fun m(size: Float, w: Float) = memo.getOrPut(size to w) { measure(size, w) }
        val lineMemo = HashMap<Float, Float>()
        fun oneLine(size: Float) = lineMemo.getOrPut(size) { lineHeight(size) }
        // 원래 자리 높이: 세로 칸은 원문처럼 한 글자씩 쌓는 자리라 예전대로 칸 높이 기준
        // 여러 줄 블록은 아래 이웃까지의 여유(roomH) 안에서만 원래 줄 수를 받는다 (PC판 fit.in_box와 같음). 안 그러면 글자 크기를
        // 키웠을 때 위아래로 반씩 넘쳐 이웃 줄을 덮었다 (검토에서 찾음)
        fun boxLimit(size: Float) = when {
            vertical -> boxH * 1.25f
            lines0 > 1 -> max(boxH, min(lines0 * oneLine(size), roomH - 4f)) * 1.05f
            else -> max(boxH, lines0 * oneLine(size)) * 1.05f
        }
        val base = baseSize(lineH, boxW, vertical, scale)
        val smallest = base * (if (vertical) 0.3f else 0.5f)
        // 띄어쓰기 없는 짧은 낱말은 중간에서 끊지 않는다 ('오퍼레이/터'): 한 줄이거나, 원문처럼 한 글자씩 세로로 쌓을 때만
        val word = ko.length in 2..8 && ko.none { c -> c.isWhitespace() }
        fun unbroken(l: Measured) = !word || l.lines == 1 || (l.lines == ko.length && ko.length <= 4)
        fun inBox(size: Float): Float? {
            for (w in listOf(w0, wider)) {
                val l = m(size, w)
                if (unbroken(l) && l.height <= boxLimit(size)) return w
            }
            return null
        }
        fun tall(size: Float): Float? {
            if (vertical) return null
            val l = m(size, wider)
            return if (unbroken(l) && l.height <= max(boxLimit(size), roomH - 4f)) wider else null
        }
        val near = generateSequence(base) { it * 0.95f }.takeWhile { it >= base * NEAR }.toList()
        val small = generateSequence(base * NEAR * 0.95f) { it * 0.9f }.takeWhile { it > smallest }.toList() + smallest
        fun pick(): Pair<Float, Float> {
            for (group in listOf(near, small)) {
                for (s in group) inBox(s)?.let { return s to it }
                for (s in group) tall(s)?.let { return s to it }
            }
            return smallest to wider
        }
        val (size, width) = pick()
        val l = m(size, width)
        // 세로: 원래 줄 수 안이면 원문 줄 높이의 가운데 (크게 키운 글이 칸보다 높으면 위아래로 반씩 나감).
        // 줄이 늘었으면 아래 빈자리를 쓴 것이라 칸 위에서부터. 세로 글자 칸은 예전대로 칸 안에서 가운데
        val dy = if (!vertical && l.lines <= lines0) (boxH - l.height) / 2f else max(0f, (boxH - l.height) / 2f)
        // 가로: 짧은 한 줄 라벨(버튼·탭 이름)은 원문 칸 가운데 (번역이 왼쪽에 몰려 버튼 오른쪽이 비지 않게, PC판과 같음)
        val center = !vertical && l.lines == 1 && zh.count { !it.isWhitespace() } <= CENTER_ZH && l.width <= boxW * CENTER_W
        val dx = if (center) (boxW - l.width) / 2f else 0f
        return FitChoice(size, width, dx, dy, l)
    }
}

/** 번역 상자 배치. 화면 읽기 쪽(백그라운드)에서 미리 계산해 덮는 자리를 알 수 있게 한다. */
object Painter {
    private const val PAD = 3f

    /** 글자 크기 배율 (앱 화면의 '글자 크기'). 화면 읽기 쪽이 화면마다 앱 설정에서 읽어 넣는다 */
    @Volatile var textScale = 1f

    /**
     * others: 같은 화면의 다른 원문 자리. 번역문이 길어도 오른쪽 이웃(옆 카드의 이름 등)을 덮을 만큼 넓히지 않는다.
     * screenH: 공개모집 패널을 태그 아래에 둘 자리가 있는지 볼 때만 씀 (0이면 늘 아래).
     */
    fun place(item: Item, screenW: Int, others: List<RectF> = emptyList(), screenH: Int = 0): Placed {
        val b = item.box
        if (item.rows != null) return placePanel(item, screenW, screenH)
        if (item.tail) return Placed(item, null, 0f, RectF(b.left - 2, b.top - 2, b.right + 2, b.bottom + 2))
        // 상자마다 따로 만든 TextPaint (그리는 쪽과 함께 쓰지 않음). 재는 쪽은 따로: StaticLayout은 그릴 때 paint를 그대로 씀
        val paint = TextPaint(Paint.ANTI_ALIAS_FLAG).apply { color = item.fg }
        val probe = TextPaint(paint)
        val rightLimit = others.filter { o -> o.left >= b.right - 2 && o.top < b.bottom && o.bottom > b.top }.minOfOrNull { it.left }
        val leftLimit = others.filter { o -> o.right <= b.left + 2 && o.top < b.bottom && o.bottom > b.top }.maxOfOrNull { it.right }
        // 아래로는 바로 아래 글자 앞까지 (원문보다 줄이 늘어나도 됨)
        val bottomLimit = others.filter { o -> o.top >= b.bottom - 2 && o.left < b.right && o.right > b.left }.minOfOrNull { it.top }
        val c = FitRule.choose(
            item.ko, item.zh, b.width(), b.height(), item.lineH,
            (rightLimit ?: screenW.toFloat()) - b.left,
            (bottomLimit ?: (if (screenH > 0) screenH.toFloat() else b.bottom + b.height() * 3)) - b.top,
            textScale,
            measure = { size, w ->
                probe.textSize = size
                val l = layout(item.ko, probe, w)
                Measured(l.lineCount, l.height.toFloat(), (0 until l.lineCount).maxOf { l.getLineWidth(it) })
            },
            // paint.fontSpacing은 라틴 글꼴 기준이라 한글(대체 글꼴) 한 줄보다 낮을 수 있다: 같은 방식으로 한 줄을 잰다
            lineHeight = { size -> probe.textSize = size; layout("가", probe, 10_000f).height.toFloat() },
        )
        paint.textSize = c.size
        val layout = layout(item.ko, paint, c.wrapW)
        val textW = (0 until layout.lineCount).maxOf { layout.getLineWidth(it) }
        // 가운데 정렬한 라벨이 칸보다 넓으면 왼쪽으로 나가는 만큼: 왼쪽 이웃·화면 끝은 넘지 않는다
        val left = if (c.dx >= 0f) b.left + c.dx else max(b.left + c.dx, max(0f, (leftLimit ?: Float.NEGATIVE_INFINITY) + 4f)).coerceAtMost(b.left)
        val top = b.top + c.dy
        val drawn = RectF(
            min(b.left, left) - PAD, min(b.top, top) - PAD,
            max(b.right, left + textW) + PAD, max(b.bottom, top + layout.height) + PAD,
        )
        return Placed(item, layout, top, drawn, left)
    }

    private fun layout(text: String, paint: TextPaint, width: Float): StaticLayout {
        val b = StaticLayout.Builder.obtain(text, 0, text.length, paint, width.toInt().coerceAtLeast(1))
            .setIncludePad(false)
        // 기본 줄바꿈은 한글 음절 사이 어디서나 끊는다 ('친구 · 파/일'). 안드로이드 13+는 어절 단위로
        if (android.os.Build.VERSION.SDK_INT >= 33) {
            b.setLineBreakConfig(android.graphics.text.LineBreakConfig.Builder()
                .setLineBreakWordStyle(android.graphics.text.LineBreakConfig.LINE_BREAK_WORD_STYLE_PHRASE).build())
        }
        return b.build()
    }

    /** 공개모집 패널 글자 크기 (태그 글자 높이에 맞춤). */
    fun panelTextSize(item: Item) = (item.lineH * 0.7f).coerceIn(18f, 56f)

    fun panelPaint(size: Float, bold: Boolean = false) = TextPaint(Paint.ANTI_ALIAS_FLAG).apply {
        textSize = size
        if (bold) typeface = Typeface.DEFAULT_BOLD
    }

    /** 공개모집 패널 자리: 태그 무리 바로 아래, 자리가 없으면 위. */
    private fun placePanel(item: Item, screenW: Int, screenH: Int): Placed {
        val rows = item.rows.orEmpty()
        val size = panelTextSize(item)
        val title = panelPaint(size, bold = true)
        val body = panelPaint(size)
        val line = body.fontSpacing
        val width = min(
            (listOf(title.measureText(Recruit.TITLE)) + rows.map { body.measureText(it.first) }).max() + size * 2,
            screenW - 20f,
        )
        val height = line * (rows.size + 1) + size * 1.5f
        val b = item.box
        val gap = size / 2
        val x = min(max(10f, b.left), screenW - width - 10f).coerceAtLeast(10f)
        val top = if (screenH == 0 || b.bottom + gap + height <= screenH - 10) b.bottom + gap else max(10f, b.top - gap - height)
        return Placed(item, null, 0f, RectF(x, top, x + width, top + height))
    }
}

/** 게임 위에 번역 상자를 그리는 투명한 창. 터치는 아래 게임으로 넘어간다. */
class OverlayView(context: Context) : View(context) {
    @Volatile private var placed: List<Placed> = emptyList()
    @Volatile private var offset = 0f to 0f
    private val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val edgePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 1.5f
        color = Color.argb(40, 255, 255, 255)
    }
    private val loc = IntArray(2)

    /** offX, offY: 상자 좌표의 기준(캡처한 게임 창)이 화면에서 놓인 자리. 화면 전체를 캡처하면 0. */
    fun show(list: List<Placed>, offX: Float = 0f, offY: Float = 0f) {
        offset = offX to offY
        placed = list
        postInvalidate()
    }

    override fun onDraw(canvas: Canvas) {
        // 창이 상태 표시줄 아래에서 시작하는 기기도 있으므로 화면 좌표에서 창 위치를 뺀다
        getLocationOnScreen(loc)
        canvas.save()
        canvas.translate(offset.first - loc[0], offset.second - loc[1])
        // 큰 상자부터 그려서 옆의 작은 글자가 큰 상자 바탕에 덮이지 않게. 공개모집 패널은 맨 위에
        val order = placed.sortedWith(compareBy({ it.item.rows != null }, { -it.item.box.width() * it.item.box.height() }))
        for (p in order) {
            if (p.item.rows != null) {
                drawPanel(canvas, p)
                continue
            }
            bgPaint.color = p.item.bg
            val r = min(8f, p.drawn.height() / 3f)
            canvas.drawRoundRect(p.drawn, r, r, bgPaint)
            val layout = p.layout ?: continue
            canvas.save()
            canvas.translate(p.textLeft, p.textTop)
            layout.draw(canvas)
            canvas.restore()
        }
        canvas.restore()
    }

    private fun drawPanel(canvas: Canvas, p: Placed) {
        val size = Painter.panelTextSize(p.item)
        val r = size * 0.6f
        bgPaint.color = Color.argb(238, 18, 20, 26)
        canvas.drawRoundRect(p.drawn, r, r, bgPaint)
        canvas.drawRoundRect(p.drawn, r, r, edgePaint)
        val title = Painter.panelPaint(size, bold = true).apply { color = Color.WHITE }
        val body = Painter.panelPaint(size)
        val x = p.drawn.left + size
        val avail = p.drawn.width() - size * 2
        var y = p.drawn.top + size * 0.5f - title.ascent()
        canvas.drawText(Recruit.TITLE, x, y, title)
        y += size * 0.5f
        for ((text, rarity) in p.item.rows.orEmpty()) {
            y += body.fontSpacing
            body.color = RARITY_COLOR[rarity] ?: Color.rgb(220, 220, 220)
            canvas.drawText(TextUtils.ellipsize(text, body, avail, TextUtils.TruncateAt.END).toString(), x, y, body)
        }
    }

    companion object {
        /** 등급 색 (공개모집 패널): 6★ 주황, 5★ 노랑, 4★ 보라 */
        private val RARITY_COLOR = mapOf(
            6 to Color.rgb(255, 127, 39), 5 to Color.rgb(255, 208, 64), 4 to Color.rgb(205, 170, 255),
            3 to Color.rgb(170, 170, 170), 1 to Color.rgb(190, 220, 255),
        )
    }
}
