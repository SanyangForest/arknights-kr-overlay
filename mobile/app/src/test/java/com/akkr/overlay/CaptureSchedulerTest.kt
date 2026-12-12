package com.akkr.overlay

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.random.Random

/**
 * 화면 읽기 시간 규칙(CaptureScheduler) 시험. 기기 없이 캡처 순서를 흉내 내어 OCR·캡처 횟수를 센다.
 * 예전 규칙(ReaderService 11-26판)을 그대로 옮긴 Legacy와 같은 조건으로 비교해 전후 숫자를 남긴다.
 */
class CaptureSchedulerTest {

    private interface Sched {
        fun frame(now: Long, moving: Boolean): Boolean
        fun read(sig: Int)
        fun delay(now: Long, userMs: Long): Long
    }

    private class New : Sched {
        val s = CaptureScheduler()
        override fun frame(now: Long, moving: Boolean) = s.shouldRead(now, moving)
        override fun read(sig: Int) = s.onRead(sig)
        override fun delay(now: Long, userMs: Long) = s.nextDelay(now, userMs)
    }

    /** 예전 ReaderService의 규칙 그대로 (IDLE 2초→0.7초, FORCE 6초 고정, MAX_WAIT 1.5초, BUSY_OCR 5초는 움직이는 중일 때만). */
    private class Legacy : Sched {
        var lastOcr = Long.MIN_VALUE / 4
        var dirtySince = 0L
        var lastChange = 0L
        override fun frame(now: Long, moving: Boolean): Boolean {
            if (moving) lastChange = now
            if (moving && dirtySince == 0L) dirtySince = now
            val settled = dirtySince != 0L && (!moving || (now - dirtySince >= 1500 && now - lastOcr >= 5000))
            if (!settled && now - lastOcr < 6000) return false
            dirtySince = 0L
            lastOcr = now
            return true
        }
        override fun read(sig: Int) {}
        override fun delay(now: Long, userMs: Long) = if (now - lastChange > 2000) maxOf(userMs, 700L) else userMs
    }

    private class Run(val ocr: Int, val captures: Int, val ocrTimes: List<Long>)

    /**
     * pMove 확률로 움직이는 화면을 seconds초 동안. 캡처·비교 30ms, OCR 300ms가 걸린다고 본다 (다음 캡처는 그 뒤에 예약).
     * sigOf: OCR 번호 → 읽은 결과 서명 (같은 화면이면 같은 값).
     */
    private fun simulate(
        s: Sched, pMove: Double, userMs: Long, seconds: Int, seed: Int,
        sigOf: (Int) -> Int = { it }, movingAt: ((Long, Random) -> Boolean)? = null,
    ): Run {
        val rnd = Random(seed)
        var t = 10_000L
        val end = t + seconds * 1000L
        var ocr = 0
        var captures = 0
        val times = mutableListOf<Long>()
        var first = true
        while (t < end) {
            captures++
            // 첫 장은 비교할 앞 장이 없어 '움직임'으로 본다 (ReaderService와 같음)
            val moving = first || (movingAt?.invoke(t, rnd) ?: (rnd.nextDouble() < pMove))
            first = false
            val read = s.frame(t, moving)
            var cost = 30L
            if (read) {
                s.read(sigOf(ocr))
                ocr++
                times += t
                cost += 300L
            }
            t += cost
            t += s.delay(t, userMs)
        }
        return Run(ocr, captures, times)
    }

    @Test
    fun busyScreenReadsAtMostTwelveTimesAMinute() {
        // 장마다 따로 80% 확률로 움직이는 화면 (전투). 시드 200개의 평균과 90% 값.
        // 바쁜 화면이 이어지면 OCR은 5초 + 캡처 한 번 간격이라 1분 11~12회가 하한에 가깝다. 4초 넘게 우연히 멈춘 구간이 있으면
        // 그때는 실제로 멈춘 화면으로 보고 바로 읽으므로 몇 회 더 나올 수 있다 (최대값은 기록만)
        val seeds = 1..200
        for (user in listOf(400L, 1000L, 2000L)) {
            val news = seeds.map { simulate(New(), 0.8, user, 60, it) }
            val olds = seeds.map { simulate(Legacy(), 0.8, user, 60, it) }
            val ocr = news.map { it.ocr }.sorted()
            val p90 = ocr[ocr.size * 9 / 10]
            println("움직임 80%%, 간격 %.1f초, 1분: OCR 예전 평균 %.1f회 → 지금 평균 %.1f회 (90%% %d, 최대 %d), 캡처 예전 %.0f장 → 지금 %.0f장".format(
                user / 1000.0, olds.map { it.ocr }.average(), ocr.average(), p90, ocr.max(),
                olds.map { it.captures }.average(), news.map { it.captures }.average(),
            ))
            assertTrue("간격 ${user}ms: 바쁜 화면 OCR 평균이 1분에 12회를 넘음 (${ocr.average()})", ocr.average() <= 12.0)
            assertTrue("간격 ${user}ms: 90% 값이 12회를 넘음 ($p90)", p90 <= 12)
            assertTrue("간격 ${user}ms: 예전보다 많음", ocr.average() <= olds.map { it.ocr }.average())
        }
    }

    @Test
    fun briefPauseInBusyScreenDoesNotBypass() {
        // 전투 중 두 장만 멈춰 보이는 순간: 지난 OCR에서 BUSY_OCR_MS가 지나기 전에는 읽지 않는다
        fun run(s: Sched): List<Boolean> {
            var t = 10_000L
            val out = mutableListOf(s.frame(t, true))  // 처음 (읽은 적 없어 강제로 읽음)
            s.read(1)
            repeat(6) { t += 500; out += s.frame(t, true) }  // 3초 동안 쉬지 않고 움직임 (13.0초)
            t += 500; out += s.frame(t, false)               // 13.5초: 잠깐 멈춘 한 장
            t += 500; out += s.frame(t, false)               // 14.0초
            t += 1000; out += s.frame(t, false)              // 15.0초: 지난 OCR에서 BUSY_OCR_MS
            return out
        }
        val now = run(New())
        assertEquals(listOf(true, false, false, false, false, false, false, false, false, true), now)
        // 예전 규칙이면 멈춘 첫 장(13.5초)에서 바로 읽었다
        assertTrue(run(Legacy())[7])
    }

    @Test
    fun forcedReadBacksOffWhenResultIsSame() {
        // 멈춘 화면: 첫 장(움직임) 뒤로 계속 그대로이고 읽은 결과도 늘 같다
        val r = simulate(New(), 0.0, 400, 80, 1, sigOf = { 42 })
        val gaps = r.ocrTimes.zipWithNext { a, b -> b - a }
        println("멈춘 화면 OCR 간격(ms): $gaps")
        val want = listOf(6000L, 12_000L, 12_000L)  // 12초(FORCE_MAX_MS)에서 더 늘지 않음
        for ((i, w) in want.withIndex()) {
            // 캡처 간격(멈춘 화면 0.7초) + 캡처 시간만큼 늦을 수 있음
            assertTrue("${i + 1}번째 강제 간격 ${gaps.getOrNull(i)} (기대 $w)", gaps.getOrNull(i)?.let { it in w..(w + 1000) } == true)
        }
        // 예전에는 6초마다 그대로 (80초에 13번 넘게)
        val old = simulate(Legacy(), 0.0, 400, 80, 1)
        println("멈춘 화면 80초 OCR: 예전 ${old.ocr}회 → 지금 ${r.ocr}회")
        assertTrue(r.ocr < old.ocr)
    }

    @Test
    fun differentResultResetsBackoff() {
        val s = CaptureScheduler()
        s.onRead(1)
        s.onRead(1)
        assertEquals(12_000L, s.forceMs)
        s.onRead(1)
        assertEquals(CaptureScheduler.FORCE_MAX_MS, s.forceMs)  // 12초에서 멈춤
        s.onRead(2)
        assertEquals(CaptureScheduler.FORCE_MIN_MS, s.forceMs)
        s.onRead(2); s.onRead(2); s.onRead(2); s.onRead(2)
        assertEquals(CaptureScheduler.FORCE_MAX_MS, s.forceMs)
        s.reset(0)
        assertEquals(CaptureScheduler.FORCE_MIN_MS, s.forceMs)
    }

    @Test
    fun noBusyWhileRelearningAfterReset() {
        // 화면 전환 뒤 움직임 기억을 다시 배우는 동안(모든 캡처가 '움직임')은 바쁜 화면이 아니다 (검토: 첫 번역이 5초 늦었음)
        val s = CaptureScheduler()
        var t = 10_000L
        s.reset(t)
        repeat(4) { t += 400; s.shouldRead(t, true) }
        assertFalse(s.isBusy(t))
    }

    @Test
    fun confirmCaptureRightAfterChange() {
        val s = CaptureScheduler()
        var t = 10_000L
        s.shouldRead(t, true)
        s.nextDelay(t, 2000)
        // 그대로인 화면 몇 장 (사용자 간격 2초)
        repeat(2) {
            t += 2000
            assertFalse(s.shouldRead(t, false))
            assertEquals(2000L, s.nextDelay(t, 2000))
        }
        // 화면이 바뀜: 다음 캡처는 2초가 아니라 0.35초 뒤에 멈췄나 확인
        t += 1000
        assertFalse(s.shouldRead(t, true))
        assertEquals(CaptureScheduler.CONFIRM_MS, s.nextDelay(t, 2000))
        // 멈췄으면 바로 읽음 (예전: 바뀜 확인 2초 + 멈춤 확인 2초 뒤)
        t += CaptureScheduler.CONFIRM_MS
        assertTrue(s.shouldRead(t, false))
        assertEquals(2000L, s.nextDelay(t, 2000))
        // 상자 아래 원문이 바뀌며 화면도 움직이는 중일 때도 같음
        t += 3000
        s.textGone(t)
        assertFalse(s.shouldRead(t, true))
        assertEquals(CaptureScheduler.CONFIRM_MS, s.nextDelay(t, 2000))
        // 계속 움직이면 확인 캡처는 한 번만 (그 뒤로는 사용자 간격)
        t += CaptureScheduler.CONFIRM_MS
        assertFalse(s.shouldRead(t, true))
        assertEquals(2000L, s.nextDelay(t, 2000))
    }

    @Test
    fun motionGridForgetsByTime() {
        val a = FloatArray(4) { 100f }
        val b = FloatArray(4) { i -> if (i == 0) 160f else 100f }
        // 2초 간격에서 한 번 바뀐 칸은 바로 '늘 움직이는 칸'이 되지 않는다 (예전 비율이면 0.1이지만 시간 기준 알파는 0.41)
        val g = MotionGrid(4)
        g.changed(a, a, 0)
        g.changed(a, b, 2000)
        assertTrue("한 번 바뀐 칸을 무시함: ${g.value(0)}", g.value(0) < MotionGrid.IGNORE)
        // 쉬지 않고 움직이는 칸은 2초 간격에서도 결국 무시
        var t = 2000L
        repeat(20) { t += 2000; g.changed(if (it % 2 == 0) b else a, if (it % 2 == 0) a else b, t) }
        assertTrue("늘 움직이는 칸을 무시하지 않음: ${g.value(0)}", g.value(0) > MotionGrid.IGNORE)
        // 0.4초 간격이면 예전(한 번에 10%)과 같음
        val h = MotionGrid(4)
        h.changed(a, a, 0)
        h.changed(a, b, 400)
        assertEquals(0.1f, h.value(0), 0.002f)
        // 같은 시간이 지나면 간격과 상관없이 비슷하게 잊는다
        val fast = MotionGrid(4).apply { changed(a, b, 0); changed(a, b, 400); changed(a, b, 800) }
        val v0 = fast.value(0)
        var tt = 800L
        repeat(10) { tt += 400; fast.changed(a, a, tt) }   // 4초
        val slow = MotionGrid(4).apply { changed(a, b, 0); changed(a, b, 400); changed(a, b, 800) }
        slow.changed(a, a, 2800); slow.changed(a, a, 4800)  // 4초
        assertEquals(fast.value(0), slow.value(0), v0 * 0.02f)
        g.reset()
        assertEquals(0f, g.value(0))
    }

    /** 화면 녹화 방식: 우리 상자가 걸친 칸의 변화는 화면 변화로 세지 않지만, 기억은 갱신한다 */
    @Test
    fun motionGridMask() {
        val a = FloatArray(400) { 100f }
        val b = FloatArray(400) { i -> if (i < 10) 200f else 100f }
        val mask = BooleanArray(400) { it < 10 }
        assertTrue(MotionGrid(400).changed(a, b, 0))
        val g = MotionGrid(400)
        assertTrue(!g.changed(a, b, 0, mask))
        assertTrue(g.value(0) > 0f)
    }
}
