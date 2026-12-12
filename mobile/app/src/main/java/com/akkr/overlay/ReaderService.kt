package com.akkr.overlay

import android.accessibilityservice.AccessibilityService
import android.annotation.TargetApi
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.graphics.Rect
import android.graphics.RectF
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.Process
import android.os.SystemClock
import android.util.Log
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityWindowInfo
import java.util.concurrent.Executor
import kotlin.math.max
import kotlin.math.min

/**
 * 접근성 서비스 방식 (안드로이드 14 이상).
 *
 *  - 번역 상자를 접근성 창에 그린다: 100% 불투명해도 터치가 아래 게임으로 넘어간다 (일반 앱 창은 80%까지만).
 *  - 게임 창만 캡처한다(takeScreenshotOfWindow): 번역 상자가 캡처에 섞이지 않아 상자 아래 원문을 그대로 볼 수 있다.
 *    그래서 상자 아래 글자가 바뀌면 바로 알고, 메뉴판이 기울어 글자가 몇 픽셀 움직이면 상자도 따라 옮긴다.
 *  - 게임 창이 화면에 있을 때만 읽고, 다른 앱으로 가면 상자를 지운다.
 */
@TargetApi(Build.VERSION_CODES.UPSIDE_DOWN_CAKE)
class ReaderService : AccessibilityService() {

    companion object {
        private const val TAG = "AkkrOverlay"
        private const val INTERVAL_MS = 400L       // 게임 창 캡처 간격 (캡처·OCR 시간 규칙은 CaptureScheduler)
        const val DEFAULT_INTERVAL_MS = INTERVAL_MS.toInt()  // 앱 화면의 '화면 읽기 간격' 기본값
        private const val SHIFT_RANGE = 24         // 상자 아래 글자가 이만큼(픽셀) 안에서 움직였으면 따라 옮김
        private const val REOPEN_MS = 15_000L      // 사전을 열지 못했으면 이만큼마다 다시 해 봄
        private const val FAIL_LIMIT = 3           // 캡처 실패가 이보다 많이 이어지면 상자를 치우고 게임 창을 다시 찾음
        const val PREFS = "akkr"
        // 박사 이름 (앱 화면의 선택 입력칸). 비우면 대사의 박사 이름 자리를 '박사'로 (공개 사전에는 이름을 넣지 않음)
        const val KEY_NICKNAME = "nickname"
        const val KEY_ON = "translate_on"
        // 화면 읽기(캡처) 간격, ms: 앱 화면의 '화면 읽기 간격' 버튼으로 바꿈. 길수록 게임 부담이 줄고 번역은 늦게 바뀜
        const val KEY_INTERVAL = "capture_ms"
        val INTERVAL_CHOICES = listOf(400, 700, 1000, 1500, 2000)
        // 글자 크기 배율(%): 앱 화면의 '글자 크기' 버튼으로 바꿈
        const val KEY_TEXT_SCALE = "text_scale_pct"
        val TEXT_SCALE_CHOICES = listOf(100, 115, 130, 150, 80, 90)
        /** 번역할 게임: 중국 서버 (빌리빌리판, 공식판) */
        val GAME_PACKAGES = setOf("com.hypergryph.arknights.bilibili", "com.hypergryph.arknights")
        @Volatile var connected = false
    }

    /** 띄운 번역 상자. sig·patch = 처음 읽을 때 원문 자리의 모습 (바뀌었는지, 움직였는지 볼 기준). */
    /** loose: 같은 자리에서 지웠다 다시 읽은 횟수. 빛나는 버튼처럼 늘 깜빡이는 글이면 그만큼 느슨하게 본다. */
    private class Shown(var p: Placed, var sig: FloatArray, var patch: Patch, val loose: Int = 0)

    /** 최근에 치운 상자 (같은 글이 같은 자리에 다시 나오면 깜빡이는 글) */
    private class Gone(val zh: String, val box: RectF, val at: Long)

    private lateinit var wm: WindowManager
    private var view: OverlayView? = null
    private var worker: HandlerThread? = null
    private lateinit var bg: Handler
    // 아래는 화면 읽기 스레드(bg)에서만 쓴다
    private var dict: DictStore? = null
    private var reader: PageReader? = null
    private var readerNick = ""       // reader를 만들 때 쓴 박사 이름
    private var openTried = 0L        // 사전을 마지막으로 열어 본 때
    private var openStamp = 0L        // 그때 사전 파일의 모습 (바뀌면 15초를 기다리지 않고 다시 엶)
    private var failures = 0          // 이어진 캡처 실패 수
    private var shown: List<Shown> = emptyList()
    private val gone = ArrayDeque<Gone>()
    private var lastThumb: FloatArray? = null
    private val grid = MotionGrid(Frames.GW * Frames.GH)
    private val sched = CaptureScheduler()
    private val frame = Rect() // 캡처한 게임 창의 화면 위 자리
    // 게임 창 번호: 창 목록이 바뀔 때만 다시 찾는다 (gameWindow)
    @Volatile private var windowsDirty = true
    private var gameWinId = -1
    private var lastResolve = 0L
    @Volatile private var running = false

    override fun onServiceConnected() {
        connected = true
        wm = getSystemService(WINDOW_SERVICE) as WindowManager
        addOverlay()
        // 화면 읽기는 게임보다 낮은 우선순위로 (캡처 비교·사전 찾기가 게임의 그리기·통신 스레드와 CPU를 다투지 않게)
        val w = HandlerThread("reader", Process.THREAD_PRIORITY_BACKGROUND + Process.THREAD_PRIORITY_MORE_FAVORABLE).apply { start() }
        worker = w
        bg = Handler(w.looper)
        running = true
        bg.post {
            // 처음 한 번은 사전이 없으면 받기까지 한다 (예전과 같음). 그 뒤 다시 열기는 currentReader
            openReader(nickname())
            tick()
        }
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        if (event?.eventType == AccessibilityEvent.TYPE_WINDOWS_CHANGED) windowsDirty = true
    }

    override fun onInterrupt() {}

    override fun onUnbind(intent: Intent?): Boolean {
        shutdown()
        return super.onUnbind(intent)
    }

    override fun onDestroy() {
        shutdown()
        super.onDestroy()
    }

    private fun shutdown() {
        if (!running) return
        running = false
        connected = false
        bg.removeCallbacksAndMessages(null)
        view?.let { v -> runCatching { wm.removeView(v) } }
        view = null
        bg.post {
            reader?.close()
            dict?.close()
            worker?.quitSafely()
        }
    }

    private fun addOverlay() {
        val v = OverlayView(this)
        val lp = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT, WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
            PixelFormat.TRANSLUCENT,
        )
        lp.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS
        wm.addView(v, lp)
        view = v
    }

    private fun enabled() = getSharedPreferences(PREFS, MODE_PRIVATE).getBoolean(KEY_ON, true)

    private fun textScale() = getSharedPreferences(PREFS, MODE_PRIVATE).getInt(KEY_TEXT_SCALE, 100).coerceIn(50, 200) / 100f

    private fun captureMs() =
        getSharedPreferences(PREFS, MODE_PRIVATE).getInt(KEY_INTERVAL, INTERVAL_MS.toInt()).toLong().coerceIn(200L, 5000L)

    private fun nickname() = getSharedPreferences(PREFS, MODE_PRIVATE).getString(KEY_NICKNAME, null).orEmpty().trim()

    private fun next(delay: Long = INTERVAL_MS) {
        if (running) bg.postDelayed(::tick, delay)
    }

    /**
     * 지금 쓸 PageReader. 사전을 열지 못했으면 15초마다, 또는 사전 파일이 바뀌면(앱 화면이 받아 끼움) 다시 연다.
     * 예전에는 서비스가 켜질 때 한 번 실패하면(첫 실행에 사전을 받는 중 등) 접근성을 껐다 켤 때까지 번역하지 않았다.
     * 사전 파일이 아예 없으면 받기는 앱 화면에 맡긴다 (서비스가 15초마다 인터넷으로 받으려 하지 않게).
     * 앱 화면에서 박사 이름을 바꾸면 그 이름으로 찾기만 새로 만든다.
     */
    private fun currentReader(): PageReader? {
        val nick = nickname()
        val r = reader
        if (r != null && nick == readerNick) return r
        val d = dict
        if (r != null && d != null) {
            r.close()
            reader = null
            return try {
                makeReader(d, nick)
            } catch (e: Exception) {
                Log.e(TAG, "번역기를 다시 만들지 못함", e)
                null
            }
        }
        val stamp = dictStamp()
        if (stamp == 0L || (stamp == openStamp && SystemClock.uptimeMillis() - openTried < REOPEN_MS)) return null
        return openReader(nick)
    }

    /** 사전 파일의 모습 (없으면 0). DictStore가 새 파일로 바꿔 끼우면 달라진다. */
    private fun dictStamp(): Long {
        val f = DictStore.file(this)
        return if (f.exists()) f.lastModified() * 31 + f.length() else 0L
    }

    private fun openReader(nick: String): PageReader? {
        openTried = SystemClock.uptimeMillis()
        openStamp = dictStamp()
        reader?.close()
        reader = null
        dict?.close()
        dict = null
        return try {
            val d = DictStore.open(this)
            dict = d
            makeReader(d, nick)
        } catch (e: Exception) {
            Log.e(TAG, "사전을 열지 못함", e)
            null
        }
    }

    private fun makeReader(d: DictStore, nick: String): PageReader {
        val r = PageReader(Matcher(d, nick), d.recruit())
        reader = r
        readerNick = nick
        return r
    }

    private fun tick() {
        if (!running) return
        if (!enabled()) {
            clear()
            next(1000)
            return
        }
        val win = gameWindow()
        if (win == null) {
            clear()
            // 게임이 앞에 없을 때 하루 한 번 업데이트 확인 (게임 중에는 Updater가 미룸)
            Updater.autoCheck(this)
            next(800)
            return
        }
        Updater.gameSeenAt = SystemClock.elapsedRealtime()
        // 게임이 앞에 있을 때만 사전을 (다시) 열거나 박사 이름을 반영한다 (앱 화면에서 이름을 치는 동안 글자마다 다시 만들지 않게)
        val r = currentReader()
        if (r == null) {
            clear()
            next(1000)
            return
        }
        val bounds = Rect().also { win.getBoundsInScreen(it) }
        takeScreenshotOfWindow(win.id, Executor { bg.post(it) }, object : TakeScreenshotCallback {
            override fun onSuccess(result: ScreenshotResult) {
                failures = 0
                var bmp: Bitmap? = null
                try {
                    bmp = toBitmap(result)
                    step(bmp, bounds, r)
                } catch (e: Exception) {
                    Log.w(TAG, "step", e)
                } finally {
                    // 게임 창 크기 그림(약 10MB): GC를 기다리지 않고 바로 돌려준다 (step이 끝나면 아무도 쥐고 있지 않음)
                    bmp?.recycle()
                }
                next(sched.nextDelay(SystemClock.uptimeMillis(), captureMs()))
            }

            override fun onFailure(errorCode: Int) {
                Log.d(TAG, "캡처 실패 $errorCode")
                if (errorCode == ERROR_TAKE_SCREENSHOT_INTERVAL_TIME_SHORT) {
                    next(200)
                    return
                }
                failures++
                // 게임 창이 없어졌거나(창 번호가 바뀜) 보안 창이면 띄워 둔 상자가 다른 화면 위에 그대로 남았다:
                // 치우고 창을 다시 찾는다. 예전에는 실패해도 창 번호를 그대로 써서 1초마다 같은 실패를 되풀이했음
                if (errorCode == ERROR_TAKE_SCREENSHOT_INVALID_WINDOW || errorCode == ERROR_TAKE_SCREENSHOT_SECURE_WINDOW ||
                    failures > FAIL_LIMIT
                ) {
                    clear()
                    windowsDirty = true
                }
                next(1000)
            }
        })
    }

    /**
     * 화면에 떠 있는 게임 창 (다른 앱으로 가면 목록에서 빠짐).
     * 어느 앱 창인지 알려면 창 내용(root)을 물어야 하는데, 그 물음은 그 앱(게임) 안에서 처리된다.
     * 예전에는 0.4초마다 물었다: 창 목록이 바뀔 때만 다시 묻고, 그 사이에는 창 번호로 찾는다.
     */
    private fun gameWindow(): AccessibilityWindowInfo? {
        val list = windows
        if (!windowsDirty) list.firstOrNull { it.id == gameWinId }?.let { return it }
        val now = SystemClock.uptimeMillis()
        if (!windowsDirty && now - lastResolve < 2000) return null  // 게임이 앞에 없음: 2초에 한 번만 다시 찾음
        windowsDirty = false
        lastResolve = now
        val w = list.firstOrNull { w ->
            w.type == AccessibilityWindowInfo.TYPE_APPLICATION && (w.root?.packageName?.toString() ?: "") in GAME_PACKAGES
        }
        gameWinId = w?.id ?: -1
        return w
    }

    private fun toBitmap(result: ScreenshotResult): Bitmap {
        val hb = result.hardwareBuffer
        try {
            val hw = Bitmap.wrapHardwareBuffer(hb, result.colorSpace) ?: error("캡처를 그림으로 바꾸지 못함")
            try {
                return hw.copy(Bitmap.Config.ARGB_8888, false) ?: error("캡처를 복사하지 못함")
            } finally {
                hw.recycle()
            }
        } finally {
            hb.close()
        }
    }

    private fun clear() {
        if (shown.isEmpty() && lastThumb == null) return
        shown = emptyList()
        lastThumb = null
        // 옛 화면의 '늘 움직이는 칸'·바쁜 화면 기록은 다음에 볼 화면에 맞지 않음
        grid.reset()
        sched.reset(SystemClock.uptimeMillis())
        publish()
    }

    private fun publish() {
        view?.show(shown.map { it.p }, frame.left.toFloat(), frame.top.toFloat())
    }

    private fun step(bmp: Bitmap, bounds: Rect, r: PageReader) {
        val now = SystemClock.uptimeMillis()
        if (bounds != frame) {
            // 게임 창 크기·자리가 바뀜 (화면 회전 등): 처음부터
            frame.set(bounds)
            shown = emptyList()
            lastThumb = null
            grid.reset()
            sched.reset(now)
            publish()
        }

        // 1. 상자 아래 원문이 그대로인가. 몇 픽셀 움직였으면 따라 옮기고, 바뀌었으면 치운다
        var changedBoxes = false
        val keep = ArrayList<Shown>(shown.size)
        for (s in shown) {
            if (!differs(s.sig, Frames.signature(bmp, s.p.item.box), s.loose)) {
                keep += s
                continue
            }
            // 칸 평균은 달라졌어도 글자 획이 제자리에 그대로면 (반투명 막대 뒤로 전투가 움직임) 그대로 둔다
            if (Frames.findShift(bmp, s.patch, 0, offFrac = offFrac(s.loose)) == Pair(0, 0)) {
                keep += s
                continue
            }
            changedBoxes = true
            val shift = Frames.findShift(bmp, s.patch, SHIFT_RANGE)
            if (shift != null && (shift.first != 0 || shift.second != 0)) {
                s.p = s.p.moved(shift.first.toFloat(), shift.second.toFloat())
                s.sig = Frames.signature(bmp, s.p.item.box)
                s.patch = Frames.patch(bmp, s.p.item.box)
                sched.boxMoved(now)
                keep += s
            } else if (shift == null) {
                sched.textGone(now)
                gone.addLast(Gone(s.p.item.zh, RectF(s.p.item.box), now))
                while (gone.size > 40) gone.removeFirst()
                Log.d(TAG, "치움: ${s.p.item.zh.take(12)}")
            } else {
                // 같은 자리에서 맞는데 서명만 달라짐 (깜빡이는 효과 등): 기준만 새로
                s.sig = Frames.signature(bmp, s.p.item.box)
                sched.boxMoved(now)
                keep += s
            }
        }
        if (changedBoxes) {
            shown = keep
            publish()
        }

        // 2. 화면 변화: 바뀌는 중이면 멈출 때까지 기다린다 (늘 움직이는 칸은 빼고 봄, 시간 규칙은 CaptureScheduler)
        val thumb = Frames.thumbnail(bmp)
        val prev = lastThumb
        lastThumb = thumb
        // 화면 전환(홈 → 공개모집 등): 띄워 둔 상자를 모두 치운다. 글자 그림 비교만으로는 밝은 바탕의 작은 글('角色管理')이
        // 새 화면의 비슷한 자리와 맞다고 나와 옛 상자가 남았음 (PC판 SCENE_FRACTION과 같은 기준)
        if (prev != null && MotionGrid.sceneChanged(prev, thumb)) {
            if (shown.isNotEmpty()) {
                Log.d(TAG, "화면 전환: 상자 ${shown.size}개 치움")
                shown = emptyList()
                publish()
            }
            // 옛 화면에서 늘 움직이던 칸(라이브2D 등)을 새 화면에서도 무시하지 않게, 바쁜 화면 기록도 처음부터
            grid.reset()
            sched.reset(now)
        }
        val moving = prev == null || grid.changed(prev, thumb, now)
        if (!sched.shouldRead(now, moving)) return

        // 3. 읽고, 이미 띄운 상자와 맞춰 본다. 읽은 글 목록이 직전과 같으면 강제로 다시 읽는 간격이 늘어난다
        val items = r.read(bmp, olds = shown.map { it.p.item })
        sched.onRead(items.map { it.zh }.sorted().hashCode())
        reconcile(bmp, items)
    }

    /** 새로 읽은 상자와 띄워 둔 상자 합치기: 같은 글이 같은 자리면 그대로 두어 흔들리지 않게. */
    private fun reconcile(bmp: Bitmap, items: List<Item>) {
        val result = ArrayList<Shown>()
        val used = HashSet<Shown>()
        var changedAny = false
        Painter.textScale = textScale()
        for (it in items) {
            val same = shown.firstOrNull { s -> s !in used && s.p.item.zh == it.zh && overlap(s.p.item.box, it.box) >= 0.5f }
            if (same != null) {
                used += same
                if (!grew(same.p.item.box, it.box, it.lineH)) {
                    result += same
                    continue
                }
                // 같은 글인데 원문 칸이 크게 넓어짐: 한 글자씩 나오던 대사가 다 나왔거나 잘려 읽혔던 줄이 다 읽힘.
                // 처음 작은 칸에 맞춰 아주 작게 그린 번역을 그대로 두지 않고 새 칸에 다시 배치한다
                Log.d(TAG, "칸이 넓어져 다시 배치: ${it.zh.take(12)}")
            }
            // 이번에 읽은 다른 글자와 이미 띄워 둔 상자 모두 (번역문이 넓어져 이웃을 덮지 않게)
            val others = items.filter { o -> o !== it }.map { o -> o.box } + shown.map { o -> o.p.item.box }
            val now = SystemClock.uptimeMillis()
            val again = gone.count { g -> g.zh == it.zh && now - g.at < 20_000 && RectF.intersects(g.box, it.box) }
            result += Shown(Painter.place(it, bmp.width, others, bmp.height), Frames.signature(bmp, it.box), Frames.patch(bmp, it.box), again)
            changedAny = true
        }
        // 이번에 못 읽은 상자: 그 자리 원문이 그대로이고 새 상자와 겹치지 않으면 남긴다 (OCR이 가끔 놓침)
        for (s in shown) {
            if (s in used) continue
            // 같은 글이 다른 자리에 새로 읽혔으면 옮겨 간 것 (흘러가는 안내 문구): 옛 상자는 지움
            // 같은 문장이 여러 칸에 있으면(공개모집 칸마다 '已找到符合…') 이번에 읽힌 수가 띄워 둔 수보다 적을 때는 옮긴 게 아님
            val moved = s.p.item.zh.length > 4 && items.any { it.zh == s.p.item.zh } &&
                shown.count { it.p.item.zh == s.p.item.zh } <= items.count { it.zh == s.p.item.zh }
            val keep = !moved && result.none { RectF.intersects(it.p.item.box, s.p.item.box) } &&
                Frames.findShift(bmp, s.patch, 0, offFrac = offFrac(s.loose)) != null
            if (keep) result += s else changedAny = true
        }
        if (changedAny || result.size != shown.size) {
            shown = result
            publish()
        }
    }

    /** 원문 칸이 눈에 띄게 커졌나 (넓이 1.3배 넘게, 또는 반 줄 넘게 높아짐) */
    private fun grew(old: RectF, new: RectF, lineH: Float) =
        new.width() * new.height() > old.width() * old.height() * 1.3f || new.height() > old.height() + lineH * 0.5f

    /** 두 상자가 겹친 넓이 / 작은 쪽 넓이 */
    private fun overlap(a: RectF, b: RectF): Float {
        val w = min(a.right, b.right) - max(a.left, b.left)
        val h = min(a.bottom, b.bottom) - max(a.top, b.top)
        if (w <= 0 || h <= 0) return 0f
        return w * h / max(1f, min(a.width() * a.height(), b.width() * b.height()))
    }

    /** 원문 자리의 모습이 달라졌나 (캡처에 상자가 없으므로 원문 변화가 그대로 보임). */
    private fun differs(a: FloatArray, b: FloatArray, loose: Int = 0): Boolean {
        val (mean, top) = Frames.sigDiff(a, b)
        val k = 1f + loose
        return mean > 6f * k || top > 28f * k
    }

    /** 글자 획 중 바뀌어도 되는 비율 (깜빡이는 글일수록 크게) */
    private fun offFrac(loose: Int) = minOf(0.2f + 0.15f * loose, 0.6f)
}
