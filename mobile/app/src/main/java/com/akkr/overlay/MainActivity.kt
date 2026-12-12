package com.akkr.overlay

import android.Manifest
import android.app.Activity
import android.content.ComponentName
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.text.Editable
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import kotlin.concurrent.thread

/**
 * 시작 화면.
 *  안드로이드 14 이상 (접근성 방식): 접근성에서 이 앱을 켜면, 게임을 켤 때마다 알아서 번역. 여기서는 켜고 끄기만.
 *  그 아래 (화면 녹화 방식): 다른 앱 위에 표시 허용 → 번역 시작 → 화면 녹화 허용('전체 화면').
 *  업데이트: 켤 때마다 사전·앱 새 판을 확인해 사전은 패치로 바로 맞추고, 새 앱은 '업데이트 확인'으로 설치 (Updater).
 */
class MainActivity : Activity() {

    companion object {
        /** 새 앱 알림을 눌러 열었을 때: 바로 업데이트 */
        const val EXTRA_UPDATE = "update"

        // 화면 색: 게임 위 번역 상자처럼 어두운 바탕
        private val BG = Color.rgb(18, 20, 25)
        private val CARD = Color.rgb(32, 35, 43)
        private val BANNER = Color.rgb(96, 36, 36)
        private val TEXT = Color.rgb(236, 237, 241)
        private val DIM = Color.rgb(152, 156, 167)
        private val ACCENT = Color.rgb(255, 178, 56)
        private val GOOD = Color.rgb(96, 204, 124)
        private val BAD = Color.rgb(245, 98, 86)
    }

    private val a11yMode = Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE
    private lateinit var status: TextView
    private lateinit var start: Button
    private lateinit var banner: LinearLayout
    private lateinit var onSwitch: Switch
    private lateinit var a11yValue: TextView
    private lateinit var dictValue: TextView
    private lateinit var versions: TextView
    private lateinit var updateBtn: Button
    private lateinit var bar: ProgressBar
    private lateinit var updStatus: TextView
    @Volatile private var dictReady = false
    @Volatile private var dictFailed = false
    private var entries: Int? = null
    private var dictVer: String? = null
    private var dictBuilt: String? = null
    @Volatile private var checking = false
    @Volatile private var pendingApk: Updater.Info? = null

    private val listener = Updater.Listener { text, pct ->
        runOnUiThread {
            updStatus.text = text
            bar.visibility = View.VISIBLE
            bar.isIndeterminate = pct < 0
            if (pct >= 0) bar.progress = pct
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = BG
        window.navigationBarColor = BG
        val pad = dp(16f)
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, dp(28f), pad, dp(24f))
        }
        root.addView(text(getString(R.string.app_name), 24f, TEXT, bold = true))
        root.addView(text("명일방주 중국 서버 한국어 번역", 13f, DIM))

        // 업데이트 칸 (두 방식 공통)
        versions = text("", 13f, DIM)
        updateBtn = accentButton("업데이트 확인") { onUpdateClick() }
        bar = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply { max = 100; visibility = View.GONE }
        updStatus = text("", 13f, DIM)
        status = text("", 13f, DIM)

        if (a11yMode) {
            // 접근성이 꺼져 있으면 맨 위에 크게 (업데이트 뒤 꺼지기도 함)
            banner = card(BANNER).apply {
                addView(text("접근성이 꺼져 있어요", 16f, TEXT, bold = true))
                addView(text("접근성에서 '${getString(R.string.app_name)}'${objectParticle(getString(R.string.app_name))} " +
                    "켜야 게임 위에 번역이 뜹니다. (삼성: 접근성 → 설치된 앱)", 13f, TEXT))
                addView(accentButton("접근성 설정 열기") { startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)) })
                addView(plainButton("켜기가 회색으로 막혀 있으면: 제한된 설정 허용") {
                    startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName")))
                })
                addView(text("앱 정보 → 오른쪽 위 ⋮ → '제한된 설정 허용' 후 다시 켜세요.", 12f, TEXT))
            }
            root.addView(banner)

            // 상태: 번역 켜기/끄기, 접근성, 사전
            onSwitch = Switch(this).apply {
                setOnCheckedChangeListener { _, checked -> if (checked != isOn()) { setOn(checked); refresh() } }
            }
            a11yValue = text("", 15f, TEXT, bold = true)
            dictValue = text("", 15f, TEXT)
            root.addView(card().apply {
                addView(row("번역", onSwitch))
                addView(row("접근성", a11yValue))
                addView(row("사전", dictValue))
                addView(status)
            })

            // 설정: 글자 크기, 화면 읽기 간격, 박사 이름
            root.addView(settingsCard())
        } else {
            start = accentButton("2. 번역 시작") { requestCapture() }.apply { isEnabled = false }
            root.addView(card().apply {
                addView(status)
                addView(plainButton("1. 다른 앱 위에 표시 허용") { openOverlaySettings() })
                addView(start)
                addView(plainButton("번역 중지") {
                    startService(Intent(this@MainActivity, OverlayService::class.java).setAction(OverlayService.ACTION_STOP))
                    refresh()
                })
                addView(text("화면 녹화를 허용할 때 '전체 화면'을 고르세요.\n" +
                    "번역 상자 아래 글자가 바뀌면 그 상자가 사라지고, 화면이 멈추면 새로 번역합니다.\n" +
                    "알림을 누르면 번역이 멈춥니다.", 12f, DIM))
            })
            // 화면 녹화 방식도 같은 설정을 쓴다 (예전에는 접근성 방식 화면에만 있었음). 간격·이름은 번역을 다시 시작하면 적용
            root.addView(settingsCard())
        }
        // 알림 권한 (안드로이드 13+): 화면 녹화 방식의 번역 중 알림, 두 방식 모두의 '새 앱' 알림.
        // 예전에는 화면 녹화 방식에서만 물어서, 접근성 방식(14+)에서는 새 앱 알림이 소리 없이 버려졌다
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 2)

        root.addView(card().apply {
            addView(text("업데이트", 15f, TEXT, bold = true))
            addView(versions)
            addView(updateBtn)
            addView(bar)
            addView(updStatus)
        })
        if (a11yMode) {
            root.addView(card().apply {
                addView(text("도움말", 15f, TEXT, bold = true))
                addView(text(
                    "• 알림창 빠른 설정의 연필(편집) 버튼 → '명방 번역' 타일을 추가하면 게임 중에도 번역을 켜고 끌 수 있어요. " +
                        "타일을 길게 누르면 이 화면이 열려요.\n" +
                        "• 접근성을 켜 두면 명일방주를 켤 때마다 번역이 떠요.\n" +
                        "• 번역 상자는 불투명하지만 터치는 그대로 게임으로 넘어가요.", 13f, DIM))
            })
        }
        showVersions()
        Updater.addListener(listener)
        setContentView(ScrollView(this).apply { setBackgroundColor(BG); addView(root) })

        // 사전 준비 (처음 한 번: 사전을 받거나 APK 안의 것을 복사) → 업데이트 확인
        status.text = "사전 준비 중…"
        runCheck(manual = intent?.getBooleanExtra(EXTRA_UPDATE, false) == true)
    }

    private fun dp(v: Float) = (v * resources.displayMetrics.density).toInt()

    /** 설정 칸: 글자 크기, 화면 읽기 간격, 박사 이름 (두 방식 공통) */
    private fun settingsCard() = card().apply {
        addView(text("글자 크기", 15f, TEXT, bold = true))
        addView(chips(ReaderService.TEXT_SCALE_CHOICES.sorted(), ::textScalePct, { "$it%" }) { v ->
            getSharedPreferences(ReaderService.PREFS, MODE_PRIVATE).edit().putInt(ReaderService.KEY_TEXT_SCALE, v).apply()
        })
        addView(text("기본 100%. 새로 뜨는 번역부터 적용돼요.", 12f, DIM))
        addView(text("화면 읽기 간격", 15f, TEXT, bold = true).apply { setPadding(0, dp(14f), 0, 0) })
        addView(chips(ReaderService.INTERVAL_CHOICES, ::intervalMs, { seconds(it) }) { v ->
            getSharedPreferences(ReaderService.PREFS, MODE_PRIVATE).edit().putInt(ReaderService.KEY_INTERVAL, v).apply()
        })
        addView(text("기본 ${seconds(ReaderService.DEFAULT_INTERVAL_MS)}. 길수록 게임 부담이 줄고(버벅임↓), 번역은 조금 늦게 바뀌어요.", 12f, DIM))
        // 박사 이름 (선택): 대사에 이름이 나오는 문장을 찾고 번역에 그대로 넣는다. 공개 사전에는 이름을 넣지 않으므로
        // 비워 두면 그 자리를 '박사'로 보여 준다. 이 폰 안(앱 설정)에만 저장
        addView(text("박사 이름 (선택)", 15f, TEXT, bold = true).apply { setPadding(0, dp(14f), 0, 0) })
        addView(EditText(this@MainActivity).apply {
            setSingleLine()
            textSize = 15f
            setTextColor(TEXT)
            setHintTextColor(DIM)
            hint = "게임 속 내 이름"
            setText(getSharedPreferences(ReaderService.PREFS, MODE_PRIVATE).getString(ReaderService.KEY_NICKNAME, ""))
            addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
                override fun afterTextChanged(s: Editable?) {
                    getSharedPreferences(ReaderService.PREFS, MODE_PRIVATE).edit()
                        .putString(ReaderService.KEY_NICKNAME, s?.toString()?.trim().orEmpty()).apply()
                }
            })
        })
        addView(text("대사에 내 이름이 나올 때 번역에 넣어요. 비워 두면 '박사'로 나와요.", 12f, DIM))
    }

    /** 이름 뒤 '을/를': 마지막 글자에 받침이 있으면 '을' ('오버레이를') */
    private fun objectParticle(name: String): String {
        val c = name.lastOrNull() ?: return "을"
        if (c !in '가'..'힣') return "을"
        return if ((c - '가') % 28 == 0) "를" else "을"
    }

    private fun round(color: Int, radius: Float, stroke: Int = 0) = GradientDrawable().apply {
        setColor(color)
        cornerRadius = dp(radius).toFloat()
        if (stroke != 0) setStroke(dp(1f), stroke)
    }

    private fun text(s: CharSequence, size: Float, color: Int, bold: Boolean = false) = TextView(this).apply {
        text = s
        textSize = size
        setTextColor(color)
        if (bold) typeface = Typeface.DEFAULT_BOLD
        setPadding(0, dp(3f), 0, dp(3f))
    }

    /** 둥근 어두운 칸 (카드) */
    private fun card(color: Int = CARD) = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(16f), dp(12f), dp(16f), dp(12f))
        background = round(color, 14f)
        layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { topMargin = dp(12f) }
    }

    /** 왼쪽 이름, 오른쪽 값 한 줄 */
    private fun row(label: String, value: View) = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        setPadding(0, dp(4f), 0, dp(4f))
        addView(text(label, 15f, DIM), LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        addView(value)
    }

    private fun accentButton(label: String, onClick: () -> Unit) = Button(this).apply {
        text = label
        isAllCaps = false
        setTextColor(Color.rgb(30, 24, 12))
        typeface = Typeface.DEFAULT_BOLD
        background = round(ACCENT, 10f)
        setOnClickListener { onClick() }
        layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { topMargin = dp(8f) }
    }

    private fun plainButton(label: String, onClick: () -> Unit) = Button(this).apply {
        text = label
        isAllCaps = false
        setTextColor(TEXT)
        background = round(Color.TRANSPARENT, 10f, Color.argb(90, 255, 255, 255))
        setOnClickListener { onClick() }
        layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { topMargin = dp(8f) }
    }

    /** 고르는 버튼 줄: 지금 값은 강조색. 누르면 onPick 후 줄을 다시 칠함 */
    private fun chips(values: List<Int>, current: () -> Int, label: (Int) -> String, onPick: (Int) -> Unit): View {
        val line = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; setPadding(0, dp(6f), 0, dp(4f)) }
        val views = values.map { v ->
            TextView(this).apply {
                text = label(v)
                textSize = 14f
                gravity = Gravity.CENTER
                maxLines = 1
                setPadding(0, dp(7f), 0, dp(7f))
                // 한 줄에 똑같은 폭으로 (넘치면 오른쪽이 잘려 보였음)
                line.addView(this, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
                    if (v != values.last()) rightMargin = dp(5f)
                })
            }
        }
        fun paint() {
            val cur = current()
            views.forEachIndexed { i, tv ->
                val on = values[i] == cur
                tv.setTextColor(if (on) Color.rgb(30, 24, 12) else TEXT)
                tv.typeface = if (on) Typeface.DEFAULT_BOLD else Typeface.DEFAULT
                tv.background = if (on) round(ACCENT, 18f) else round(Color.TRANSPARENT, 18f, Color.argb(90, 255, 255, 255))
            }
        }
        views.forEachIndexed { i, tv -> tv.setOnClickListener { onPick(values[i]); paint() } }
        paint()
        return line
    }

    private fun seconds(ms: Int) = if (ms % 1000 == 0) "${ms / 1000}초" else "%.1f초".format(ms / 1000.0)

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (intent.getBooleanExtra(EXTRA_UPDATE, false)) runCheck(manual = true)
    }

    override fun onDestroy() {
        Updater.removeListener(listener)
        super.onDestroy()
    }

    /** 사전을 열어 문장 수·판 번호를 읽는다 (백그라운드 스레드). */
    private fun openDict(): Boolean {
        val r = runCatching {
            DictStore.open(this) { msg -> runOnUiThread { status.visibility = View.VISIBLE; status.text = msg } }.let { d ->
                try { Triple(d.count(), d.meta("dict_version"), d.meta("built")) } finally { d.close() }
            }
        }
        runOnUiThread {
            dictReady = r.isSuccess
            dictFailed = r.isFailure
            r.onSuccess { (n, v, b) -> entries = n; dictVer = v; dictBuilt = b }
            r.onFailure {
                status.visibility = View.VISIBLE
                status.text = "사전을 준비하지 못했어요. ${Updater.friendly(it)}\n('업데이트 확인'을 누르면 다시 받아요.)"
            }
            bar.visibility = View.GONE
            showVersions()
            refresh()
        }
        return r.isSuccess
    }

    private fun showVersions() {
        if (!::versions.isInitialized) return
        val dict = when {
            dictVer != null -> "${dictBuilt.orEmpty()} (판 $dictVer)"
            dictReady -> "${dictBuilt.orEmpty()} (판 번호 없음)"
            else -> "없음"
        }
        versions.text = "앱 ${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE}) · 사전 $dict"
    }

    private fun onUpdateClick() {
        val apk = pendingApk
        if (apk == null) {
            runCheck(manual = true)
            return
        }
        if (checking) return
        checking = true
        updateBtn.isEnabled = false
        thread {
            try { installApk(apk) } finally { checking = false; runOnUiThread { updateBtn.isEnabled = true } }
        }
    }

    /** 사전을 준비하고 업데이트를 확인한다. manual(버튼·알림)이면 전체 사전도 받고, 새 앱이 있으면 바로 받아 설치 화면을 연다. */
    private fun runCheck(manual: Boolean) {
        if (checking) return
        checking = true
        updateBtn.isEnabled = false
        // 누른 것이 바로 보이게 (확인 결과가 지난번과 같아도)
        updStatus.text = "업데이트 확인 중…"
        bar.visibility = View.VISIBLE
        bar.isIndeterminate = true
        thread {
            try {
                if (!dictReady && !openDict()) {
                    // 사전을 못 열면 확인도 못 함 ('확인 중…'이 그대로 남았음). 까닭은 위 상태 칸에 나옴
                    runOnUiThread { updStatus.text = "업데이트 확인 실패: 사전을 준비하지 못했어요 (위 안내를 보세요)" }
                    return@thread
                }
                val r = runCatching { Updater.check(this, manual) }
                val o = r.getOrNull()
                if (o != null && (o.kind == Updater.Kind.PATCHED || o.kind == Updater.Kind.FULL)) openDict()
                val at = java.text.DateFormat.getTimeInstance(java.text.DateFormat.SHORT).format(java.util.Date())
                runOnUiThread {
                    bar.visibility = View.GONE
                    updStatus.text = r.fold({ "${describe(it)}\n($at 확인)" },
                        { "업데이트 확인 실패: ${Updater.friendly(it, hasDict = dictReady)}" })
                }
                val apk = o?.info?.takeIf { it.apkNewer }
                pendingApk = apk
                if (apk != null) {
                    runOnUiThread { updateBtn.text = "앱 업데이트 (${apk.apkName}, ${size(apk.apk?.size ?: 0)})" }
                    if (manual) installApk(apk)
                }
            } finally {
                checking = false
                runOnUiThread { updateBtn.isEnabled = true }
            }
        }
    }

    private fun describe(o: Updater.Outcome): String {
        val s = when (o.kind) {
            Updater.Kind.NONE -> "최신 사전입니다."
            Updater.Kind.PATCHED -> "사전 패치 완료: 판 ${o.from} → ${o.to} (패치 ${size(o.bytes)}, ${"%.1f".format(o.millis / 1000.0)}초)"
            Updater.Kind.FULL -> "전체 사전을 받았습니다: 판 ${o.to} (${size(o.bytes)}, ${"%.1f".format(o.millis / 1000.0)}초)"
            Updater.Kind.NEED_FULL -> "새 사전(판 ${o.info.dictVersion})은 전체를 받아야 합니다 (${size(o.info.full.size)}). " +
                "와이파이에서 자동으로 받거나, '업데이트 확인'을 누르세요."
        }
        val note = if (o.note.isNotEmpty()) "\n(${o.note})" else ""
        val apk = if (o.info.apkNewer) "\n새 앱 ${o.info.apkName}이 있습니다." else ""
        return s + note + apk
    }

    /** 새 APK를 받아 설치 화면을 연다 (백그라운드 스레드). */
    private fun installApk(info: Updater.Info) {
        val r = runCatching { Updater.downloadApk(this, info) }
        runOnUiThread {
            bar.visibility = View.GONE
            r.onSuccess { f ->
                updStatus.text = if (Updater.install(this, f)) "설치 화면에서 '업데이트'를 누르세요."
                else "'이 출처의 앱 설치 허용'을 켠 뒤 '앱 업데이트'를 다시 누르세요."
            }
            r.onFailure { updStatus.text = "앱을 받지 못했어요. ${Updater.friendly(it)}" }
        }
    }

    private fun size(b: Long) = if (b < 1_000_000) "%.1fKB".format(b / 1000.0) else "%.0fMB".format(b / 1_000_000.0)

    private val pollA11y = Runnable { refresh() }
    private var visible = false

    override fun onPause() {
        super.onPause()
        visible = false
        if (::a11yValue.isInitialized) a11yValue.removeCallbacks(pollA11y)
    }

    override fun onResume() {
        super.onResume()
        visible = true
        refresh()
    }

    private fun isOn() = getSharedPreferences(ReaderService.PREFS, MODE_PRIVATE).getBoolean(ReaderService.KEY_ON, true)

    private fun textScalePct() = getSharedPreferences(ReaderService.PREFS, MODE_PRIVATE).getInt(ReaderService.KEY_TEXT_SCALE, 100)

    private fun intervalMs() =
        getSharedPreferences(ReaderService.PREFS, MODE_PRIVATE).getInt(ReaderService.KEY_INTERVAL, ReaderService.DEFAULT_INTERVAL_MS)

    private fun setOn(on: Boolean) {
        getSharedPreferences(ReaderService.PREFS, MODE_PRIVATE).edit().putBoolean(ReaderService.KEY_ON, on).apply()
    }

    /** 접근성 설정에서 이 앱의 서비스가 켜져 있나 */
    private fun a11yEnabled(): Boolean {
        val me = ComponentName(this, ReaderService::class.java).flattenToString()
        val list = Settings.Secure.getString(contentResolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES).orEmpty()
        return list.split(':').any { it.equals(me, ignoreCase = true) }
    }

    private fun refresh() {
        if (!::status.isInitialized) return
        if (a11yMode) {
            val a11y = a11yEnabled()
            banner.visibility = if (a11y) View.GONE else View.VISIBLE
            // 접근성은 켜져 있는데 서비스가 아직 붙지 않음 (막 켰거나, 서비스가 멈춤): 잠시 뒤 다시 봄
            val svc = ReaderService.connected
            a11yValue.text = when {
                !a11y -> "● 꺼짐"
                svc -> "● 켜짐"
                else -> "● 켜짐 (연결 기다리는 중)"
            }
            a11yValue.setTextColor(if (a11y && svc) GOOD else if (a11y) DIM else BAD)
            // 다시 보기는 하나만 (refresh가 여러 곳에서 불려 2초 확인이 겹겹이 돌았음), 앱 화면이 보일 때만
            a11yValue.removeCallbacks(pollA11y)
            if (a11y && !svc && !isFinishing && visible) a11yValue.postDelayed(pollA11y, 2000)
            onSwitch.isChecked = isOn()
            if (!dictReady) {
                dictValue.text = if (dictFailed) "없음" else "준비 중…"
                return
            }
            dictValue.text = "${"%,d".format(entries ?: 0)}문장"
            status.visibility = View.GONE
            return
        }
        if (!dictReady) return
        val overlayOk = Settings.canDrawOverlays(this)
        status.text = buildString {
            append("사전: ${"%,d".format(entries ?: 0)}문장\n")
            append("다른 앱 위에 표시: ${if (overlayOk) "허용됨" else "허용 필요"}\n")
            append("번역: ${if (OverlayService.running) "실행 중" else "꺼짐"}")
        }
        start.isEnabled = overlayOk && !OverlayService.running
    }

    private fun openOverlaySettings() {
        startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
    }

    private fun requestCapture() {
        val mpm = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        @Suppress("DEPRECATION")
        startActivityForResult(mpm.createScreenCaptureIntent(), 1)
    }

    @Deprecated("Activity 기본 API")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        @Suppress("DEPRECATION")
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != 1 || resultCode != RESULT_OK || data == null) return
        val intent = Intent(this, OverlayService::class.java)
            .putExtra(OverlayService.EXTRA_CODE, resultCode)
            .putExtra(OverlayService.EXTRA_DATA, data)
        startForegroundService(intent)
        status.postDelayed({ refresh() }, 800)
        // 게임으로 돌아가기 쉽게 홈 화면으로
        moveTaskToBack(true)
    }
}
