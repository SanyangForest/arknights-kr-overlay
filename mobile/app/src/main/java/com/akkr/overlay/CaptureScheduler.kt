package com.akkr.overlay

import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.max
import kotlin.math.min

/**
 * 화면 읽기(캡처·OCR) 시간 규칙. 접근성 방식(ReaderService)에서 뺀 순수 클래스라 PC에서 시험한다 (CaptureSchedulerTest).
 * 시각은 모두 ms (기기에서는 SystemClock.uptimeMillis).
 *
 * 한 캡처마다 부르는 순서: [textGone]/[boxMoved] (상자 아래 원문 확인) → [shouldRead] → (읽었으면) [onRead] → [nextDelay].
 *
 * 예전 규칙(11-26)의 문제와 바꾼 것:
 *  - 전투처럼 화면이 쉬지 않고 움직여도 사이사이 한 장만 멈춰 보이면 바로 OCR이 돌아, 1분에 20번 넘게 화면 전체를 읽었다
 *    (CaptureSchedulerTest 움직임 80% 시뮬레이션). 최근 3초 캡처의 70% 넘게 움직였으면 '바쁜 화면'으로 보고 캡처 간격을 1초 이상으로,
 *    OCR은 지난 OCR에서 BUSY_OCR_MS가 지나야만 한다 (잠깐 멈춘 한 장으로 우회되지 않게).
 *    바쁜 화면은 움직인 비율이 절반 아래로 BUSY_HOLD_MS 동안 내려가야 풀린다: 1초 간격이면 3초 구간에 캡처가 세 장뿐이라
 *    멈춘 두 장만으로 풀려 그 틈에 0.4초 간격 OCR이 돌았음.
 *  - 멈춘 화면도 6초마다 꼬박꼬박 다시 읽었다: 읽은 결과가 직전과 같으면 강제 간격을 6→12→24→30초로 늘린다.
 *  - 사용자 간격이 길면(2초) 화면이 바뀐 뒤 번역이 뜨기까지 '바뀜 확인 2초 + 멈춤 확인 2초'가 걸렸다:
 *    변화를 처음 본 다음 캡처만 CONFIRM_MS 뒤에 한다.
 */
class CaptureScheduler {

    companion object {
        const val IDLE_AFTER_MS = 2000L       // 화면이 이만큼 그대로였으면 캡처 간격을 늘린다
        const val IDLE_INTERVAL_MS = 700L
        const val FORCE_MIN_MS = 6000L        // 바뀐 게 없어 보여도 이 시간마다 다시 읽음 (결과가 같으면 늘어남)
        // 상자 없는 자리에 작은 글(배지·툴팁)이 새로 떠도 화면 변화로 안 잡힐 수 있어 너무 늘리지 않는다 (30초는 검토에서 너무 김)
        const val FORCE_MAX_MS = 12_000L
        const val MAX_WAIT_MS = 1500L         // 화면이 계속 움직여도 이만큼 기다렸으면 읽음 (단 BUSY_OCR_MS 간격 안에서는 아님)
        const val BUSY_OCR_MS = 5000L         // 움직이는 중이거나 바쁜 화면이면 이 간격보다 자주 읽지 않는다
        const val BUSY_WINDOW_MS = 3000L      // '바쁜 화면'을 판단하는 최근 구간
        const val BUSY_RATIO = 0.7f           // 그 구간 캡처 중 움직인 비율이 이보다 크면 바쁜 화면
        const val BUSY_KEEP_RATIO = 0.5f      // 바쁜 화면이면 이 비율 이상인 동안 유지
        const val BUSY_HOLD_MS = 5000L        // 유지 조건을 마지막으로 만족한 뒤 이만큼 지나야 풀림
        const val BUSY_MIN_FRAMES = 3         // 캡처가 이보다 적으면 비율을 믿지 않음
        // 캡처 간격이 길면(2초) 3초 구간에 한두 장뿐이라 판단을 못 했다: 구간 밖이어도 최근 이만큼은 남겨 셈
        const val BUSY_KEEP_FRAMES = 4
        const val BUSY_INTERVAL_MS = 1000L    // 바쁜 화면의 캡처 간격 하한
        const val CONFIRM_MS = 350L           // 변화를 처음 본 뒤 '멈췄나' 확인 캡처
        // reset 뒤 이 시간은 바쁜 화면으로 판정하지 않는다: 움직임 기억(MotionGrid)도 함께 지워져 새 화면의 라이브2D·배경 효과
        // 칸을 다시 배우는 동안 모든 캡처가 '움직임'으로 잡혀, 평범한 메뉴에서도 첫 번역이 5초 늦어졌음 (검토 시뮬레이션)
        const val RELEARN_MS = 2000L
        private const val NEVER = Long.MIN_VALUE / 4
    }

    private var lastOcr = NEVER
    private var dirty = false                 // 화면이나 상자 아래 원문이 바뀌어 다시 읽을 거리가 있음
    private var dirtySince = NEVER
    private var lastChange = NEVER            // 화면이나 상자 아래 원문이 마지막으로 바뀐 때 (캡처 간격 정하기)
    private val recent = ArrayDeque<Pair<Long, Boolean>>()  // 최근 캡처 (시각, 움직였나)
    private var busyUntil = NEVER
    private var prevMoving = false
    private var changeSeen = false            // 이번 캡처에서 변화를 처음 봄 → 다음 캡처는 확인용으로 빨리
    private var readNow = false               // 이번 캡처에서 읽음
    private var lastSig: Int? = null
    private var resetAt = NEVER
    /** 지금 강제로 다시 읽는 간격 (같은 결과가 이어지면 늘어남) */
    var forceMs = FORCE_MIN_MS
        private set

    fun isBusy(now: Long) = now < busyUntil

    /** 상자 아래 원문이 바뀌어 상자를 치웠다: 다시 읽을 거리. */
    fun textGone(now: Long) {
        lastChange = now
        if (!dirty) {
            dirty = true
            dirtySince = now
            changeSeen = true
        }
    }

    /** 상자를 따라 옮기거나 기준만 새로 잡았다 (읽을 거리는 아니지만 화면은 바뀌는 중). */
    fun boxMoved(now: Long) {
        lastChange = now
    }

    /**
     * 캡처 한 장의 화면 변화(moving: 늘 움직이는 칸을 뺀 화면이 바뀌었나)를 보고 지금 OCR할지.
     * true면 읽은 것으로 친다.
     */
    fun shouldRead(now: Long, moving: Boolean): Boolean {
        recent.addLast(now to moving)
        while (recent.size > BUSY_KEEP_FRAMES && recent.first().first < now - BUSY_WINDOW_MS) recent.removeFirst()
        val ratio = recent.count { it.second }.toFloat() / recent.size
        val wasBusy = isBusy(now)
        if (now - resetAt >= RELEARN_MS && recent.size >= BUSY_MIN_FRAMES &&
            (if (wasBusy) ratio >= BUSY_KEEP_RATIO else ratio > BUSY_RATIO)) {
            busyUntil = now + BUSY_HOLD_MS
        }
        val busy = isBusy(now)
        if (moving) {
            lastChange = now
            if (!prevMoving) changeSeen = true
            if (!dirty) {
                dirty = true
                dirtySince = now
            }
        }
        prevMoving = moving
        val waited = now - lastOcr >= BUSY_OCR_MS
        val settled = dirty && (!moving || (now - dirtySince >= MAX_WAIT_MS && waited)) && (!busy || waited)
        if (!settled && now - lastOcr < forceMs) return false
        dirty = false
        lastOcr = now
        readNow = true
        return true
    }

    /** 읽은 결과의 서명(번역할 글 목록). 직전과 같으면 강제로 다시 읽는 간격을 두 배로, 다르면 처음으로. */
    fun onRead(sig: Int) {
        forceMs = if (sig == lastSig) min(forceMs * 2, FORCE_MAX_MS) else FORCE_MIN_MS
        lastSig = sig
    }

    /** 다음 캡처까지 기다릴 시간. userMs = 앱 화면의 '화면 읽기 간격'. */
    fun nextDelay(now: Long, userMs: Long): Long {
        val seen = changeSeen
        val read = readNow
        changeSeen = false
        readNow = false
        return when {
            isBusy(now) -> max(userMs, BUSY_INTERVAL_MS)
            seen && !read -> min(userMs, CONFIRM_MS)
            now - lastChange > IDLE_AFTER_MS -> max(userMs, IDLE_INTERVAL_MS)
            else -> userMs
        }
    }

    /** 화면 전환·게임 창이 사라짐·창 크기 바뀜: 움직임 기록과 늘려 둔 강제 간격을 처음으로 (지난 OCR 시각은 그대로). */
    fun reset(now: Long) {
        recent.clear()
        busyUntil = NEVER
        prevMoving = false
        changeSeen = false
        readNow = false
        dirty = false
        lastSig = null
        forceMs = FORCE_MIN_MS
        lastChange = now
        resetAt = now
    }
}

/**
 * 칸별 '자주 움직임' 기억: 라이브2D·배경 효과처럼 늘 움직이는 칸은 화면 변화로 치지 않는다.
 * 예전에는 캡처마다 10%씩 갱신해서 캡처 간격(0.4~2초, 바쁜 화면 1초)에 따라 잊는 속도가 다섯 배까지 달랐고,
 * 화면 전환·게임 창이 사라진 뒤에도 옛 화면의 기억이 남아 새 화면의 그 칸 변화를 무시했다.
 * 이제 잊는 속도는 지난 시간으로 정하고(0.4초 간격이면 예전과 같음), 한 번 움직였을 때 오르는 양은 GAIN_MAX까지만
 * (간격이 길 때 한 번 바뀐 칸을 바로 '늘 움직이는 칸'으로 보지 않게).
 */
class MotionGrid(size: Int) {
    companion object {
        private const val TAU_MS = 3800f      // 0.4초 간격에서 한 번에 10%씩 (예전 MOTION_ALPHA = 0.1)
        private const val GAIN_MAX = 0.15f
        private const val REF_MS = 400L
        const val IGNORE = 0.35f              // 이보다 자주 움직이는 칸은 화면 변화로 치지 않음
        private const val DIFF = 12f          // 칸 밝기가 이만큼 바뀌면 움직임

        /** 화면 대부분(60% 넘게)이 크게 바뀌었나 (늘 움직이는 칸도 포함해서 잼, PC판 SCENE_FRACTION과 같은 기준). */
        fun sceneChanged(a: FloatArray, b: FloatArray, mask: BooleanArray? = null): Boolean {
            // mask: 세지 않을 칸 (화면 녹화 방식의 우리 상자 자리: 상자가 뜨고 지는 것은 화면 전환이 아님)
            val cells = a.indices.filter { mask == null || !mask[it] }
            return cells.isNotEmpty() && cells.count { abs(a[it] - b[it]) > 25f } > cells.size * 0.6f
        }
    }

    private val m = FloatArray(size)
    private var last = Long.MIN_VALUE

    fun reset() {
        m.fill(0f)
        last = Long.MIN_VALUE
    }

    /** 칸별 기억 값 (시험용). */
    fun value(i: Int) = m[i]

    /**
     * 화면이 바뀌었나 (늘 움직이는 칸은 빼고 봄). 칸별 기억도 갱신한다.
     * mask: 세지 않을 칸 (화면 녹화 방식은 캡처에 우리 번역 상자가 찍히므로 상자가 걸친 칸). 기억은 그 칸도 갱신한다.
     */
    fun changed(a: FloatArray, b: FloatArray, now: Long, mask: BooleanArray? = null): Boolean {
        val dt = if (last == Long.MIN_VALUE) REF_MS else (now - last).coerceIn(0L, 60_000L)
        last = now
        val keep = exp(-dt / TAU_MS)
        val gain = min(1f - keep, GAIN_MAX)
        var total = 0f
        var n = 0
        var big = 0
        for (i in a.indices) {
            val d = abs(a[i] - b[i])
            m[i] = m[i] * keep + (if (d > DIFF) gain else 0f)
            if (m[i] > IGNORE || (mask != null && mask[i])) continue
            total += d
            n++
            if (d > DIFF) big++
        }
        return n > 0 && (total / n > 2f || big > maxOf(2f, n * 0.01f))
    }
}
