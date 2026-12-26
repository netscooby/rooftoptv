package com.netscooby.rooftoptv

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.view.KeyEvent
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import com.netscooby.rooftoptv.guide.startupChannel
import com.netscooby.rooftoptv.guide.GuideFilter
import com.netscooby.rooftoptv.guide.GuideFilterPreferences
import kotlinx.coroutines.channels.Channel as CoroutineChannel
import kotlinx.coroutines.withTimeoutOrNull
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.Player
import androidx.media3.common.Timeline
import androidx.media3.exoplayer.DefaultLoadControl
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.exoplayer.upstream.DefaultLoadErrorHandlingPolicy
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.util.UUID
import java.util.Locale

enum class Screen { LOADING, LOAD_FAILED, CONNECT, MAIN }
enum class Section { TOP, LIST, BAR }
enum class Layer { MAIN, RECS, GUIDE, MULTI }
enum class PlayMode { LIVE, REC }

/** Top row of the main screen: indexes 0..2 are channel filters, the rest open other screens. */
val FILTER_NAMES = listOf("All", "Favorites", "HD Only")
const val TOP_GUIDE = 0       // top row: Guide, Recordings
const val TOP_RECS = 1
const val TOP_SET = 2
const val TOP_FILTER0 = 3     // second row: filters (topSel = TOP_FILTER0 + filter)
const val GUIDE_SPAN_MIN = 150
/** Fixed button bar at the top of the guide: time jumps, channel filter, program search, close. */
/** Guide button bar, two lines: indexes 0..6 = time jumps, 7..12 = filters / Type / Search / close. */
val GUIDE_HEAD = listOf("-24h", "-12h", "-3h", "Now", "+3h", "+12h", "+24h", "All", "Favorites", "HD", "Type", "Search", "✕")
const val GUIDE_LINE2 = 7
/** Program types the server puts on guide rows (field c) and the names shown in the Type menu. */
val GUIDE_TYPE_COLOR = mapOf("movie" to 0xFF6A3D9AL, "sports" to 0xFF2E7D32L, "news" to 0xFF1565C0L, "kids" to 0xFFD9701AL, "reality" to 0xFFAD1457L,
    "comedy" to 0xFF9A7B00L, "docs" to 0xFF00796BL, "drama" to 0xFF6D4C41L, "talk" to 0xFF455A64L)
val GUIDE_TYPES = listOf("movie" to "Movies", "sports" to "Sports", "news" to "News", "kids" to "Kids", "reality" to "Reality",
    "comedy" to "Comedy", "docs" to "Documentary", "drama" to "Drama", "talk" to "Talk & variety")

val POST_LABELS = listOf("No extra time", "+5 minutes", "+15 minutes", "+30 minutes", "+1 hour")
val POST_MINUTES = listOf(0, 5, 15, 30, 60)

/** One program found by the guide search. */
class SearchHit(val ch: Channel, val p: Program)

/** swatches: optional ARGB color per option (0 = none), drawn as a small square before the text (the Type menu uses it as a legend). */
class Dialog(val title: String, val body: String, val options: List<String>, val autoCloseMs: Long = 0, val swatches: List<Long> = emptyList(), val notices: Boolean = false, val onPick: (Int) -> Unit)

/** One Multiview tile with its own player and viewer lease. */
class MvWin(val id: Int, guide: String, val player: ExoPlayer, val usesMainPlayer: Boolean = false) {
    var guide by mutableStateOf(guide)
    var owner by mutableStateOf<LivePlayback?>(null)
    val loading: Boolean get() = owner?.loading == true
    var captionChoice by mutableStateOf("off")
    val cc: Boolean get() = captionChoice != "off"
}

/** Player tuned for flaky Wi-Fi: more load retries before giving up, and Wi-Fi/CPU wake locks while playing. */
@androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)
fun buildPlayer(ctx: Context, backBufferSec: Int = 0): ExoPlayer =
    ExoPlayer.Builder(ctx, PlaybackRenderers(ctx))
        .setLoadControl(
            DefaultLoadControl.Builder()
                // keep this many seconds already played so short rewinds are served from memory (0 = off); the value comes from the server config
                .setBackBuffer(backBufferSec.coerceIn(0, 180) * 1000, backBufferSec > 0)
                .build()
        )
        .setMediaSourceFactory(DefaultMediaSourceFactory(ctx).setLoadErrorHandlingPolicy(DefaultLoadErrorHandlingPolicy(8)))
        .build()
        .apply {
            setWakeMode(C.WAKE_MODE_NETWORK)
            installCaptionSelection(this)
            applyPlaybackQuality(this, PlaybackQuality.saved(ctx.getSharedPreferences("rooftoptv", Context.MODE_PRIVATE).getString("playbackQuality", null)))
        }

/**
 * UI state + key handling. This is a port of the layer/cursor logic in web/index.html:
 * no Compose focus traversal, the Activity forwards every key here and the UI just draws the state.
 */
class Controller(private val ctx: Context, private val allowStartupAutoplay: Boolean = true) {
    private val prefs = ctx.getSharedPreferences("rooftoptv", Context.MODE_PRIVATE)
    private val sourcePreferences = SourcePreferences(prefs)
    internal var sources by mutableStateOf(sourcePreferences.read())
        private set
    var sourceName by mutableStateOf(sourcePreferences.active()?.name.orEmpty())
    private var editingSource: String? = sourcePreferences.activeId()
    private var connectJob: Job? = null
    private var connectAttempt = 0
    var playbackMode by mutableStateOf(PlaybackMode.saved(prefs.getString("playbackMode", null),
        ctx.resources.configuration.uiMode and android.content.res.Configuration.UI_MODE_TYPE_MASK == android.content.res.Configuration.UI_MODE_TYPE_TELEVISION))
        private set
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var sourceScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val handler = Handler(Looper.getMainLooper())
    private val sid = prefs.getString("sid", null) ?: UUID.randomUUID().toString().replace("-", "").take(16).also {
        prefs.edit().putString("sid", it).apply()
    }

    // Standard developer logging; no persistent recent-events menu/history.
    fun log(msg: String) { android.util.Log.i("RooftopTV", msg) }

    var api: Api? = null
    var maxWindows = 4
    private var backBufferNew = 0
    var playbackQuality by mutableStateOf(PlaybackQuality.saved(prefs.getString("playbackQuality", null)))
        private set
    var captionChoice by mutableStateOf(prefs.getString("captionChoice", "off") ?: "off")
        private set
    val ccOn: Boolean get() = captionChoice != "off"
    var timeText by mutableStateOf("")      // "LIVE", "-4:12" (behind live) or "12:30 / 45:00" for recordings
    val timeLive get() = timeText == "LIVE"
    private val playbackClock = PlaybackClock()
    var screen by mutableStateOf(if (prefs.getString("server", null) != null) Screen.LOADING else Screen.CONNECT)
    var layer by mutableStateOf(Layer.MAIN)
    var serverText by mutableStateOf(sourcePreferences.active()?.address ?: "http://")
    var connectError by mutableStateOf("")
    var connecting by mutableStateOf(false)
    var guideStatus by mutableStateOf("")
        private set
    var startupAutoplay by mutableStateOf(prefs.getBoolean("playLastChannel", false))
        private set
    val rememberedChannel get() = api?.let { prefs.getString("lastPlayed:${it.base}", null) }
    private var recentHistory by mutableStateOf<List<String>>(emptyList())
    val recentChannels get() = previousChannels(recentHistory, current).mapNotNull { number -> channels.firstOrNull { it.guide == number } }
    private var guideJob: Job? = null
    private val guideRefresh = CoroutineChannel<Unit>(CoroutineChannel.CONFLATED)
    private var dvrJob: Job? = null
    private var autoStartPending = true
    var foreground by mutableStateOf(false)
        private set
    private var rememberedChannelKey: Pair<String, String>? = null
    var firstFrame by mutableStateOf(false)
        private set

    var channels = mutableStateListOf<Channel>()
    var guide by mutableStateOf<Map<String, List<Program>>>(emptyMap())
    private val guideFilterPreferences = GuideFilterPreferences(prefs)
    var filter by mutableStateOf(guideFilterPreferences.read().ordinal)
    internal fun setGuideChannelFilter(next: GuideFilter) {
        filter = next.ordinal
        guideFilterPreferences.save(next)
    }
    var topSel by mutableStateOf(0)
    var visible = mutableStateListOf<Channel>()
    var section by mutableStateOf(Section.LIST)
    var cursor by mutableStateOf(0)          // index into visible
    var current by mutableStateOf<String?>(null)
    var message by mutableStateOf("")
    var toast by mutableStateOf("")
    var fullscreen by mutableStateOf(false)
    var barVisible by mutableStateOf(false)
    var barSel by mutableStateOf(0)
    var playing by mutableStateOf(false)
    var videoRect by mutableStateOf<androidx.compose.ui.geometry.Rect?>(null)
    var playMode by mutableStateOf(PlayMode.LIVE)
    var recItem by mutableStateOf<DvrItem?>(null)
    private var commercialJob: Job? = null
    private var commercialOwner: Any? = null
    private var commercialMarkers: List<CommercialMarker> = emptyList()
    private val dismissedCommercials = mutableSetOf<String>()
    var currentCommercial by mutableStateOf<CommercialMarker?>(null)
        private set

    private fun updateCommercial() {
        val position = player.currentPosition / 1000.0
        currentCommercial = if (playMode == PlayMode.REC && player.playerError == null)
            commercialMarkers.firstOrNull { position >= it.start && position < it.end && it.id !in dismissedCommercials }
        else null
    }

    fun commercialAction(skip: Boolean) {
        updateCommercial()
        val block = currentCommercial ?: return
        if (barVisible || playMode != PlayMode.REC) return
        if (skip) {
            val end = (block.end * 1000).toLong()
            if (player.duration <= 0 || end >= player.duration || !player.isCommandAvailable(Player.COMMAND_SEEK_IN_CURRENT_MEDIA_ITEM)) {
                showToast("Commercial end is not seekable yet"); return
            }
            player.seekTo(end)
        } else dismissedCommercials.add(block.id)
        updateCommercial()
    }

    // dialog
    var dlg by mutableStateOf<Dialog?>(null)
    var dlgSel by mutableStateOf(0)

    // recordings screen
    var dvr by mutableStateOf<Dvr?>(null)
    var dvrLoading by mutableStateOf(false)
        private set
    var dvrError by mutableStateOf("")
        private set
    var dvrActionPending by mutableStateOf(false)
        private set
    var dvrActionError by mutableStateOf("")
        private set
    private var recordingReportFinish: Job? = null
    private var seekGrowingRecordingStart = false
    private var recordingApi: Api? = null
    var recTab by mutableStateOf(0)           // 0 = Recorded, 1 = Scheduled
    var recInTabs by mutableStateOf(false)
    var recCursor by mutableStateOf(0)
    private var recsJob: Job? = null

    val recRows: List<DvrItem>
        get() {
            val all = dvr?.items ?: return emptyList()
            return if (recTab == 0) all.filter { it.status != "scheduled" }.sortedByDescending { it.start }
            else all.filter { it.status == "scheduled" }.sortedBy { it.start }
        }

    /** True while something is playing: the Activity then keeps the screen on so the TV's screensaver doesn't start. */
    val keepAwake: Boolean
        get() = screen == Screen.MAIN && (current != null || playMode == PlayMode.REC || mvWins.isNotEmpty())

    val barButtons: List<String>
        get() = when {
            playMode == PlayMode.REC -> listOf("-5m", "-15s", "Play/Pause", "Stop", "+30s", "+5m", "CC")
            fullscreen -> listOf("-5m", "-15s", "Play/Pause", "Stop", "+30s", "+5m", "Live", "Record", "CC", "Quality", "Multiview", "Guide")
            else -> listOf("-5m", "-15s", "Play/Pause", "Stop", "+30s", "+5m", "Live", "Record", "CC", "Quality", "Multiview", "Fullscreen")
        }

    private fun playIndex(): Int = barButtons.indexOf("Play/Pause").coerceAtLeast(0)

    /** The recording in progress for the channel that is playing, if any (drives the Record button state). */
    val recordingCurrent: DvrItem?
        get() {
            val g = current ?: return null
            val now = System.currentTimeMillis() / 1000
            // a recording just started from the player is "scheduled" with start <= now for up to ~2 s before the server's scheduler
            // flips it to "recording"; count it as active right away (same rule as the web UI)
            return dvr?.items?.firstOrNull { it.guide == g && (it.status == "recording" || (it.status == "scheduled" && it.start <= now)) }
        }

    private val singlePlayerListener: Player.Listener = object : Player.Listener {
            override fun onIsPlayingChanged(isPlaying: Boolean) { playing = isPlaying }
            override fun onRenderedFirstFrame() { firstFrame = true }
            override fun onMediaItemTransition(mediaItem: MediaItem?, reason: Int) { firstFrame = false }
            override fun onPlaybackStateChanged(state: Int) {
                liveBuffering = state == Player.STATE_BUFFERING
                if (state == Player.STATE_READY && playMode == PlayMode.REC && seekGrowingRecordingStart) {
                    // Growing HLS can open at its live default while preparing. Seek after preparation,
                    // while playback is still paused, so Watch From Start uses the loaded window.
                    seekGrowingRecordingStart = false
                    if (player.isCommandAvailable(Player.COMMAND_SEEK_IN_CURRENT_MEDIA_ITEM)) player.seekTo(0)
                    player.play()
                }
                if (state == Player.STATE_ENDED && unifiedUi && playMode == PlayMode.REC) {
                    leaveRecPlayback(completed = true)
                    showToast("Playback finished")
                }
                if (state == Player.STATE_BUFFERING || state == Player.STATE_ENDED) log("player " + (if (state == Player.STATE_ENDED) "ended" else "buffering"))
            }
            override fun onPlayerError(error: androidx.media3.common.PlaybackException) {
                log("player error " + error.errorCodeName + ": " + (error.message ?: ""))
                if (playMode == PlayMode.REC) {
                    message = "Playback error: " + (error.message ?: "unknown")
                    recoverySel = 0
                }
            }
    }
    private val singleBackBufferSec = prefs.getInt("backBufferSec", 0).coerceIn(0, 180)
    private var playerBackBufferSec = singleBackBufferSec
    var player by mutableStateOf(buildPlayer(ctx, singleBackBufferSec).apply {
        playWhenReady = true
        applyCaptionChoice(this, captionChoice)
        addListener(singlePlayerListener)
        addListener(playbackClock)
    })
        private set

    private fun replaceMainPlayer(next: ExoPlayer, backBufferSec: Int) {
        player.removeListener(singlePlayerListener)
        player.removeListener(playbackClock)
        player.release()
        player = next
        playerBackBufferSec = backBufferSec
        next.addListener(singlePlayerListener)
        next.addListener(playbackClock)
        firstFrame = false
        playbackClock.reset()
    }

    private fun restoreSingleBackBuffer() {
        if (playerBackBufferSec == singleBackBufferSec) return
        replaceMainPlayer(buildPlayer(ctx, singleBackBufferSec), singleBackBufferSec)
        applyCaptionChoice(player, captionChoice)
    }

    private val watchGate = WatchGate()
    private var liveOwner by mutableStateOf<LivePlayback?>(null)
    val liveDiagnosticsApi: Api? get() = liveOwner?.api
    val liveRecovery: RecoveryState? get() = liveOwner?.notice
    val liveRecoveryTitle: String get() = liveOwner?.recoveryTitle.orEmpty()
    val liveRecoveryError: String get() = liveOwner?.error.orEmpty()
    val liveLoading: Boolean get() = liveOwner?.loading == true
    val connectingChannelNumber: String? get() = liveOwner?.takeIf { it.loading }?.guide
    val liveReady: Boolean get() = liveOwner?.verified == true
    var liveBuffering by mutableStateOf(false)
        private set
    var recoverySel by mutableStateOf(0)
        private set
    private var pingJob: Job? = null   // recording playback progress only
    private var toastJob: Job? = null

    // ------------------------------------------------------------ time indicator
    private fun updateTime() {
        updateCommercial()
        timeText = playbackClock.label(player, recording = playMode == PlayMode.REC)
        val seekable = playMode == PlayMode.REC && player.duration > 0 &&
            player.isCommandAvailable(Player.COMMAND_SEEK_IN_CURRENT_MEDIA_ITEM)
        if (recordingSeekable != seekable) {
            val selected = unifiedBarButtons.getOrNull(barSel)
            recordingSeekable = seekable
            if (unifiedUi && playMode == PlayMode.REC && barVisible) {
                val buttons = unifiedBarButtons
                barSel = selected?.let(buttons::indexOf)?.takeIf { it >= 0 } ?: buttons.indexOf("Play/Pause")
            }
        }
    }

    private var dvrTick = 0

    init {
        scope.launch {
            while (isActive) {
                delay(500)
                if (layer != Layer.MULTI) {
                    updateTime()
                    observeLivePlayback()
                }
                if (++dvrTick % 30 == 0 && api != null &&
                    (current != null || playMode == PlayMode.REC || unifiedUi && foreground &&
                        dvr?.items?.any { it.status == "scheduled" && it.start <= System.currentTimeMillis() / 1000 } == true)
                ) refreshDvr()
            }
        }
    }

    // ------------------------------------------------------------ connect / data
    fun start() {
        if (unifiedUi) startupDeadline = SystemClock.elapsedRealtime() + STARTUP_SPLASH_MS
        if (prefs.getString("server", null) != null) connect()
        else if (unifiedUi) {
            screen = Screen.LOADING
            scope.launch {
                delay(STARTUP_SPLASH_MS)
                screen = Screen.CONNECT
            }
        }
    }

    fun onForeground() { foreground = true; log("app in foreground") }

    fun saveStartupAutoplay(enabled: Boolean) {
        startupAutoplay = enabled
        prefs.edit().putBoolean("playLastChannel", enabled).apply()
    }

    val canResumeViewing: Boolean get() = liveOwner != null && liveRecovery != RecoveryState.FAILED

    fun watchFromGuide(channel: String, startup: Boolean = false) {
        enterFullscreen(true)
        if (current == channel && liveRecovery == RecoveryState.FAILED) retryRecovery()
        else tune(channel, singleStartupAttempt = startup)
    }

    fun resumeFromGuide() {
        if (canResumeViewing) enterFullscreen(true)
    }

    fun showPhoneLive() {
        if (liveOwner != null) enterFullscreen(true)
    }

    fun showUnifiedGuide() = enterFullscreen(false)

    fun stopFromGuide() {
        if (playMode == PlayMode.REC) leaveRecPlayback()
        else { showUnifiedGuide(); stopPlayback() }
    }
    fun showUnifiedControls() {
        showBar()
        barSel = unifiedBarButtons.indexOf("Play/Pause").coerceAtLeast(0)
    }
    fun showPhoneControls() {
        showUnifiedControls()
        schedulePhoneControlsHide()
    }

    fun activatePhoneControl(label: String) {
        val index = unifiedBarButtons.indexOf(label)
        if (index >= 0) activateUnifiedBar(index)
        schedulePhoneControlsHide()
    }

    private fun schedulePhoneControlsHide() {
        handler.removeCallbacks(hideBar)
        if (barVisible && player.playWhenReady) handler.postDelayed(hideBar, 10_000L)
    }

    fun hideUnifiedControls() {
        barVisible = false
        handler.removeCallbacks(hideBar)
    }
    fun refreshUnifiedGuide() { guideRefresh.trySend(Unit) }
    fun changeUnifiedServer() {
        showUnifiedGuide()
        if (mvWins.isNotEmpty()) stopUnifiedMultiview()
        if (playMode == PlayMode.REC) leaveRecPlayback() else stopPlayback()
        editSource(sourcePreferences.activeId())
        connectError = ""
        screen = Screen.CONNECT
    }

    fun editSource(id: String?) {
        if (connecting) return
        editingSource = id
        val source = sources.firstOrNull { it.id == id }
        serverText = source?.address ?: "http://"
        sourceName = source?.name.orEmpty()
        connectError = ""
    }

    fun selectSource(id: String) {
        editSource(id)
        connect()
    }

    fun discardSourceEdit() = editSource(sourcePreferences.activeId())

    fun saveSource(): Boolean {
        if (connecting) return false
        try {
            val address = SourcePreferences.address(serverText)
            sourcePreferences.save(SavedSource(address, sourceName), editingSource)
            sources = sourcePreferences.read()
            return true
        } catch (e: IllegalArgumentException) { connectError = e.message.orEmpty(); return false }
    }

    fun removeSource(id: String) {
        if (connecting || isActiveSource(id)) return
        sourcePreferences.remove(id)
        sources = sourcePreferences.read()
        if (editingSource == id) editSource(null)
    }

    fun isActiveSource(id: String) = id == sourcePreferences.activeId()

    fun closeSources() {
        connectAttempt++
        connectJob?.cancel()
        connecting = false
        discardSourceEdit()
        if (api == null) connectError = "Select a source to connect."
        showUnifiedGuide()
        screen = if (api != null) Screen.MAIN else Screen.LOAD_FAILED
        if (api != null && !unifiedUi) openGuide()
    }
    val unifiedBarButtons get() = when {
        playMode != PlayMode.REC -> barButtons
        !recordingSeekable -> listOf("Play/Pause", "Stop", "CC")
        else -> listOf("−30m", "-5m", "-15s", "Play/Pause", "+30s", "+5m", "+30m", "Stop", "CC")
    }
    fun moveUnifiedBar(step: Int) {
        barSel = (barSel + step).coerceIn(0, unifiedBarButtons.lastIndex)
        touchBar()
    }
    fun activateUnifiedBar(index: Int = barSel.coerceAtMost(unifiedBarButtons.lastIndex)) {
        when (val label = unifiedBarButtons.getOrNull(index)) {
            "Guide" -> showUnifiedGuide()
            "Stop" -> if (playMode == PlayMode.REC) stopUnifiedRecordingPlayback() else stopFromGuide()
            "Multiview" -> enterUnifiedMultiview()
            null -> Unit
            else -> {
                barSel = index
                barPress(label)
            }
        }
    }
    val unifiedRecoveryButtons get() = if (playMode == PlayMode.REC) listOf("Retry", "Recording Details")
    else if (liveRecovery == RecoveryState.FAILED)
        listOf("Retry", "Back to Guide", "Stop") else listOf("Back to Guide", "Stop")
    fun moveUnifiedRecovery(right: Boolean) {
        recoverySel = (recoverySel + if (right) 1 else -1).coerceIn(0, unifiedRecoveryButtons.lastIndex)
    }
    fun activateUnifiedRecovery(index: Int = recoverySel) {
        when (unifiedRecoveryButtons.getOrNull(index)) {
            "Retry" -> if (playMode == PlayMode.REC) retryUnifiedRecording() else retryRecovery()
            "Recording Details" -> stopFromGuide()
            "Back to Guide" -> showUnifiedGuide()
            "Stop" -> stopFromGuide()
        }
    }
    fun unifiedDialogKey(event: KeyEvent): Boolean {
        if (dlg?.notices == true) return false // The notices window owns Compose focus/scrolling.
        val key = event.keyCode
        val select = key == KeyEvent.KEYCODE_DPAD_CENTER || key == KeyEvent.KEYCODE_ENTER || key == KeyEvent.KEYCODE_NUMPAD_ENTER
        if (key == KeyEvent.KEYCODE_BACK || key == KeyEvent.KEYCODE_ESCAPE) return false
        if (event.action == KeyEvent.ACTION_DOWN && (!select || event.repeatCount == 0)) return dialogKey(key, select)
        return select || key in KeyEvent.KEYCODE_DPAD_UP..KeyEvent.KEYCODE_DPAD_RIGHT
    }

    private fun observeLivePlayback() {
        val owner = liveOwner ?: return
        if (!owner.verified || !firstFrame) return
        val key = owner.api.base to owner.guide
        if (rememberedChannelKey != key) {
            rememberedChannelKey = key
            prefs.edit().putString("lastPlayed:${owner.api.base}", owner.guide).apply()
            recentHistory = rememberSuccessfulChannel(recentHistory, owner.guide)
            prefs.edit().putString("recentChannels:${owner.api.base}", recentHistory.joinToString(",")).apply()
        }
    }

    fun connect() {
        if (connecting) return
        val address = try { SourcePreferences.address(serverText) }
            catch (e: IllegalArgumentException) { connectError = e.message.orEmpty(); return }
        val source = SavedSource(address, sourceName)
        val original = editingSource
        val a = Api(address, sid, playbackMode)
        val initializeGuide = unifiedUi
        if (initializeGuide) screen = Screen.LOADING
        connecting = true; connectError = ""
        val attempt = ++connectAttempt
        connectJob = scope.launch {
            try {
                val (info, list, initialGuide) = withContext(Dispatchers.IO) {
                    Triple(a.info(), a.lineup(), if (initializeGuide) a.guide() else null)
                }
                if (initializeGuide) delay((startupDeadline - SystemClock.elapsedRealtime()).coerceAtLeast(0L))
                // Stop/report against the old API before publishing the new active source.
                if (mvWins.isNotEmpty()) stopUnifiedMultiview()
                endRecPlaybackReport()
                stopPlayback()
                sourceScope.cancel()
                sourceScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
                liveRecordPending = false
                playMode = PlayMode.LIVE; recItem = null; recordingSeekable = false
                seekGrowingRecordingStart = false
                guideJob?.cancel(); dvrJob?.cancel(); recsJob?.cancel(); searchJob?.cancel()
                dlg = null; picker = null; searchOpen = false; searchHits = emptyList(); searchText = ""; searchTotal = 0
                layer = Layer.MAIN; fullscreen = false; barVisible = false
                handler.removeCallbacks(hideBar); handler.removeCallbacks(dlgTimeout); handler.removeCallbacks(mvBackReset)
                mvBackArmed = false
                guideFromFs = false; mvGuide = false; mvFullId = null
                cursor = 0; topSel = 0; gHead = false; gHeadSel = 0
                gRow = 0; gProg = 0; gStart = 0; gType = ""; gTypeChans = emptySet()
                recCursor = 0; recTab = 0; recInTabs = false
                message = ""; toastJob?.cancel(); toast = ""; timeText = ""
                dvrError = ""; dvrActionError = ""; dvrActionPending = false; dvrLoading = false
                rememberedChannelKey = null
                backBufferNew = info.optInt("back_buffer_s", 0)
                api = a
                recentHistory = prefs.getString("recentChannels:${a.base}", "").orEmpty().split(',').filter(String::isNotBlank).distinct().take(6)
                maxWindows = info.optInt("max_windows", 4)
                guideJob?.cancel()
                dvrJob?.cancel()
                guide = initialGuide?.channels.orEmpty()
                dvr = null
                guideUpdated = initialGuide?.updated ?: 0L
                guideStatus = if (initializeGuide) listingsStatus() else "Loading guide…"
                prefs.edit().putInt("backBufferSec", backBufferNew).apply()   // used when the player is built at the next app start
                sourcePreferences.save(source.copy(address = a.base), original, activate = true)
                sources = sourcePreferences.read()
                serverText = a.base
                channels.clear(); channels.addAll(list.map { it.copy(icon = initialGuide?.icons?.get(it.guide).orEmpty()) })
                screen = Screen.MAIN
                section = Section.LIST
                applyFilter(prefs.getString("lastChannel:${a.base}", null) ?: rememberedChannel)
                guideLoop(a, refreshFirst = !initializeGuide)
                refreshDvr()
                if (autoStartPending) {
                    autoStartPending = false
                    val last = rememberedChannel
                    startupChannel(foreground && unifiedUi && allowStartupAutoplay && startupAutoplay, last, list)
                        ?.let { watchFromGuide(it, startup = true) }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (initializeGuide) delay((startupDeadline - SystemClock.elapsedRealtime()).coerceAtLeast(0L))
                connectError = "Could not connect: " + (e.message ?: e.javaClass.simpleName)
                if (screen == Screen.LOADING) screen = if (initializeGuide && api == null) Screen.LOAD_FAILED else Screen.CONNECT
            } finally { if (connectAttempt == attempt) connecting = false }
        }
    }

    private var guideUpdated = 0L

    private fun listingsStatus() =
        if (guide.values.none { it.isNotEmpty() }) "No program listings available" else ""

    private suspend fun loadGuide(a: Api) {
        try {
            val g = withContext(Dispatchers.IO) { a.guide(guideUpdated) }
            if (api !== a) return
            if (g != null && g.updated >= guideUpdated) {
                guide = g.channels; guideUpdated = g.updated
                channels.forEachIndexed { index, channel -> channels[index] = channel.copy(icon = g.icons[channel.guide].orEmpty()) }
                if (gType.isNotEmpty()) applyFilter()
            }
            guideStatus = listingsStatus()
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            if (api === a) guideStatus = if (guide.isEmpty()) "Guide unavailable · reconnect from Settings"
                else "Guide offline · showing last listings"
        }
    }

    var unifiedUi = false
    private var startupDeadline = 0L
    private fun guideLoop(a: Api, refreshFirst: Boolean) {
        guideJob = scope.launch {
            if (refreshFirst) loadGuide(a)
            while (isActive) {
                withTimeoutOrNull(10 * 60 * 1000L) { guideRefresh.receive() }
                loadGuide(a)
            }
        }
    }

    fun now(guideNum: String): Program? {
        val t = System.currentTimeMillis() / 1000
        return guide[guideNum]?.firstOrNull { it.start <= t && t < it.end }
    }

    fun next(guideNum: String): Program? {
        val t = System.currentTimeMillis() / 1000
        return guide[guideNum]?.firstOrNull { it.start > t }
    }

    private fun applyFilter(keepGuide: String? = null) {
        val keep = keepGuide ?: visible.getOrNull(cursor)?.guide
        visible.clear()
        visible.addAll(when (filter) {
            1 -> channels.filter { it.fav }
            2 -> channels.filter { it.hd }
            else -> channels
        }.let { l ->
            if (gType.isEmpty()) l else {
                l.filter { it.guide in gTypeChans }
            }
        })
        val i = visible.indexOfFirst { it.guide == keep }
        cursor = if (i >= 0) i else 0
    }

    fun showToast(text: String) {
        toast = text
        toastJob?.cancel()
        toastJob = scope.launch { delay(4000); toast = "" }
    }

    // ------------------------------------------------------------ live playback
    private val incidentStore by lazy { IncidentStore(ctx) }
    private fun newOwner(p: ExoPlayer, g: String, mv: Boolean, a: Api, stagger: Long = 0): LivePlayback =
        LivePlayback(scope, watchGate, p, a, g, mv, stagger, ::log,
            if (ctx.applicationInfo.flags and android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE != 0)
                PlaybackDiagnostics(ctx, incidentStore, g, (if (mv) "tile" else "single") + "-" + System.identityHashCode(p), p)
            else null).also {
            applyPlaybackQuality(p, playbackQuality)
            it.diagnostics?.qualityMode = playbackQuality.label
        }

    fun tune(guideNum: String, debounceMs: Long = 0, singleStartupAttempt: Boolean = false) {
        val a = api ?: return
        if (playMode == PlayMode.LIVE && current == guideNum && liveOwner != null) return
        endRecPlaybackReport()
        pingJob?.cancel()
        liveOwner?.stop()
        if (mvWins.isNotEmpty()) { mvStopAll(); layer = Layer.MAIN }
        restoreSingleBackBuffer()
        playMode = PlayMode.LIVE; recItem = null
        current = guideNum; message = ""; recoverySel = 0
        prefs.edit().putString("lastChannel:${a.base}", guideNum).apply()
        liveOwner = newOwner(player, guideNum, false, a.playbackOwner()).also {
            it.start(debounce = debounceMs, singleStartupAttempt = singleStartupAttempt)
        }
    }

    fun stopPlayback(prompt: Boolean = true) {
        pingJob?.cancel()
        val old = liveOwner; liveOwner = null
        current = null; recoverySel = 0
        if (old != null) old.stop(prompt = prompt) else { player.stop(); player.clearMediaItems() }
    }

    fun backToGuide() {
        val selected = visible.indexOfFirst { it.guide == current }
        if (selected >= 0) cursor = selected
        stopPlayback(prompt = false); message = ""; guideFromFs = false
        enterFullscreen(false)
        openGuide()
    }

    fun retryRecovery(tile: MvWin? = null) {
        val old = (if (tile == null) liveOwner else tile.owner) ?: return
        if (old.notice != RecoveryState.FAILED) return
        old.stop(); recoverySel = 0
        val next = newOwner(old.player, old.guide, old.mv, old.api.playbackOwner(),
            if (tile == null) 0 else maxOf(0, mvWins.indexOf(tile)) * 400L)
        if (tile == null) liveOwner = next else tile.owner = next
        next.start(retry = true)
    }

    fun leaveRecovery(tile: MvWin? = null) {
        if (tile == null) backToGuide() else mvRemove(mvWins.indexOf(tile))
    }

    // ------------------------------------------------------------ recording playback
    private fun playRecording(item: DvrItem, startMs: Long?, live: Boolean = false) {
        val a = api ?: return
        if (item.url.isBlank()) return
        // leave any live channel first (frees the stream/tuner)
        if (current != null || liveOwner != null) stopPlayback()
        if (mvWins.isNotEmpty()) { mvStopAll(); layer = Layer.MAIN }
        endRecPlaybackReport()
        val previousReport = recordingReportFinish
        val reportApi = a.playbackOwner()
        recordingApi = reportApi
        restoreSingleBackBuffer()
        playMode = PlayMode.REC
        applyPlaybackQuality(player, PlaybackQuality.AUTOMATIC)
        recItem = item
        commercialJob?.cancel()
        val markerOwner = Any()
        commercialOwner = markerOwner
        commercialMarkers = emptyList(); dismissedCommercials.clear(); currentCommercial = null
        if (item.status == "done") commercialJob = scope.launch {
            while (isActive && commercialOwner === markerOwner) {
                val markers = withContext(Dispatchers.IO) { runCatching { a.commercialMarkers(item.id) }.getOrDefault(emptyList()) }
                if (commercialOwner !== markerOwner) break
                commercialMarkers = markers; updateCommercial()
                delay(10000)
            }
        }
        seekGrowingRecordingStart = item.status == "recording" && startMs == 0L && !live
        firstFrame = false
        recordingSeekable = false
        timeText = ""
        message = ""
        val mi = MediaItem.fromUri(a.url(item.url))
        if (startMs != null && !live) player.setMediaItem(mi, startMs) else player.setMediaItem(mi)
        if (seekGrowingRecordingStart) player.pause()
        player.prepare()
        if (!seekGrowingRecordingStart) player.play()
        fullscreen = true
        barVisible = false
        pingJob?.cancel()
        pingJob = scope.launch {
            previousReport?.join()
            while (isActive) {
                delay(10000)
                if (player.duration <= 0 || player.playerError != null) continue
                val pos = player.currentPosition / 1000.0
                withContext(Dispatchers.IO) { runCatching { reportApi.rping(item.id, pos) } }
            }
        }
    }

    private fun endRecPlaybackReport(completed: Boolean = false) {
        commercialJob?.cancel(); commercialJob = null; commercialOwner = null
        commercialMarkers = emptyList(); dismissedCommercials.clear(); currentCommercial = null
        val item = recItem ?: return
        val reportApi = recordingApi ?: return
        recordingApi = null
        val pending = pingJob
        pending?.cancel()
        val previous = recordingReportFinish
        val pos = when {
            completed -> 0.0
            player.duration > 0 -> player.currentPosition / 1000.0
            else -> null
        }
        if (pos != null) dvr = dvr?.let { library ->
            library.copy(items = library.items.map { if (it.id == item.id) it.copy(pos = pos) else it })
        }
        recordingReportFinish = scope.launch(Dispatchers.IO + kotlinx.coroutines.NonCancellable) {
            previous?.join()
            pending?.join()
            if (pos != null) runCatching { reportApi.rping(item.id, pos) }
            runCatching { reportApi.rstop(item.id) }
        }
    }

    var recordingLibraryReturn by mutableStateOf(0)
        private set

    private fun stopUnifiedRecordingPlayback() {
        recordingLibraryReturn++
        leaveRecPlayback()
    }

    private fun leaveRecPlayback(completed: Boolean = false) {
        endRecPlaybackReport(completed)
        playMode = PlayMode.LIVE; recItem = null
        seekGrowingRecordingStart = false
        player.stop(); player.clearMediaItems()
        message = ""
        fullscreen = false; barVisible = false
        handler.removeCallbacks(hideBar)
        refreshDvr(force = true)
    }

    fun playUnifiedRecording(id: String, resume: Boolean = false, live: Boolean = false) {
        if (dvrActionPending || playMode == PlayMode.REC) return
        val item = dvr?.items?.firstOrNull { it.id == id && (it.status == "done" || it.status == "recording") } ?: return
        playRecording(item, if (resume) (item.pos * 1000).toLong() else 0L, live)
    }

    fun retryUnifiedRecording() {
        if (playMode != PlayMode.REC || message.isBlank()) return
        message = ""
        player.prepare()
        if (!seekGrowingRecordingStart) player.play()
    }

    var recordingSeekable by mutableStateOf(false)
        private set

    private fun togglePlayback() {
        val playing = if (playMode == PlayMode.REC) player.playWhenReady else player.isPlaying
        if (playing) player.pause() else player.play()
    }

    private fun seekPlayback(deltaMs: Long) {
        liveOwner?.diagnostics?.transition("remote seek")
        val target = (player.currentPosition + deltaMs).coerceAtLeast(0L)
        if (playMode == PlayMode.REC) {
            if (player.duration > 0 && player.isCommandAvailable(Player.COMMAND_SEEK_IN_CURRENT_MEDIA_ITEM))
                player.seekTo(target.coerceAtMost((player.duration - 1).coerceAtLeast(0L)))
        } else seekLiveBy(player, deltaMs)
    }

    fun release() {
        mvStopAll(prompt = false)
        endRecPlaybackReport()
        liveOwner?.stop(prompt = false); liveOwner = null
        player.release()
        sourceScope.cancel()
        scope.cancel()
    }

    // ------------------------------------------------------------ guide screen
    var gRow by mutableStateOf(0)       // index into visible
    var guidePageRows: Int = 1        // measured by the legacy guide viewport
    var gProg by mutableStateOf(0)      // index into guidePrograms(gRow)
    var gStart by mutableStateOf(0L)    // left edge of the time window (epoch seconds)
    var gHead by mutableStateOf(false)  // cursor is on the guide's top button bar
    var gHeadSel by mutableStateOf(0)
    var gType by mutableStateOf("")                // guide Type filter ("" = off)
    var mvGuide by mutableStateOf(false)           // the guide is open over Multiview to add a tile or change the channel of tile mvGuideTile
    private var mvGuideTile = 0                    // -1 = adding a tile
    private var guideFromFs = false                // opened from the fullscreen bar: closing it goes back to fullscreen
    private var gTypeChans: Set<String> = emptySet()   // channels that had the type in the window shown when it was picked (stays fixed while scrolling)
    // program search (opened from the guide's button bar)
    var searchOpen by mutableStateOf(false)
    var searchText by mutableStateOf("")
    var searchZone by mutableStateOf(0)             // 0 = text box, 1 = results
    var searchSel by mutableStateOf(0)
    var searchHits by mutableStateOf<List<SearchHit>>(emptyList())
    var searchTotal by mutableStateOf(0)
    private var searchJob: Job? = null

    fun guidePrograms(row: Int): List<Program> {
        val ch = visible.getOrNull(row) ?: return emptyList()
        val t = System.currentTimeMillis() / 1000
        return (guide[ch.guide] ?: emptyList()).filter { it.end > t }.sortedBy { it.start }
    }

    private fun floor30(t: Long) = t - (t % 1800)

    fun airing(p: Program): Boolean {
        val t = System.currentTimeMillis() / 1000
        return p.start <= t && t < p.end
    }

    /** Scheduled/active recording matching this program, if any. */
    fun recFor(ch: String, p: Program): DvrItem? =
        dvr?.items?.firstOrNull { (it.status == "scheduled" || it.status == "recording") && it.guide == ch && Math.abs(it.ps - p.start) < 1 }

    /** The channel the guide marks as playing: the tile being changed when it was opened from Multiview. */
    fun guideOwn(g: String): Boolean =
        if (mvGuide) mvWins.getOrNull(mvGuideTile)?.guide == g else current == g && playMode == PlayMode.LIVE

    private fun openGuide() {
        if (visible.isEmpty()) return
        layer = Layer.GUIDE
        guideAt(cursor)
    }

    /** Guide button on the fullscreen bar: full-screen guide on the playing channel; closing it returns to the fullscreen picture. */
    private fun openGuideFromFullscreen() {
        if (visible.isEmpty()) return
        val i = visible.indexOfFirst { it.guide == current }
        if (i >= 0) cursor = i
        guideFromFs = true
        fullscreen = false; barVisible = false
        handler.removeCallbacks(hideBar)
        layer = Layer.GUIDE
        guideAt(cursor)
    }

    /** Multiview > Add Screen (tile = -1) / Change Channel: the full guide over the tiles (which keep playing); picking what is on now fills or adds the tile. */
    private fun openGuideForTile(tile: Int) {
        if (visible.isEmpty()) return
        val own = mvWins.getOrNull(tile)?.guide
        if (tile >= 0 && own == null) return
        mvGuide = true
        mvGuideTile = tile
        guideAt(maxOf(0, visible.indexOfFirst { ch -> if (own != null) ch.guide == own else mvWins.none { w -> w.guide == ch.guide } }))
    }

    private fun guideAt(row: Int) {
        gRow = row.coerceIn(0, visible.size - 1)
        val l = guidePrograms(gRow)
        gProg = 0
        gHead = false
        gStart = floor30(System.currentTimeMillis() / 1000)
        refreshDvr()
        recsJob?.cancel()
        recsJob = scope.launch { while (isActive) { delay(15000); refreshDvr() } }
        if (l.isEmpty()) showToast("No guide data yet")
    }

    private fun closeGuide() {
        recsJob?.cancel()
        if (gType.isNotEmpty()) { gType = ""; gTypeChans = emptySet(); applyFilter() }
        if (mvGuide) { mvGuide = false; return }
        layer = Layer.MAIN
        if (guideFromFs) { guideFromFs = false; enterFullscreen(true); return }
        section = Section.TOP
        topSel = TOP_GUIDE
    }

    private fun ensureGuideVisible() {
        val p = guidePrograms(gRow).getOrNull(gProg) ?: return
        val now = floor30(System.currentTimeMillis() / 1000)
        if (p.start < gStart) gStart = maxOf(now, floor30(p.start))
        else if (p.start >= gStart + (GUIDE_SPAN_MIN - 20) * 60) gStart = floor30(p.start)
    }

    private fun moveGuideRow(delta: Int) {
        val n = visible.size
        val newRow = gRow + delta
        if (newRow < 0 || newRow >= n) return
        val cur = guidePrograms(gRow).getOrNull(gProg)
        val anchor = maxOf(cur?.start ?: 0L, gStart, System.currentTimeMillis() / 1000)
        gRow = newRow
        val l = guidePrograms(gRow)
        val i = l.indexOfFirst { it.start <= anchor && anchor < it.end }
        gProg = if (i >= 0) i else 0
        ensureGuideVisible()
    }

    private fun pageGuideRows(direction: Int) {
        if (visible.isEmpty()) return
        gHead = false
        val origin = gStart
        val next = (gRow + direction * guidePageRows).coerceIn(visible.indices)
        moveGuideRow(next - gRow)
        gStart = origin
    }

    // ------------------------------------------------------------ guide button bar
    /** Move the time window by [minutes] (never before now, never past the end of the guide data) and put the cursor on what airs there. */
    private fun guideShift(minutes: Int) {
        val now30 = floor30(System.currentTimeMillis() / 1000)
        var last = 0L
        for (l in guide.values) { val e = l.lastOrNull()?.end ?: continue; if (e > last) last = e }
        val maxStart = maxOf(now30, floor30(last) - 1800L)
        gStart = (gStart + minutes * 60L).coerceIn(now30, maxStart)
        val l = guidePrograms(gRow)
        val i = l.indexOfFirst { it.end > gStart }
        gProg = if (i >= 0) i else maxOf(0, l.size - 1)
    }

    private fun guideNow() {
        gStart = floor30(System.currentTimeMillis() / 1000)
        val l = guidePrograms(gRow)
        val i = l.indexOfFirst { it.end > gStart }
        gProg = if (i >= 0) i else 0
    }

    private fun guideFilter(f: Int) { setGuideChannelFilter(GuideFilter.entries[f]); guideRefilter() }

    /** Type button: first press opens the menu of program types, pressing it again goes back to the plain All / Favorites / HD list. */
    private fun guideTypePress() {
        if (gType.isNotEmpty()) { gType = ""; guideRefilter(); return }
        val names = GUIDE_TYPES.map { (code, name) -> name + "  (" + typeChannels(code).size + " ch)" }
        val swatches = GUIDE_TYPES.map { GUIDE_TYPE_COLOR[it.first] ?: 0L } + 0L
        openDialog(Dialog("Show only…", "Channels with that type in the time shown now. Press Type again to show everything.", names + "Cancel", swatches = swatches) { i ->
            if (i < GUIDE_TYPES.size) {
                val chans = typeChannels(GUIDE_TYPES[i].first)
                if (chans.isEmpty()) {
                    showToast("No " + GUIDE_TYPES[i].second + " programs in the time shown")
                } else {
                    gTypeChans = chans
                    gType = GUIDE_TYPES[i].first
                    guideRefilter()
                }
            }
        })
    }

    /** Channels (in the current All / Favorites / HD list) that have a program of [code] in the time window the guide shows now. */
    private fun typeChannels(code: String): Set<String> {
        val from = gStart
        val to = gStart + GUIDE_SPAN_MIN * 60L
        val base = when (filter) { 1 -> channels.filter { it.fav }; 2 -> channels.filter { it.hd }; else -> channels }
        return base.filter { ch -> guide[ch.guide]?.any { it.c == code && it.end > from && it.start < to } == true }.map { it.guide }.toSet()
    }

    private fun guideRefilter() {
        val keep = visible.getOrNull(gRow)?.guide
        applyFilter(keep)
        gRow = if (visible.isEmpty()) 0 else maxOf(0, visible.indexOfFirst { it.guide == keep })
        val l = guidePrograms(gRow)
        val i = l.indexOfFirst { it.end > gStart }
        gProg = if (i >= 0) i else 0
    }

    private fun guideHeadPress(i: Int) {
        when (i) {
            0 -> guideShift(-1440)
            1 -> guideShift(-720)
            2 -> guideShift(-180)
            3 -> guideNow()
            4 -> guideShift(180)
            5 -> guideShift(720)
            6 -> guideShift(1440)
            7, 8, 9 -> guideFilter(i - 7)
            10 -> guideTypePress()
            11 -> openSearch()
            12 -> closeGuide()
        }
    }

    // ------------------------------------------------------------ guide program search
    private fun openSearch() {
        searchOpen = true; searchZone = 0
    }

    fun closeSearch() { searchOpen = false; searchJob?.cancel() }

    /** Words must all appear in the title, episode name or description; upcoming programs on every channel, soonest first. */
    fun onSearchText(t: String) {
        searchText = t
    }

    fun submitSearch() {
        val t = searchText
        searchJob?.cancel()
        searchJob = scope.launch {
            val words = t.lowercase().split(Regex("\\s+")).filter { it.isNotEmpty() }
            val now = System.currentTimeMillis() / 1000
            val chans = channels.toList()
            val g = guide
            val found = if (words.isEmpty()) ArrayList<SearchHit>() else withContext(Dispatchers.Default) {
                val out = ArrayList<SearchHit>()
                for (ch in chans) {
                    val l = g[ch.guide] ?: continue
                    for (p in l) {
                        if (p.end <= now) continue
                        val hay = (p.title + " " + p.sub + " " + p.desc).lowercase()
                        if (words.all { w -> hay.contains(w) }) out.add(SearchHit(ch, p))
                    }
                }
                out.sortWith(compareBy<SearchHit>({ it.p.start }, { it.ch.guide }))
                out
            }
            searchTotal = found.size
            searchHits = if (found.size > 200) found.subList(0, 200).toList() else found
            searchSel = 0
        }
    }

    fun searchToResults() { if (searchHits.isNotEmpty()) { searchZone = 1; searchSel = 0 } }

    /** Jump the guide to the chosen program and open its record/watch dialog. */
    fun searchPick(i: Int) {
        val h = searchHits.getOrNull(i) ?: return
        closeSearch()
        if (visible.none { it.guide == h.ch.guide }) { filter = 0; applyFilter(h.ch.guide) }
        gHead = false
        gRow = maxOf(0, visible.indexOfFirst { it.guide == h.ch.guide })
        val l = guidePrograms(gRow)
        gProg = maxOf(0, l.indexOfFirst { it.start == h.p.start })
        gStart = maxOf(floor30(System.currentTimeMillis() / 1000), floor30(h.p.start))
        guideOk()
    }

    private fun searchKey(k: Int, ok: Boolean): Boolean {
        if (searchZone == 0) {                       // typing: only Back / Down are ours, everything else goes to the text box
            return when (k) {
                KeyEvent.KEYCODE_BACK -> { closeSearch(); true }
                KeyEvent.KEYCODE_DPAD_DOWN -> { searchToResults(); true }
                else -> false
            }
        }
        val n = searchHits.size
        when {
            k == KeyEvent.KEYCODE_BACK -> closeSearch()
            k == KeyEvent.KEYCODE_DPAD_UP -> { if (searchSel == 0) searchZone = 0 else searchSel-- }
            k == KeyEvent.KEYCODE_DPAD_DOWN -> { if (searchSel < n - 1) searchSel++ }
            k == KeyEvent.KEYCODE_CHANNEL_UP || k == KeyEvent.KEYCODE_PAGE_UP -> searchSel = maxOf(0, searchSel - 8)
            k == KeyEvent.KEYCODE_CHANNEL_DOWN || k == KeyEvent.KEYCODE_PAGE_DOWN -> searchSel = minOf(maxOf(0, n - 1), searchSel + 8)
            ok -> searchPick(searchSel)
            else -> return true
        }
        return true
    }

    /** Multiview: put [g] into the tile the guide was opened for, or add it as a new tile. */
    private fun guidePickTile(g: String) {
        val tile = mvGuideTile
        closeGuide()
        val other = mvWins.indexOfFirst { it.guide == g }
        if (other >= 0) {
            if (other != tile) { mvSel = other; applyAudio(); showToast("Already showing $g") }
            return
        }
        if (tile < 0) mvAdd(g) else mvChange(tile, g)
    }

    private fun guideOk() {
        val ch = visible.getOrNull(gRow) ?: return
        val p = guidePrograms(gRow).getOrNull(gProg)
        if (p == null) { if (mvGuide) guidePickTile(ch.guide); return }     // no guide data: a tile can still be switched to it
        val a = api ?: return
        if (mvGuide && airing(p)) { guidePickTile(ch.guide); return }
        if (airing(p)) {
            closeGuide(); layer = Layer.MAIN
            cursor = gRow
            if (current != ch.guide || liveOwner == null || playMode != PlayMode.LIVE) tune(ch.guide)   // already on it: keep the stream and its rewind buffer
            enterFullscreen(true)
            return
        }
        val existing = recFor(ch.guide, p)
        if (existing != null) {
            scheduledDialog(existing, "Recording is scheduled.")
            return
        }
        openDialog(Dialog(p.title, "What do you want to record?", listOf("Record this program", "Record series…", "Close")) { i ->
            when (i) {
                0 -> recordProgramDialog(ch.guide, p, a)
                1 -> seriesDialog(ch, p, a)
            }
        })
    }

    private fun recordProgramDialog(g: String, p: Program, a: Api) {
        openDialog(Dialog("Record: " + p.title, "Extra time at the end of the program", POST_LABELS) { i ->
            sourceScope.launch {
                try {
                    val r = withContext(Dispatchers.IO) { a.record(g, p, POST_MINUTES[i], false) }
                    showToast(r)
                } catch (e: HttpError) {
                    showToast(e.message ?: "Could not record")
                } catch (e: CancellationException) { throw e }
                catch (e: Exception) { showToast("Could not record: " + (e.message ?: "")) }
                refreshDvr()
            }
        })
    }

    // ------------------------------------------------------------ series recording (keywords such as "Harbor" are entered on the web UI)
    private fun seriesDialog(ch: Channel, p: Program, a: Api) {
        openDialog(Dialog("Series: " + p.title, "Which episodes?", listOf("New episodes only", "All airings")) { e ->
            openDialog(Dialog("Series: " + p.title, "Which channels?", listOf("Any channel", "Only " + ch.guide + " " + ch.name)) { c ->
                openDialog(Dialog("Series: " + p.title, "Extra time at the end of each recording", POST_LABELS) { x ->
                    sourceScope.launch {
                        try {
                            val r = withContext(Dispatchers.IO) { a.seriesAdd(p.title, e == 0, if (c == 1) ch.guide else "", POST_MINUTES[x]) }
                            showToast(r)
                        } catch (ex: HttpError) {
                            showToast(ex.message ?: "Could not add the series")
                        } catch (ex: CancellationException) { throw ex }
                        catch (ex: Exception) { showToast("Could not add the series: " + (ex.message ?: "")) }
                        refreshDvr()
                    }
                })
            })
        }, if (p.n == 1) 0 else 1)
    }

    /** A scheduled recording: cancel it, or (when a series rule booked it) cancel just this episode or the whole series. */
    private fun scheduledDialog(item: DvrItem, body: String) {
        val a = api ?: return
        val ser = item.rule.isNotEmpty() && dvr?.series?.any { it.id == item.rule } == true
        if (!ser) {
            openDialog(Dialog(item.title, body, listOf("Cancel recording", "Keep it")) { i ->
                if (i == 0) doRecAction { a.cancelRec(item.id) }
            })
            return
        }
        openDialog(Dialog(item.title, body + "\nBooked by a series rule.", listOf("Cancel this episode", "Stop recording this series", "Keep it")) { i ->
            when (i) {
                0 -> doRecAction { a.cancelRec(item.id) }
                1 -> stopSeriesDialog(item.rule)
            }
        })
    }

    private fun stopSeriesDialog(ruleId: String) {
        val a = api ?: return
        val r = dvr?.series?.firstOrNull { it.id == ruleId } ?: return
        openDialog(Dialog("Stop recording this series?", r.title + "\nIts scheduled recordings are removed; recordings already made are kept.",
            listOf("Stop the series", "Keep it")) { i ->
            if (i == 0) doRecAction { a.seriesDelete(ruleId) }
        })
    }

    private fun guideKey(k: Int, ok: Boolean): Boolean {
        if (gHead) {                                   // cursor on the button bar at the top
            when {
                k == KeyEvent.KEYCODE_DPAD_LEFT -> { if (gHeadSel != 0 && gHeadSel != GUIDE_LINE2) gHeadSel-- }
                k == KeyEvent.KEYCODE_DPAD_RIGHT -> { if (gHeadSel != GUIDE_LINE2 - 1 && gHeadSel < GUIDE_HEAD.size - 1) gHeadSel++ }
                k == KeyEvent.KEYCODE_DPAD_DOWN -> { if (gHeadSel < GUIDE_LINE2) gHeadSel = GUIDE_LINE2 + minOf(gHeadSel, GUIDE_HEAD.size - GUIDE_LINE2 - 1) else gHead = false }
                k == KeyEvent.KEYCODE_DPAD_UP -> { if (gHeadSel >= GUIDE_LINE2) gHeadSel = minOf(gHeadSel - GUIDE_LINE2 + 1, GUIDE_LINE2 - 1) }
                ok -> guideHeadPress(gHeadSel)
                k == KeyEvent.KEYCODE_BACK -> closeGuide()
                else -> return false
            }
            return true
        }
        when {
            k == KeyEvent.KEYCODE_DPAD_UP -> { if (gRow == 0) { gHead = true; if (gHeadSel < GUIDE_LINE2) gHeadSel = GUIDE_LINE2 } else moveGuideRow(-1) }
            k == KeyEvent.KEYCODE_DPAD_DOWN -> moveGuideRow(1)
            k == KeyEvent.KEYCODE_DPAD_LEFT -> { if (gProg > 0) { gProg--; ensureGuideVisible() } }
            k == KeyEvent.KEYCODE_DPAD_RIGHT -> { if (gProg < guidePrograms(gRow).size - 1) { gProg++; ensureGuideVisible() } }
            ok -> guideOk()
            k == KeyEvent.KEYCODE_BACK -> closeGuide()
            else -> return false
        }
        return true
    }

    // ------------------------------------------------------------ recordings screen
    fun refreshDvr(force: Boolean = false) {
        val a = api ?: return
        val previous = dvrJob
        if (!force && previous?.isActive == true) return
        if (force) previous?.cancel()
        dvrLoading = true
        dvrJob = sourceScope.launch {
            try {
                if (force) previous?.join()
                recordingReportFinish?.join()
                val result = withContext(Dispatchers.IO) { a.dvr() }
                if (api !== a) return@launch
                dvr = result
                dvrError = ""
            } catch (e: kotlinx.coroutines.CancellationException) { throw e }
            catch (e: Exception) { if (api === a) dvrError = e.message.orEmpty().ifBlank { "Server unavailable" } }
            finally { if (isActive && api === a) dvrLoading = false }
            val n = recRows.size
            if (recCursor >= n) recCursor = maxOf(0, n - 1)
        }
    }

    fun changeUnifiedRecording(id: String, expectedStatus: String, onSuccess: () -> Unit, showErrorToast: Boolean = false) {
        val a = api ?: return
        if (dvrActionPending) return
        val item = dvr?.items?.firstOrNull { it.id == id } ?: return
        if (item.status != expectedStatus || (item.status in listOf("scheduled", "recording") && item.cancelRequested)) {
            dvrActionError = "Recording changed. Refresh and try again."
            if (showErrorToast) showToast(dvrActionError)
            refreshDvr(force = true)
            return
        }
        dvrActionPending = true
        dvrActionError = ""
        sourceScope.launch {
            try {
                withContext(Dispatchers.IO) {
                    if (expectedStatus == "scheduled") {
                        val current = a.dvr().items.firstOrNull { it.id == id }
                        check(current?.status == expectedStatus && !current.cancelRequested) {
                            "Recording changed. Refresh and try again."
                        }
                    }
                    if (expectedStatus == "scheduled" || expectedStatus == "recording") a.cancelRec(id)
                    else a.deleteRec(id)
                }
                if (api !== a) return@launch
                dvr = dvr?.let { library ->
                    library.copy(items = if (expectedStatus == "recording")
                        library.items.map { if (it.id == id) it.copy(cancelRequested = true) else it }
                    else library.items.filterNot { it.id == id })
                }
                showToast(if (expectedStatus == "recording") "Stop requested" else if (expectedStatus == "scheduled")
                    "Recording canceled" else "Recording deleted")
                onSuccess()
            } catch (e: CancellationException) { throw e }
            catch (e: Exception) {
                if (api === a) dvrActionError = "Recording update failed: ${e.message ?: "Server unavailable"}"
                if (showErrorToast && api === a) showToast(dvrActionError)
            }
            finally {
                if (api === a) dvrActionPending = false
                if (api === a) refreshDvr(force = true)
            }
        }
    }

    // Confirmation supplies frozen IDs, never a title or a live selection.
    fun deleteCompletedRecordings(ids: List<String>, onFinished: () -> Unit) {
        val a = api ?: return
        if (dvrActionPending || ids.isEmpty()) return
        val confirmed = ids.distinct().toList()
        dvrActionPending = true
        dvrActionError = ""
        sourceScope.launch {
            val failures = mutableListOf<String>()
            var deleted = 0
            try {
                withContext(Dispatchers.IO) {
                    for (id in confirmed) {
                        try {
                            val item = a.dvr().items.firstOrNull { it.id == id }
                            check(item?.status == "done") { "Recording changed or is unavailable" }
                            a.deleteRec(id)
                            deleted++
                        } catch (e: CancellationException) { throw e }
                        catch (e: Exception) { failures += "$id: ${e.message ?: "Server unavailable"}" }
                    }
                }
                if (api === a) {
                    dvrActionError = failures.joinToString("\n")
                    showToast("Deleted $deleted of ${confirmed.size} recordings" + if (failures.isEmpty()) "" else "; ${failures.size} failed")
                    onFinished()
                }
            } finally {
                if (api === a) dvrActionPending = false
                if (api === a) refreshDvr(force = true)
            }
        }
    }

    private fun runUnifiedDvrCommand(
        reportError: (String) -> Unit = { showToast(it) },
        action: (Api) -> String,
    ) {
        val a = api ?: return
        if (dvrActionPending) return
        dvrActionPending = true
        dvrActionError = ""
        sourceScope.launch {
            try {
                val message = withContext(Dispatchers.IO) { action(a) }
                if (api === a) showToast(message)
            } catch (e: CancellationException) { throw e }
            catch (e: Exception) {
                if (api === a) reportError(e.message ?: "Server unavailable")
            } finally {
                if (api === a) dvrActionPending = false
                if (api === a) refreshDvr(force = true)
            }
        }
    }

    fun scheduleUnifiedProgram(channel: Channel, program: Program, post: Int) {
        if (recFor(channel.guide, program) != null) {
            dvrActionError = "This program is already scheduled or recording."
            return
        }
        runUnifiedDvrCommand(reportError = { dvrActionError = it }) {
            it.scheduleGuideProgram(channel.guide, program, post)
        }
    }

    fun createUnifiedSeries(title: String, newOnly: Boolean, guide: String, post: Int, keywords: String) {
        runUnifiedDvrCommand(reportError = { dvrActionError = it }) {
            it.seriesAdd(title, newOnly, guide, post, keywords)
        }
    }

    fun openPhoneSettings() = openSettings()

    fun openUnifiedGuideRecording(channel: Channel, program: Program) {
        if (api == null || dvrActionPending) return
        val existing = recFor(channel.guide, program)
        if (existing != null) {
            if (existing.cancelRequested) {
                showToast("Recording is stopping")
                return
            }
            val active = existing.status == "recording"
            val label = if (active) "Stop Recording" else "Cancel Recording"
            val question = if (active) "Stop the recording now? The server will finalize available media."
                else "Cancel this scheduled recording?"
            openDialog(Dialog(existing.title, question, listOf("Keep Recording", label)) { i ->
                if (i == 1) changeUnifiedRecording(existing.id, existing.status, {}, showErrorToast = true)
            })
            return
        }
        if (program.end <= System.currentTimeMillis() / 1000) {
            showToast("This program has ended")
            return
        }
        openDialog(Dialog(program.title, "${channel.guide} ${channel.name}",
            listOf("Record This Program", "Record Series", "Close")) { choice ->
            when (choice) {
                0 -> openDialog(Dialog(program.title, "Extra time at the end of the program", POST_LABELS) { padding ->
                    runUnifiedDvrCommand { it.scheduleGuideProgram(channel.guide, program, POST_MINUTES[padding]) }
                })
                1 -> openUnifiedSeriesOptions(channel, program)
            }
        })
    }

    private fun openUnifiedSeriesOptions(channel: Channel, program: Program) {
        openDialog(Dialog("Series: ${program.title}", "Which episodes?", listOf("New episodes only", "All airings")) { episode ->
            openDialog(Dialog("Series: ${program.title}", "Which channels?", listOf("Any channel", "Only ${channel.guide} ${channel.name}")) { scope ->
                openDialog(Dialog("Series: ${program.title}", "Extra time at the end of each recording", POST_LABELS) { padding ->
                    runUnifiedDvrCommand {
                        it.seriesAdd(program.title, episode == 0, if (scope == 0) "" else channel.guide, POST_MINUTES[padding])
                    }
                })
            })
        }, if (program.n == 1) 0 else 1)
    }

    fun changeUnifiedSeries(id: String, enabled: Boolean, delete: Boolean = false) {
        if (dvr?.series?.none { it.id == id && it.enabled == enabled } != false) return
        runUnifiedDvrCommand(reportError = { dvrActionError = "Series update failed: $it" }) {
            if (delete) { it.seriesDelete(id); "Series deleted" }
            else it.setSeriesEnabled(id, !enabled)
        }
    }

    fun clearDvrActionError() { dvrActionError = "" }

    private fun openRecs() {
        layer = Layer.RECS
        recTab = 0; recCursor = 0; recInTabs = false
        refreshDvr()
        recsJob?.cancel()
        recsJob = sourceScope.launch { while (isActive) { delay(5000); refreshDvr() } }
    }

    private fun closeRecs() {
        recsJob?.cancel()
        layer = Layer.MAIN
        section = Section.TOP
        topSel = TOP_RECS
    }

    private fun fmtDur(sec: Long): String {
        val h = sec / 3600; val m = (sec / 60) % 60; val s = sec % 60
        return if (h > 0) String.format(Locale.getDefault(), "%d:%02d:%02d", h, m, s)
        else String.format(Locale.getDefault(), "%d:%02d", m, s)
    }

    private fun recOk(it: DvrItem) {
        val a = api ?: return
        when (it.status) {
            "done" -> {
                if (it.pos >= 30) {
                    openDialog(Dialog(it.title, "Resume where you left off?", listOf("Resume at " + fmtDur(it.pos.toLong()), "Start over")) { i ->
                        playRecording(it, if (i == 0) (it.pos * 1000).toLong() else 0L)
                    })
                } else playRecording(it, 0L)
            }
            "recording" -> openDialog(Dialog(it.title, "This is still recording.", listOf("Watch from the start", "Watch live")) { i ->
                playRecording(it, 0L, live = i == 1)
            })
            "scheduled" -> scheduledDialog(it, "Scheduled recording.")
            else -> openDialog(Dialog(it.title, (if (it.note.isNotEmpty()) it.note else it.status), listOf("Delete", "Keep")) { i ->
                if (i == 0) doRecAction { a.deleteRec(it.id) }
            })
        }
    }

    private fun recDelete(it: DvrItem) {
        val a = api ?: return
        when (it.status) {
            "scheduled" -> scheduledDialog(it, "Cancel this scheduled recording?")
            "recording" -> openDialog(Dialog(it.title, "Stop recording now? What is recorded so far is kept.", listOf("Stop recording", "Keep recording")) { i ->
                if (i == 0) doRecAction { a.cancelRec(it.id) }
            })
            "done" -> openDialog(Dialog(it.title, "", listOf("Export to MP4…", "Delete", "Close")) { i ->
                when (i) {
                    0 -> exportDialog(it)
                    1 -> openDialog(Dialog(it.title, "Delete this recording and its files?", listOf("Delete", "Keep")) { j ->
                        if (j == 0) doRecAction { a.deleteRec(it.id) }
                    })
                }
            })
            else -> openDialog(Dialog(it.title, "Delete this recording and its files?", listOf("Delete", "Keep")) { i ->
                if (i == 0) doRecAction { a.deleteRec(it.id) }
            })
        }
    }

    // ------------------------------------------------------------ export (the server makes one MP4; see /api/dvr/export)
    /** Phones and tablets can save the file; a TV has little storage and no file manager, so it just gets the link. */
    private val canSaveFile: Boolean
        get() = android.os.Build.VERSION.SDK_INT >= 29 &&
            (ctx.getSystemService(Context.UI_MODE_SERVICE) as android.app.UiModeManager).currentModeType != android.content.res.Configuration.UI_MODE_TYPE_TELEVISION

    fun exportDialog(item: DvrItem) {
        val a = api ?: return
        val it = dvr?.items?.firstOrNull { x -> x.id == item.id } ?: item
        val e = it.export
        when {
            e != null && e.state == "ready" -> {
                val link = a.url(e.url)
                val body = "%.1f GB. Download it from the web page or at:\n%s".format(e.bytes / 1e9, link)
                val opts = (if (canSaveFile) listOf("Save to Downloads") else emptyList()) + listOf("Remove the exported file", "Close")
                openDialog(Dialog("MP4 ready: " + it.title, body, opts) { i ->
                    when (opts[i]) {
                        "Save to Downloads" -> saveExport(e, link)
                        "Remove the exported file" -> doRecAction { a.exportRemove(it.id) }
                    }
                })
            }
            e != null && e.state != "failed" -> {
                val body = if (e.state == "queued") "Waiting for another export to finish." else "" + e.pct + "% done. You can close this; the export carries on."
                openDialog(Dialog("Exporting: " + it.title, body, listOf("Cancel the export", "Close")) { i ->
                    if (i == 0) doRecAction { a.exportRemove(it.id) }
                })
            }
            else -> {
                val body = (if (e != null) "The last try failed: " + e.note + "\n" else "") +
                    "Makes one MP4 file on the server (about %.1f GB) that you can download. The recording is not changed.".format(it.bytes / 1e9)
                openDialog(Dialog("Export: " + it.title, body, listOf("Export", "Close")) { i ->
                    if (i == 0) {
                        showToast("Export started. Recordings shows when it is ready.")
                        doRecAction { a.exportStart(it.id) }
                    }
                })
            }
        }
    }

    private fun saveExport(e: ExportInfo, link: String) {
        try {
            val dm = ctx.getSystemService(Context.DOWNLOAD_SERVICE) as android.app.DownloadManager
            dm.enqueue(
                android.app.DownloadManager.Request(android.net.Uri.parse(link))
                    .setTitle(e.name)
                    .setNotificationVisibility(android.app.DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
                    .setDestinationInExternalPublicDir(android.os.Environment.DIRECTORY_DOWNLOADS, e.name)
            )
            showToast("Downloading to the Downloads folder")
        } catch (ex: Exception) {
            showToast("Could not start the download: " + (ex.message ?: "error"))
        }
    }

    private fun doRecAction(f: () -> Unit) {
        sourceScope.launch {
            try { withContext(Dispatchers.IO) { f() } } catch (e: CancellationException) { throw e }
            catch (e: Exception) { showToast("Failed: " + (e.message ?: "error")) }
            refreshDvr()
        }
    }

    // ------------------------------------------------------------ record from player
    private var liveRecordPending = false
    private fun recordCurrent() {
        if (liveRecordPending) return
        val g = current ?: return
        val a = api ?: return
        val active = recordingCurrent
        if (active != null) {
            openDialog(Dialog("Recording: " + active.title, "This program is being recorded.",
                listOf("Stop Recording", "Add 15 minutes", "Add 30 minutes", "Add 1 hour", "Close")) { i ->
                sourceScope.launch {
                    try {
                        withContext(Dispatchers.IO) {
                            when (i) {
                                0 -> a.cancelRec(active.id)
                                1 -> a.extendRec(active.id, 15)
                                2 -> a.extendRec(active.id, 30)
                                3 -> a.extendRec(active.id, 60)
                            }
                        }
                        if (i == 0) showToast("Recording stopped") else if (i < 4) showToast("Recording extended")
                    } catch (e: CancellationException) { throw e }
                    catch (e: Exception) { showToast("Failed: " + (e.message ?: "error")) }
                    refreshDvr()
                }
            })
            return
        }
        val p = now(g)
        if (p == null) { showToast("No guide data for this channel"); return }
        liveRecordPending = true
        sourceScope.launch {
                try {
                    val r = withContext(Dispatchers.IO) { a.record(g, p, 0, true) }
                    showToast(r)
                } catch (e: HttpError) {
                    showToast(e.message ?: "Could not record")
                } catch (e: CancellationException) { throw e }
                catch (e: Exception) { showToast("Could not record: " + (e.message ?: "")) }
                refreshDvr()
                liveRecordPending = false
                delay(2500)      // the server's scheduler promotes the new item to "recording" within ~2 s
                refreshDvr()
        }
    }

    private val dlgTimeout = Runnable { if (dlg?.autoCloseMs ?: 0L > 0L) dlg = null }

    private fun openDialog(d: Dialog, sel: Int = 0) {
        dlg = d; dlgSel = sel; handler.removeCallbacks(hideBar)
        handler.removeCallbacks(dlgTimeout)
        if (d.autoCloseMs > 0) handler.postDelayed(dlgTimeout, d.autoCloseMs)
    }

    // ------------------------------------------------------------ touch (phones / tablets): each tap maps onto the same actions as the d-pad
    fun tapChannel(i: Int) { if (dlg != null) return; section = Section.LIST; cursor = i; windowedKey(KeyEvent.KEYCODE_DPAD_CENTER, true) }
    fun tapTop(idx: Int) {
        if (dlg != null) return
        section = Section.TOP; topSel = idx
        if (idx >= TOP_FILTER0) { setGuideChannelFilter(GuideFilter.entries[idx - TOP_FILTER0]); applyFilter() } else windowedKey(KeyEvent.KEYCODE_DPAD_CENTER, true)
    }
    fun tapBar(i: Int) {
        if (dlg != null) return
        barSel = i
        if (!fullscreen) section = Section.BAR
        barPress()
    }
    fun tapVideo() { if (dlg != null) return; if (current != null && playMode == PlayMode.LIVE && message.isEmpty()) enterFullscreen(true) }
    fun tapFullscreen() { if (dlg != null) return; if (barVisible) { barVisible = false; handler.removeCallbacks(hideBar) } else showBar() }
    fun tapGuideHead(i: Int) { if (dlg != null) return; gHead = true; gHeadSel = i; guideHeadPress(i) }
    fun tapSearchHit(i: Int) { searchSel = i; searchPick(i) }
    fun tapGuideChannel(row: Int) { if (dlg != null || !mvGuide) return; visible.getOrNull(row)?.let { guidePickTile(it.guide) } }
    fun tapGuide(row: Int, pi: Int) { if (dlg != null) return; gHead = false; gRow = row; gProg = pi; ensureGuideVisible(); guideOk() }
    fun tapRecTab(t: Int) { recTab = t; recCursor = 0; recInTabs = true }
    fun tapRec(i: Int) { if (dlg != null) return; recInTabs = false; recCursor = i; recRows.getOrNull(i)?.let { recOk(it) } }
    fun tapRecDelete(i: Int) { if (dlg != null) return; recRows.getOrNull(i)?.let { recDelete(it) } }
    fun tapDlg(i: Int) { val d = dlg ?: return; dlgSel = i; dlg = null; d.onPick(i) }
    fun dismissDlg() { dlg = null }
    fun tapPick(i: Int) { pickCursor = i; pickerKey(KeyEvent.KEYCODE_DPAD_CENTER, true) }
    fun dismissPicker() { picker = null }
    fun tapTile(i: Int) { if (dlg != null || picker != null || mvFullId != null) return; if (i == mvSel) openMvMenu() else { mvSel = i; applyAudio() } }

    // ------------------------------------------------------------ settings
    @androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)
    fun openPlaybackQuality() {
        val current = if (layer == Layer.MULTI) mvWins.getOrNull(mvSel)?.owner else liveOwner
        if ((current?.api?.playbackMode ?: playbackMode) == PlaybackMode.COMPATIBILITY) {
            openDialog(Dialog("Playback quality", "Compatibility uses one fixed quality per stream. Use Normal playback to enable Automatic, Highest, Medium and Low. Changes apply to newly started or retuned channels.", listOf("Settings", "Close")) {
                if (it == 0) openSettings()
            })
            return
        }
        val selected = if (layer == Layer.MULTI) mvWins.getOrNull(mvSel)?.player else player
        val tracks = selected?.currentTracks?.groups.orEmpty().filter { it.type == C.TRACK_TYPE_VIDEO }
        val variants = tracks.sumOf { group -> (0 until group.length).count { group.isTrackSupported(it) } }
        val choices = if (variants > 1) PlaybackQuality.entries else listOf(PlaybackQuality.AUTOMATIC)
        val format = selected?.videoFormat
        val owner = if (layer == Layer.MULTI) mvWins.getOrNull(mvSel)?.owner else liveOwner
        val body = "Selected: ${playbackQuality.label}\nResolution: ${format?.width ?: "?"}x${format?.height ?: "?"} · buffered ${(selected?.totalBufferedDuration ?: 0) / 1000}s" +
            "\nVideo bitrate (reported): ${playbackRate(format?.bitrate?.toLong())}" +
            "\nEstimated download throughput: ${playbackRate(owner?.bandwidthEstimate)}" +
            "\nDownload speed is not the video bitrate." +
            if (variants <= 1) "\nOnly one server rendition is currently available." else "\nThis installation only; DVR quality is unchanged."
        openDialog(Dialog("Playback quality", body,
            choices.map { (if (it == PlaybackQuality.AUTOMATIC && format != null) "Automatic · ${format.height}p" else it.label) + if (it == playbackQuality) " (selected)" else "" } + listOf("Close")) { index ->
            choices.getOrNull(index)?.let { mode ->
                playbackQuality = mode
                prefs.edit().putString("playbackQuality", mode.name).apply()
                (listOfNotNull(liveOwner) + mvWins.mapNotNull { it.owner }).distinct().forEach { owner ->
                    applyPlaybackQuality(owner.player, mode)
                    owner.diagnostics?.qualityMode = mode.label
                    owner.diagnostics?.event("quality selected", mode.label, true)
                }
            }
        })
    }

    var diagnosticsOverlay by mutableStateOf(prefs.getBoolean("diagnosticsOverlay", false))
        private set

    fun openAppSettings() = openSettings()

    private fun openPlaybackMode() {
        openDialog(Dialog("Playback mode", "Normal enables Automatic and manual quality. Compatibility uses a single quality for devices with playback limitations.\nApplies to newly started or retuned channels; other devices and DVR quality are unchanged.",
            PlaybackMode.entries.map { it.label + if (it == playbackMode) " (selected)" else "" } + "Back") { index ->
            PlaybackMode.entries.getOrNull(index)?.let {
                playbackMode = it
                prefs.edit().putString("playbackMode", it.name).apply()
                api?.playbackMode = it
            }
            openSettings(2)
        })
    }

    private fun openSettings(sel: Int = 0) {
        val tiles = minOf(prefs.getInt("maxTiles", 4), maxWindows)
        val ver = try { ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName ?: "" } catch (_: Exception) { "" }
        openDialog(Dialog("Settings", "Rooftop TV app " + ver + "  ·  server " + (api?.base ?: "") + "\nMultiview tiles are also limited by the server (max " + maxWindows + ").\nRewind buffer: " + prefs.getInt("backBufferSec", 0) + " s (set by the server; applies after the app restarts).",
            listOf("Multiview tiles: $tiles", "Sources", "Playback: ${playbackMode.label}", "Licenses and notices", "Diagnostics overlay: ${if (diagnosticsOverlay) "On" else "Off"}", "Close")) { i ->
            when (i) {
                0 -> {
                    var n = tiles + 1
                    if (n > maxWindows) n = 2
                    prefs.edit().putInt("maxTiles", n).apply()
                    openSettings(0)
                }
                2 -> openPlaybackMode()
                3 -> openNotices()
                4 -> {
                    diagnosticsOverlay = !diagnosticsOverlay
                    prefs.edit().putBoolean("diagnosticsOverlay", diagnosticsOverlay).apply()
                    openSettings(4)
                }
                1 -> {
                    if (layer == Layer.MULTI) stopUnifiedMultiview()
                    changeUnifiedServer()
                }
            }
        }, sel)
    }

    private fun openNotices() {
        openDialog(Dialog("Licenses and notices", "", emptyList(), notices = true) { openSettings(3) })
    }

    // ------------------------------------------------------------ background
    /** The app left the foreground (Home, another app): stop everything so no audio keeps playing and tuners are freed. */
    fun onBackground() {
        foreground = false
        log("app left the foreground: playback stopped")
        dlg = null; picker = null
        guideFromFs = false; mvGuide = false; mvFullId = null
        if (layer == Layer.MULTI) { mvStopAll(); layer = Layer.MAIN; section = Section.LIST }
        if (playMode == PlayMode.REC) leaveRecPlayback()
        else if (current != null || liveOwner != null) stopPlayback()
        fullscreen = false; barVisible = false
        handler.removeCallbacks(hideBar)
    }

    // ------------------------------------------------------------ multiview
    var mvWins = mutableStateListOf<MvWin>()
    var mvSel by mutableStateOf(0)
    internal var mvLayout by mutableStateOf(MultiviewLayout.fromKey(prefs.getString("multiviewLayout", null)))
        private set
    private var mvPaneOrder by mutableStateOf<List<Int>>(emptyList())
    private fun orderedMvIds(): List<Int> {
        val ids = mvWins.map { it.id }
        return mvPaneOrder.filter { it in ids } + ids.filter { it !in mvPaneOrder }
    }
    internal val mvPrimaryId: Int? get() = orderedMvIds().firstOrNull()
    internal fun focusedTileRects(): List<MultiviewRect> {
        val ids = orderedMvIds()
        val rects = focusedMultiviewRects(mvLayout, ids.size, 0)
        return mvWins.map { rects[ids.indexOf(it.id)] }
    }
    internal fun makePrimary(tile: MvWin) {
        if (tile !in mvWins) return
        val ids = orderedMvIds().toMutableList()
        val index = ids.indexOf(tile.id)
        val old = ids[0]; ids[0] = tile.id; ids[index] = old
        mvPaneOrder = ids
    }
    internal fun chooseMultiviewLayout(layout: MultiviewLayout) {
        mvLayout = layout
        prefs.edit().putString("multiviewLayout", layout.key).apply()
        if (layout != MultiviewLayout.BALANCED) mvWins.getOrNull(mvSel)?.let(::makePrimary)
        closeUnifiedZoom()
    }
    var mvFullId by mutableStateOf<Int?>(null)    // id of the tile temporarily shown full screen over the others (Back returns)
    var picker by mutableStateOf<Int?>(null)      // -1 = add a window, >= 0 = change that window's channel
    var pickCursor by mutableStateOf(0)
    private var mvNextId = 1
    private var mvOkPending = false
    private var mvBackArmed = false
    private val mvBackReset = Runnable { mvBackArmed = false }

    val maxTiles: Int get() = maxOf(1, minOf(prefs.getInt("maxTiles", 4), maxWindows))

    val pickItems: List<Channel>
        get() {
            val p = picker ?: return emptyList()
            val own = if (p >= 0) mvWins.getOrNull(p)?.guide else null
            return channels.filter { ch -> ch.guide == own || mvWins.none { it.guide == ch.guide } }
        }

    fun chName(g: String): String = channels.firstOrNull { it.guide == g }?.name ?: ""

    private fun applyAudio() {
        val active = mvWins.getOrNull(mvSel)
        mvWins.forEach { if (it !== active) it.player.volume = 0f }
        active?.player?.volume = 1f
    }

    fun selectUnifiedTile(index: Int) {
        if (index !in mvWins.indices || index == mvSel) return
        mvSel = index
        applyAudio()
    }

    fun enterUnifiedMultiview() {
        if (layer == Layer.MULTI || api == null || playMode != PlayMode.LIVE) return
        val old = liveOwner
        if (old != null) {
            if (playerBackBufferSec > 0) {
                val next = buildPlayer(ctx, backBufferSec = 0)
                applyCaptionChoice(next, captionChoice)
                old.replacePlayerAtLiveEdge(next)
                replaceMainPlayer(next, backBufferSec = 0)
            } else resumeAtLiveEdge(player)
            val tile = MvWin(mvNextId++, old.guide, player, usesMainPlayer = true)
            tile.captionChoice = captionChoice
            tile.owner = old
            old.changeLayout(true)
            mvWins.add(tile)
            liveOwner = null
            current = null
        }
        mvSel = 0
        layer = Layer.MULTI
        enterFullscreen(false)
        applyAudio()
    }

    fun assignMultiviewChannel(tileId: Int?, channel: String): Boolean {
        if (layer != Layer.MULTI || channels.none { it.guide == channel }) return false
        if (mvWins.any { it.guide == channel && it.id != tileId }) {
            showToast("Already showing $channel")
            return false
        }
        if (tileId == null) {
            if (mvWins.size >= maxTiles) return false
            mvAdd(channel)
        } else {
            val index = mvWins.indexOfFirst { it.id == tileId }
            if (index < 0) return false
            mvChange(index, channel)
        }
        return true
    }

    fun removeUnifiedTile(w: MvWin) = mvRemove(mvWins.indexOf(w))
    fun moveUnifiedTile(key: Int) = mvMove(key)
    fun stopUnifiedViewing() {
        when {
            playMode == PlayMode.REC -> stopUnifiedRecordingPlayback()
            layer == Layer.MULTI -> stopCurrentPlayback()
            else -> stopFromGuide()
        }
    }

    fun exitUnifiedMultiview() {
        val tile = mvWins.getOrNull(mvSel)
        val owner = tile?.owner
        if (tile == null || owner == null || owner.notice == RecoveryState.FAILED) {
            stopUnifiedMultiview()
            return
        }

        // Keep the owner and media timeline intact, even when the selected tile
        // was created in the grid. Move only the single-player UI listener.
        mvWins.filter { it !== tile }.forEach { releaseTile(it) }
        mvWins.clear()
        leaveMultiviewEmpty()
        if (player !== tile.player) replaceMainPlayer(tile.player, backBufferSec = 0)
        tile.owner = null
        liveOwner = owner
        owner.changeLayout(false)
        current = tile.guide
        captionChoice = tile.captionChoice
        player.volume = 1f
        if (owner.notice == null) resumeAtLiveEdge(player)
        firstFrame = owner.verified
        liveBuffering = player.playbackState == Player.STATE_BUFFERING
        playing = player.isPlaying
        playbackClock.reset()
        updateTime()
        recoverySel = 0
        enterFullscreen(true)
    }

    fun stopUnifiedMultiview() {
        mvStopAll()
        leaveMultiviewEmpty()
    }

    private fun resumeAtLiveEdge(target: ExoPlayer) {
        val timeline = target.currentTimeline
        if (target.isCurrentMediaItemDynamic && !timeline.isEmpty &&
            target.isCommandAvailable(Player.COMMAND_SEEK_TO_DEFAULT_POSITION)) {
            val window = timeline.getWindow(target.currentMediaItemIndex, Timeline.Window())
            if (window.defaultPositionMs > target.currentPosition + 4_000) target.seekToDefaultPosition()
        }
        if (target.currentMediaItem != null && !target.playWhenReady) target.play()
    }

    fun toggleTileCaptions(w: MvWin) = openCaptions(w)

    fun openCaptions(tile: MvWin? = null) {
        val target = tile?.player ?: player
        val choice = tile?.captionChoice ?: captionChoice
        val tracks = captionTracks(target)
        val keys = listOf("off", "auto") + tracks.map { it.key }
        val labels = listOf("Off", "Automatic") + tracks.map { it.label }
        val media = target.currentMediaItem
        openDialog(Dialog("Captions", if (tracks.isEmpty()) "No caption tracks available yet. Try again after playback starts." else "Choose a caption track.",
            labels.mapIndexed { index, label -> label + if (keys[index] == choice) " ✓" else "" } + "Close") { index ->
            if (index !in keys.indices || target.currentMediaItem !== media ||
                (tile != null && tile !in mvWins) || (tile == null && target !== player)) return@Dialog
            val selected = keys[index]
            if (tile != null) tile.captionChoice = selected else {
                captionChoice = selected
                prefs.edit().putString("captionChoice", selected).apply()
            }
            applyCaptionChoice(target, selected)
        }, keys.indexOf(choice).coerceAtLeast(0))
    }

    fun zoomSeekable(tile: MvWin) = tile.owner?.notice == null && tile.player.duration > 0 &&
        tile.player.isCommandAvailable(Player.COMMAND_SEEK_IN_CURRENT_MEDIA_ITEM)

    fun seekZoom(tile: MvWin, seconds: Long) {
        if (mvFullId != tile.id || !zoomSeekable(tile)) return
        seekLiveBy(tile.player, seconds * 1000)
    }

    fun toggleZoomPlayback(tile: MvWin) {
        if (tile.owner == null || tile.owner?.notice != null) return
        if (tile.player.playWhenReady) tile.player.pause() else tile.player.play()
    }

    fun zoomGoLive(tile: MvWin) {
        if (tile.owner == null || tile.owner?.notice != null) return
        val target = tile.player
        if (target.isCurrentMediaItemDynamic && target.isCommandAvailable(Player.COMMAND_SEEK_TO_DEFAULT_POSITION)) seekToLive(target)
        else if (zoomSeekable(tile)) target.seekTo((target.duration - 2000).coerceAtLeast(0))
        target.play()
    }

    private fun seekToLive(target: ExoPlayer) {
        if (target.currentTimeline.isEmpty) return
        val window = target.currentTimeline.getWindow(target.currentMediaItemIndex, Timeline.Window())
        if (window.defaultPositionMs > target.currentPosition + 1_000) target.seekToDefaultPosition()
    }

    fun closeUnifiedZoom() {
        mvWins.firstOrNull { it.id == mvFullId }?.let(::zoomGoLive)
        mvFullId = null
    }

    fun zoomMediaKey(key: Int) {
        val tile = mvWins.firstOrNull { it.id == mvFullId } ?: return
        when (key) {
            KeyEvent.KEYCODE_MEDIA_REWIND, KeyEvent.KEYCODE_MEDIA_SKIP_BACKWARD, KeyEvent.KEYCODE_MEDIA_STEP_BACKWARD -> seekZoom(tile, -15)
            KeyEvent.KEYCODE_MEDIA_FAST_FORWARD, KeyEvent.KEYCODE_MEDIA_SKIP_FORWARD, KeyEvent.KEYCODE_MEDIA_STEP_FORWARD -> seekZoom(tile, 30)
            KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE -> toggleZoomPlayback(tile)
            KeyEvent.KEYCODE_MEDIA_PAUSE -> tile.player.pause()
            KeyEvent.KEYCODE_MEDIA_PLAY -> tile.player.play()
        }
    }

    private fun mvStart(w: MvWin) {
        val a = api ?: return
        w.owner?.stop()
        w.owner = newOwner(w.player, w.guide, true, a.playbackOwner(), maxOf(0, mvWins.indexOf(w)) * 400L)
            .also { it.start() }
    }

    private fun stopCurrentPlayback() {
        when {
            layer == Layer.MULTI -> {
                val w = mvFullId?.let { id -> mvWins.firstOrNull { it.id == id } } ?: mvWins.getOrNull(mvSel)
                if (w != null) stopTilePlayback(w)
            }
            playMode == PlayMode.REC -> leaveRecPlayback()
            else -> { stopPlayback(); message = "" }
        }
    }

    private fun stopTilePlayback(w: MvWin) {
        w.owner?.stop()
        w.owner = null
    }

    fun toggleTilePlayback(w: MvWin) {
        if (w !in mvWins) return
        if (w.owner == null) {
            mvStart(w)
        } else stopTilePlayback(w)
    }

    private fun mvAdd(g: String) {
        if (mvWins.size >= maxTiles) { showToast("Tile limit reached (" + maxTiles + ")"); return }
        val w = newMultiviewTile(g)
        applyCaptionChoice(w.player, w.captionChoice)
        mvWins.add(w); mvSel = mvWins.size - 1
        mvStart(w)
        applyAudio()
    }

    private fun mvRemove(i: Int) {
        val w = mvWins.getOrNull(i) ?: return
        val selected = mvWins.getOrNull(mvSel)
        if (mvFullId == w.id) mvFullId = null
        if (mvGuide) closeGuide()
        releaseTile(w)
        mvWins.removeAt(i)
        if (mvWins.isEmpty()) { leaveMultiviewEmpty(); return }
        mvSel = mvWins.indexOf(selected).takeIf { it >= 0 } ?: i.coerceAtMost(mvWins.lastIndex)
        applyAudio()
    }

    private fun mvChange(i: Int, g: String) {
        val w = mvWins.getOrNull(i) ?: return
        if (w.guide == g) return
        w.guide = g; mvStart(w)
    }

    private fun mvStopAll(prompt: Boolean = true) {
        for (w in mvWins) releaseTile(w, prompt)
        mvWins.clear()
    }

    private fun newMultiviewTile(guide: String) = MvWin(mvNextId++, guide, buildPlayer(ctx, backBufferSec = 0).apply {
        playWhenReady = true
        volume = 0f
    })

    private fun releaseTile(w: MvWin, prompt: Boolean = true) {
        w.owner?.stop(prompt = prompt)
        w.owner = null
        if (w.usesMainPlayer) {
            player.volume = 1f
            applyCaptionChoice(player, captionChoice)
            firstFrame = false
        } else w.player.release()
    }

    private fun leaveMultiviewEmpty() {
        mvFullId = null
        layer = Layer.MAIN; section = Section.LIST
        fullscreen = false; barVisible = false
        picker = null
    }

    /** A profile upgrade may fail at capacity; the current healthy lease then keeps playing. */
    private fun upgradeProfile(old: LivePlayback, mv: Boolean, replace: (LivePlayback) -> Unit) {
        if (old.mv == mv || old.api.brokered) return
        val nextApi = old.api.playbackOwner()
        old.upgrade = scope.launch {
            val requestId = UUID.randomUUID().toString()
            var handedOff = false
            try {
                val path = watchGate.watch(nextApi, old.guide, mv, requestId) { old.active } ?: return@launch
                if (!old.active || old.notice != null) return@launch
                old.upgrade = null
                old.stop()
                val next = newOwner(old.player, old.guide, mv, nextApi)
                replace(next); next.start(nextApi.url(path)); handedOff = true
            } catch (e: kotlinx.coroutines.CancellationException) { throw e }
            catch (_: Exception) { if (old.active) showToast("Keeping the current playback quality") }
            finally {
                if (!handedOff) scope.launch(Dispatchers.IO + kotlinx.coroutines.NonCancellable) {
                    try { nextApi.cancelWatch(old.guide, mv, requestId) } catch (_: Exception) {}
                }
            }
        }
    }

    fun enterMultiview() {
        val g = current ?: return
        if (playMode != PlayMode.LIVE || api == null) return
        val old = liveOwner
        val path = if (old?.canCarry == true) old.path else null
        liveOwner = null; current = null
        old?.stop(release = path == null)
        layer = Layer.MULTI; fullscreen = false; barVisible = false
        handler.removeCallbacks(hideBar)
        val w = newMultiviewTile(g)
        w.captionChoice = captionChoice; applyCaptionChoice(w.player, w.captionChoice)
        mvWins.add(w); mvSel = 0; applyAudio()
        if (old != null && path != null) {
            val carried = newOwner(w.player, g, old.api.brokered || old.mv, old.api)
            w.owner = carried; carried.start(old.api.layoutPath(true, path), carried = true)
            upgradeProfile(carried, true) { w.owner = it }
        } else mvStart(w)
        showToast("Multiview: OK = menu, hold OK = remove, Back twice = exit")
    }

    private fun exitMultiview() {
        val w = mvWins.getOrNull(mvSel)
        if (w == null) { leaveMultiviewEmpty(); return }
        val old = w.owner
        val path = if (old?.canCarry == true) old.path else null
        val pos = w.player.currentPosition
        val playing = w.player.playWhenReady
        for (tile in mvWins.toList()) {
            tile.owner?.stop(release = tile !== w || path == null, prompt = false)
            tile.owner = null; tile.player.release()
        }
        mvWins.clear(); mvFullId = null; picker = null
        layer = Layer.MAIN; section = Section.LIST
        playMode = PlayMode.LIVE; recItem = null; message = ""
        val i = visible.indexOfFirst { it.guide == w.guide }
        if (i >= 0) cursor = i
        if (old == null || path == null) { fullscreen = false; barVisible = false; openGuide(); return }
        current = w.guide; fullscreen = true; barVisible = false
        captionChoice = w.captionChoice; applyCaptionChoice(player, captionChoice)
        val carried = newOwner(player, w.guide, !old.api.brokered && old.mv, old.api)
        liveOwner = carried; carried.start(old.api.layoutPath(false, path), pos, playWhenReady = playing, carried = true)
        upgradeProfile(carried, false) { liveOwner = it }
    }

    private fun openMvMenu() {
        val w = mvWins.getOrNull(mvSel) ?: return
        if (w.owner?.notice != null) { openTileRecovery(w); return }
        val names = ArrayList<String>()
        val labels = ArrayList<String>()
        if (mvWins.size < maxTiles) { names.add("add"); labels.add("Add Screen") }
        if (mvWins.size > 1) { names.add("full"); labels.add("Full Screen") }
        names.add("change"); labels.add("Change Channel")
        names.add("playback"); labels.add(if (w.owner == null) "Start playback" else "Stop playback")
        names.add("remove"); labels.add("Remove Screen")
        names.add("cc"); labels.add("Captions…")
        names.add("quality"); labels.add("Quality (all screens)")
        names.add("exit"); labels.add("Exit Multiview")
        names.add("close"); labels.add("Close")
        openDialog(Dialog(w.guide + " " + chName(w.guide), "", labels, 5000) { i ->
            when (names[i]) {
                "add" -> openGuideForTile(-1)
                "full" -> { mvFullId = w.id; showToast("Back returns to Multiview") }
                "change" -> openGuideForTile(mvSel)
                "playback" -> toggleTilePlayback(w)
                "remove" -> mvRemove(mvSel)
                "cc" -> openCaptions(w)
                "quality" -> openPlaybackQuality()
                "exit" -> exitMultiview()
            }
        })
    }

    private fun openTileRecovery(w: MvWin) {
        val owner = w.owner ?: return
        val failed = owner.notice == RecoveryState.FAILED
        val labels = if (failed) listOf("Retry", "Stop playback", "Remove", "Close") else listOf("Stop playback", "Remove", "Close")
        openDialog(Dialog(owner.recoveryTitle,
            if (failed) owner.error else "Connection lost. Attempting to reconnect…", labels) { i ->
            if (w.owner === owner) {
                when (labels[i]) {
                    "Retry" -> retryRecovery(w)
                    "Stop playback" -> stopTilePlayback(w)
                    "Remove" -> leaveRecovery(w)
                }
            }
        })
    }

    private fun mvMove(k: Int) {
        val n = mvWins.size
        if (n < 2) return
        if (mvLayout != MultiviewLayout.BALANCED) {
            val dx = when (k) { KeyEvent.KEYCODE_DPAD_LEFT -> -1; KeyEvent.KEYCODE_DPAD_RIGHT -> 1; else -> 0 }
            val dy = when (k) { KeyEvent.KEYCODE_DPAD_UP -> -1; KeyEvent.KEYCODE_DPAD_DOWN -> 1; else -> 0 }
            selectUnifiedTile(focusedMultiviewNeighbor(focusedTileRects(), mvSel, dx, dy))
            return
        }
        val cols = 2
        val i = mvSel
        val col = i % cols
        val r = i / cols
        var t = i
        when (k) {
            KeyEvent.KEYCODE_DPAD_LEFT -> if (col > 0) t = i - 1
            KeyEvent.KEYCODE_DPAD_RIGHT -> if (col < cols - 1 && i + 1 < n) t = i + 1
            KeyEvent.KEYCODE_DPAD_UP -> if (r > 0) t = i - cols
            KeyEvent.KEYCODE_DPAD_DOWN -> t = if (i + cols < n) i + cols else if (n == 3 && i == 1) 2 else i
        }
        if (t != i) {
            mvSel = t
            applyAudio()
        }
    }

    private fun multiKey(k: Int, ok: Boolean, repeat: Int): Boolean {
        if (mvFullId != null) {       // one tile full screen: only Back does anything (a held OK must not remove the tile)
            val w = mvWins.firstOrNull { it.id == mvFullId }
            if (ok && repeat == 0 && w?.owner?.notice != null) openTileRecovery(w)
            if (k == KeyEvent.KEYCODE_BACK) mvFullId = null
            return k == KeyEvent.KEYCODE_BACK || ok || k == KeyEvent.KEYCODE_DPAD_UP || k == KeyEvent.KEYCODE_DPAD_DOWN || k == KeyEvent.KEYCODE_DPAD_LEFT || k == KeyEvent.KEYCODE_DPAD_RIGHT
        }
        when {
            ok -> {
                if (repeat == 0) mvOkPending = true
                else if (repeat >= 1 && mvOkPending) { mvOkPending = false; mvRemove(mvSel) }
            }
            k == KeyEvent.KEYCODE_BACK -> {
                if (mvBackArmed) { handler.removeCallbacks(mvBackReset); mvBackArmed = false; exitMultiview() }
                else { mvBackArmed = true; showToast("Press Back again to exit Multiview"); handler.removeCallbacks(mvBackReset); handler.postDelayed(mvBackReset, 3000) }
            }
            k == KeyEvent.KEYCODE_DPAD_UP || k == KeyEvent.KEYCODE_DPAD_DOWN || k == KeyEvent.KEYCODE_DPAD_LEFT || k == KeyEvent.KEYCODE_DPAD_RIGHT -> mvMove(k)
            else -> return false
        }
        return true
    }

    private fun pickerKey(k: Int, ok: Boolean): Boolean {
        val items = pickItems
        when {
            k == KeyEvent.KEYCODE_BACK -> picker = null
            k == KeyEvent.KEYCODE_DPAD_UP -> pickCursor = maxOf(0, pickCursor - 1)
            k == KeyEvent.KEYCODE_DPAD_DOWN -> pickCursor = minOf(items.size - 1, pickCursor + 1)
            ok -> {
                val ch = items.getOrNull(pickCursor)
                val p = picker
                picker = null
                if (ch != null && p != null) { if (p < 0) mvAdd(ch.guide) else mvChange(p, ch.guide) }
            }
            else -> return false
        }
        return true
    }

    // ------------------------------------------------------------ fullscreen / bar
    private val hideBar = Runnable { barVisible = false }

    private fun showBar() {
        barVisible = true
        barSel = playIndex()
        handler.removeCallbacks(hideBar)
        handler.postDelayed(hideBar, 5000)
    }

    private fun touchBar() {
        handler.removeCallbacks(hideBar)
        handler.postDelayed(hideBar, 5000)
    }

    private fun enterFullscreen(on: Boolean) {
        fullscreen = on
        barVisible = false
        handler.removeCallbacks(hideBar)
        if (!on) section = Section.LIST
    }

    private fun barPress(label: String? = barButtons.getOrNull(barSel)) {
        when (label) {
            "Play/Pause" -> togglePlayback()
            "Stop" -> stopCurrentPlayback()
            "−30m" -> seekPlayback(-1_800_000)
            "+30m" -> seekPlayback(1_800_000)
            "-5m" -> seekPlayback(-300000)
            "+5m" -> seekPlayback(300000)
            "-15s" -> seekPlayback(-15000)
            "+30s" -> seekPlayback(30000)
            "Live" -> seekToLive(player)
            "Record" -> { recordCurrent(); return }
            "Quality" -> { openPlaybackQuality(); return }
            "Fullscreen" -> { enterFullscreen(true); return }
            "CC" -> { openCaptions(); return }
            "Multiview" -> { enterMultiview(); return }
            "Guide" -> { openGuideFromFullscreen(); return }
        }
        touchBar()
    }

    private fun zap(delta: Int) {
        if (playMode == PlayMode.REC) return
        if (visible.isEmpty()) return
        cursor = (cursor + delta).mod(visible.size)
        // CH+/CH- only changes channel in fullscreen; in the windowed view it just moves the list cursor
        if (fullscreen) tune(visible[cursor].guide, 400)
    }

    // ------------------------------------------------------------ keys
    /** Returns true when the key was consumed. */
    fun onKey(e: KeyEvent): Boolean {
        if (dlg?.notices == true) return false
        if (screen != Screen.MAIN) return false
        val isOk = e.keyCode == KeyEvent.KEYCODE_DPAD_CENTER || e.keyCode == KeyEvent.KEYCODE_ENTER || e.keyCode == KeyEvent.KEYCODE_NUMPAD_ENTER
        if (layer == Layer.MULTI && dlg == null && picker == null && isOk && e.action == KeyEvent.ACTION_UP) {
            // short press opens the window menu on release; a long press (handled on key-down) removes the window instead
            if (mvOkPending) { mvOkPending = false; openMvMenu() }
            return true
        }
        if (e.action != KeyEvent.ACTION_DOWN) {
            // swallow the matching key-up for keys we handle, so the system doesn't act on them
            return when (e.keyCode) {
                KeyEvent.KEYCODE_DPAD_UP, KeyEvent.KEYCODE_DPAD_DOWN, KeyEvent.KEYCODE_DPAD_LEFT, KeyEvent.KEYCODE_DPAD_RIGHT,
                KeyEvent.KEYCODE_DPAD_CENTER, KeyEvent.KEYCODE_ENTER, KeyEvent.KEYCODE_BACK -> true
                KeyEvent.KEYCODE_CHANNEL_UP, KeyEvent.KEYCODE_CHANNEL_DOWN,
                KeyEvent.KEYCODE_PAGE_UP, KeyEvent.KEYCODE_PAGE_DOWN -> layer == Layer.GUIDE || layer == Layer.MULTI && mvGuide
                else -> false
            }
        }
        val k = if (e.keyCode == KeyEvent.KEYCODE_ESCAPE) KeyEvent.KEYCODE_BACK else e.keyCode
        if (searchOpen) return searchKey(k, isOk)
        if (layer == Layer.MULTI) {
            if (k == KeyEvent.KEYCODE_MEDIA_STOP) {
                dlg = null; mvOkPending = false
                stopCurrentPlayback(); return true
            }
            if (dlg != null) return if (isOk && e.repeatCount > 0) true else dialogKey(k, isOk)
            if (picker != null) return pickerKey(k, isOk)
            if (mvGuide) {
                if (k == KeyEvent.KEYCODE_CHANNEL_UP || k == KeyEvent.KEYCODE_PAGE_UP) { pageGuideRows(-1); return true }
                if (k == KeyEvent.KEYCODE_CHANNEL_DOWN || k == KeyEvent.KEYCODE_PAGE_DOWN) { pageGuideRows(1); return true }
                return guideKey(k, isOk)
            }
            return multiKey(k, isOk, e.repeatCount)
        }
        if (layer == Layer.GUIDE && dlg == null && !fullscreen) {
            if (k == KeyEvent.KEYCODE_CHANNEL_UP || k == KeyEvent.KEYCODE_PAGE_UP) { pageGuideRows(-1); return true }
            if (k == KeyEvent.KEYCODE_CHANNEL_DOWN || k == KeyEvent.KEYCODE_PAGE_DOWN) { pageGuideRows(1); return true }
        }
        // media keys work everywhere
        when (k) {
            KeyEvent.KEYCODE_MEDIA_STOP -> { stopCurrentPlayback(); return true }
            KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE -> { togglePlayback(); return true }
            KeyEvent.KEYCODE_MEDIA_PLAY -> { player.play(); return true }
            KeyEvent.KEYCODE_MEDIA_PAUSE -> { player.pause(); return true }
            KeyEvent.KEYCODE_MEDIA_REWIND -> { seekPlayback(-15000); return true }
            KeyEvent.KEYCODE_MEDIA_FAST_FORWARD -> { seekPlayback(30000); return true }
            KeyEvent.KEYCODE_CHANNEL_UP -> { zap(-1); return true }
            KeyEvent.KEYCODE_CHANNEL_DOWN -> { zap(1); return true }
        }
        val ok = k == KeyEvent.KEYCODE_DPAD_CENTER || k == KeyEvent.KEYCODE_ENTER || k == KeyEvent.KEYCODE_NUMPAD_ENTER
        if (dlg != null) return dialogKey(k, ok)
        val recovery = if (layer == Layer.MAIN) liveRecovery else null
        if (recovery != null) {
            if (k == KeyEvent.KEYCODE_BACK) { backToGuide(); return true }
            if ((fullscreen || section != Section.TOP) && (k == KeyEvent.KEYCODE_DPAD_LEFT || k == KeyEvent.KEYCODE_DPAD_RIGHT)) {
                if (!fullscreen) section = Section.BAR
                recoverySel = if (recovery == RecoveryState.FAILED && k == KeyEvent.KEYCODE_DPAD_RIGHT) 1 else 0
                return true
            }
            if (ok && (fullscreen || section == Section.BAR)) {
                if (e.repeatCount == 0) {
                    if (recovery == RecoveryState.FAILED && recoverySel == 0) retryRecovery() else backToGuide()
                }
                return true
            }
        }
        if (fullscreen) return fullscreenKey(k, ok)
        if (layer == Layer.RECS) return recsKey(k, ok)
        if (layer == Layer.GUIDE) return guideKey(k, ok)
        return windowedKey(k, ok)
    }

    private fun dialogKey(k: Int, ok: Boolean): Boolean {
        val d = dlg ?: return false
        if (d.autoCloseMs > 0) { handler.removeCallbacks(dlgTimeout); handler.postDelayed(dlgTimeout, d.autoCloseMs) }
        when {
            k == KeyEvent.KEYCODE_BACK -> dlg = null
            k == KeyEvent.KEYCODE_DPAD_UP -> dlgSel = maxOf(0, dlgSel - 1)
            k == KeyEvent.KEYCODE_DPAD_DOWN -> dlgSel = minOf(d.options.size - 1, dlgSel + 1)
            k == KeyEvent.KEYCODE_DPAD_LEFT || k == KeyEvent.KEYCODE_DPAD_RIGHT -> {}
            ok -> { val i = dlgSel; dlg = null; d.onPick(i) }
            else -> return false
        }
        return true
    }

    private fun recsKey(k: Int, ok: Boolean): Boolean {
        val rows = recRows
        if (recInTabs) {
            when {
                k == KeyEvent.KEYCODE_DPAD_LEFT -> { recTab = 0; recCursor = 0 }
                k == KeyEvent.KEYCODE_DPAD_RIGHT -> { recTab = 1; recCursor = 0 }
                k == KeyEvent.KEYCODE_DPAD_DOWN || ok -> recInTabs = false
                k == KeyEvent.KEYCODE_BACK -> closeRecs()
                else -> return false
            }
            return true
        }
        when {
            k == KeyEvent.KEYCODE_DPAD_UP -> if (recCursor == 0) recInTabs = true else recCursor--
            k == KeyEvent.KEYCODE_DPAD_DOWN -> if (recCursor < rows.size - 1) recCursor++
            k == KeyEvent.KEYCODE_DPAD_RIGHT -> rows.getOrNull(recCursor)?.let { recDelete(it) }
            k == KeyEvent.KEYCODE_DPAD_LEFT -> { recTab = 0; recCursor = 0 }
            ok -> rows.getOrNull(recCursor)?.let { recOk(it) }
            k == KeyEvent.KEYCODE_BACK -> if (recCursor > 0) recCursor = 0 else closeRecs()
            else -> return false
        }
        return true
    }

    private fun fullscreenKey(k: Int, ok: Boolean): Boolean {
        val rec = playMode == PlayMode.REC
        if (barVisible) {
            when {
                k == KeyEvent.KEYCODE_BACK -> { barVisible = false; handler.removeCallbacks(hideBar) }
                k == KeyEvent.KEYCODE_DPAD_LEFT -> { barSel = maxOf(0, barSel - 1); touchBar() }
                k == KeyEvent.KEYCODE_DPAD_RIGHT -> { barSel = minOf(barButtons.size - 1, barSel + 1); touchBar() }
                k == KeyEvent.KEYCODE_DPAD_UP && !rec -> openGuideFromFullscreen()    // quick key for the guide
                k == KeyEvent.KEYCODE_DPAD_UP || k == KeyEvent.KEYCODE_DPAD_DOWN -> touchBar()    // channels change only with CH+/CH- (a stray d-pad press must not clear the rewind buffer)
                ok -> barPress()
                else -> return false
            }
            return true
        }
        when {
            k == KeyEvent.KEYCODE_BACK -> if (rec) leaveRecPlayback() else enterFullscreen(false)
            k == KeyEvent.KEYCODE_DPAD_UP && !rec -> openGuideFromFullscreen()        // quick key for the guide
            k == KeyEvent.KEYCODE_DPAD_UP || k == KeyEvent.KEYCODE_DPAD_DOWN || k == KeyEvent.KEYCODE_DPAD_LEFT || k == KeyEvent.KEYCODE_DPAD_RIGHT || ok -> showBar()
            else -> return false
        }
        return true
    }

    private fun windowedKey(k: Int, ok: Boolean): Boolean {
        when (section) {
            Section.TOP -> when {
                k == KeyEvent.KEYCODE_DPAD_LEFT -> {
                    if (topSel >= TOP_FILTER0) { setGuideChannelFilter(GuideFilter.entries[maxOf(0, filter - 1)]); topSel = TOP_FILTER0 + filter; applyFilter() }
                    else topSel = maxOf(TOP_GUIDE, topSel - 1)
                }
                k == KeyEvent.KEYCODE_DPAD_RIGHT -> {
                    if (topSel >= TOP_FILTER0) { setGuideChannelFilter(GuideFilter.entries[minOf(FILTER_NAMES.size - 1, filter + 1)]); topSel = TOP_FILTER0 + filter; applyFilter() }
                    else topSel = minOf(TOP_SET, topSel + 1)
                }
                k == KeyEvent.KEYCODE_DPAD_UP -> if (topSel >= TOP_FILTER0) topSel = TOP_GUIDE
                k == KeyEvent.KEYCODE_DPAD_DOWN -> if (topSel < TOP_FILTER0) topSel = TOP_FILTER0 + filter else section = Section.LIST
                ok && topSel == TOP_RECS -> openRecs()
                ok && topSel == TOP_GUIDE -> openGuide()
                ok && topSel == TOP_SET -> openSettings()
                ok -> section = Section.LIST
                k == KeyEvent.KEYCODE_BACK -> section = Section.LIST
                else -> return false
            }
            Section.LIST -> when {
                k == KeyEvent.KEYCODE_DPAD_UP -> if (cursor == 0) { section = Section.TOP; topSel = TOP_FILTER0 + filter } else cursor--
                k == KeyEvent.KEYCODE_DPAD_DOWN -> if (cursor < visible.size - 1) cursor++
                k == KeyEvent.KEYCODE_DPAD_LEFT || k == KeyEvent.KEYCODE_DPAD_RIGHT -> { if (current != null) { section = Section.BAR; barSel = playIndex() } }
                ok -> {
                    val ch = visible.getOrNull(cursor) ?: return true
                    if (current == ch.guide && message.isEmpty() && playMode == PlayMode.LIVE) enterFullscreen(true) else tune(ch.guide)
                }
                k == KeyEvent.KEYCODE_BACK -> {
                    if (cursor > 0) cursor = 0 else { section = Section.TOP; topSel = TOP_FILTER0 + filter }
                }
                else -> return false
            }
            Section.BAR -> when {
                k == KeyEvent.KEYCODE_DPAD_LEFT -> barSel = maxOf(0, barSel - 1)
                k == KeyEvent.KEYCODE_DPAD_RIGHT -> barSel = minOf(barButtons.size - 1, barSel + 1)
                k == KeyEvent.KEYCODE_DPAD_UP || k == KeyEvent.KEYCODE_DPAD_DOWN || k == KeyEvent.KEYCODE_BACK -> section = Section.LIST
                ok -> barPress()
                else -> return false
            }
        }
        return true
    }
}
