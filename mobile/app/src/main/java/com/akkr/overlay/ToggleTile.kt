package com.akkr.overlay

import android.service.quicksettings.Tile
import android.service.quicksettings.TileService

/**
 * 알림창 빠른 설정의 '명방 번역' 타일: 누르면 번역을 켜고 끈다 (앱 화면의 켜기/끄기와 같은 설정).
 * 게임 중에 앱으로 나가지 않고 끌 수 있다. 길게 누르면 앱 화면(MainActivity, QS_TILE_PREFERENCES)이 열린다.
 */
class ToggleTile : TileService() {
    override fun onStartListening() {
        super.onStartListening()
        update()
    }

    override fun onClick() {
        super.onClick()
        val prefs = getSharedPreferences(ReaderService.PREFS, MODE_PRIVATE)
        prefs.edit().putBoolean(ReaderService.KEY_ON, !prefs.getBoolean(ReaderService.KEY_ON, true)).apply()
        update()
    }

    private fun update() {
        val on = getSharedPreferences(ReaderService.PREFS, MODE_PRIVATE).getBoolean(ReaderService.KEY_ON, true)
        val tile = qsTile ?: return
        tile.state = if (on) Tile.STATE_ACTIVE else Tile.STATE_INACTIVE
        tile.label = "명방 번역"
        if (android.os.Build.VERSION.SDK_INT >= 29) tile.subtitle = if (on) "켬" else "끔"
        tile.updateTile()
    }
}
