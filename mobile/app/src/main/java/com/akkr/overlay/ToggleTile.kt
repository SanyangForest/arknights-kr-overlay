package com.akkr.overlay

import android.app.PendingIntent
import android.content.Intent
import android.os.Build
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService

/**
 * 알림창 빠른 설정의 '명방 번역' 타일: 누르면 번역을 켜고 끈다 (앱 화면의 켜기/끄기와 같은 설정).
 * 게임 중에 앱으로 나가지 않고 끌 수 있다. 길게 누르면 앱 화면(MainActivity, QS_TILE_PREFERENCES)이 열린다.
 *
 * 켜고 끄는 설정은 접근성 방식(안드로이드 14+)의 ReaderService만 본다. 예전에는 접근성이 꺼져 있거나
 * 화면 녹화 방식(13 이하)이어도 '켬'으로 보여, 눌러도 아무 일이 없었다: 그때는 '접근성 꺼짐'·'앱에서 시작'으로
 * 보이고, 누르면 앱 화면을 연다.
 */
class ToggleTile : TileService() {
    override fun onStartListening() {
        super.onStartListening()
        update()
    }

    override fun onClick() {
        super.onClick()
        if (!ready()) {
            openApp()
            return
        }
        val prefs = getSharedPreferences(ReaderService.PREFS, MODE_PRIVATE)
        prefs.edit().putBoolean(ReaderService.KEY_ON, !prefs.getBoolean(ReaderService.KEY_ON, true)).apply()
        update()
    }

    /** 타일로 켜고 끌 수 있나: 접근성 방식이고 서비스가 붙어 있음 (타일과 서비스는 같은 프로세스) */
    private fun ready() = Build.VERSION.SDK_INT >= 34 && ReaderService.connected

    private fun openApp() {
        val i = Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        if (Build.VERSION.SDK_INT >= 34) {
            startActivityAndCollapse(PendingIntent.getActivity(this, 0, i, PendingIntent.FLAG_IMMUTABLE))
        } else {
            @Suppress("DEPRECATION")
            startActivityAndCollapse(i)
        }
    }

    private fun update() {
        val tile = qsTile ?: return
        val on = getSharedPreferences(ReaderService.PREFS, MODE_PRIVATE).getBoolean(ReaderService.KEY_ON, true)
        val (state, sub) = when {
            Build.VERSION.SDK_INT < 34 -> Tile.STATE_INACTIVE to "앱에서 시작"
            !ReaderService.connected -> Tile.STATE_INACTIVE to "접근성 꺼짐"
            on -> Tile.STATE_ACTIVE to "켬"
            else -> Tile.STATE_INACTIVE to "끔"
        }
        tile.label = "명방 번역"
        tile.state = state
        if (Build.VERSION.SDK_INT >= 29) tile.subtitle = sub
        tile.updateTile()
    }
}
