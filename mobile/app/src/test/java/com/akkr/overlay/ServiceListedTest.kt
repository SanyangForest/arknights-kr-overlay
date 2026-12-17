package com.akkr.overlay

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** 접근성 설정값에서 이 앱의 서비스 찾기 (이름을 줄여 적는 기기: 레노버 TB322FC에서 본 값). */
class ServiceListedTest {
    private val pkg = "com.akkr.overlay"
    private val cls = "com.akkr.overlay.ReaderService"

    @Test
    fun longAndShortNames() {
        assertTrue(serviceListed("com.akkr.overlay/com.akkr.overlay.ReaderService", pkg, cls))
        assertTrue(serviceListed("com.akkr.overlay/.ReaderService", pkg, cls))
        assertTrue(serviceListed("other.app/other.app.sub.ClickService:com.akkr.overlay/.ReaderService", pkg, cls))
    }

    @Test
    fun notListed() {
        assertFalse(serviceListed("", pkg, cls))
        assertFalse(serviceListed("null", pkg, cls))
        assertFalse(serviceListed("other.app/.ReaderService", pkg, cls))
        assertFalse(serviceListed("com.akkr.overlay/.OtherService", pkg, cls))
    }
}
