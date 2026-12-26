package com.netscooby.rooftoptv

import android.content.Context
import android.os.Build
import android.os.SystemClock
import android.util.AtomicFile
import androidx.media3.common.C
import androidx.media3.common.Format
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.Timeline
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.analytics.AnalyticsListener
import androidx.media3.exoplayer.source.LoadEventInfo
import androidx.media3.exoplayer.source.MediaLoadData
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.util.UUID
import java.util.concurrent.Executors

/** One serial, bounded disk queue shared by all players. Samples never enter this queue. */
class IncidentStore(context: Context) {
    private val dir = File(context.filesDir, "playback-incidents").apply { mkdirs() }
    companion object {
        private val writer = Executors.newSingleThreadExecutor { r -> Thread(r, "playback-incidents").apply { isDaemon = true } }
        private val pending = java.util.concurrent.atomic.AtomicInteger()
    }
    @Volatile var error = ""
        private set
    fun save(id: String, body: String) {
        if (pending.incrementAndGet() > 12) { pending.decrementAndGet(); error = "Report queue full"; return }
        writer.execute {
            try {
                require(body.toByteArray(Charsets.UTF_8).size <= 256 * 1024)
                val file = AtomicFile(File(dir, "$id.json"))
                val stream = file.startWrite()
                try { stream.write(body.toByteArray(Charsets.UTF_8)); file.finishWrite(stream) }
                catch (e: Exception) { file.failWrite(stream); throw e }
                // IDs sort by creation time; updating a checkpoint cannot evict newer incidents.
                files().drop(6).forEach { AtomicFile(it).delete() }
                error = ""
            } catch (e: Exception) { error = "Incident save failed: " + e.javaClass.simpleName }
            finally { pending.decrementAndGet() }
        }
    }
    fun files(): List<File> = dir.listFiles()?.filter { it.name.endsWith(".json") || it.name.endsWith(".json.bak") }?.map { File(dir, it.name.removeSuffix(".bak")) }?.distinctBy { it.name }?.sortedByDescending { it.name } ?: emptyList()
    fun read(file: File): JSONObject = JSONObject(AtomicFile(file).readFully().toString(Charsets.UTF_8))
}

/** Main-thread owned per live selection; survives media reattachments but detaches on owner stop. */
@androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)
class PlaybackDiagnostics(private val ctx: Context, private val store: IncidentStore,
    private val channel: String, private val identity: String, private var player: ExoPlayer) : AnalyticsListener {
    var qualityMode = "Automatic"
    private var estimatedBandwidth: Long? = null
    val bandwidthEstimate: Long? get() = estimatedBandwidth
    private var lastQualityFormat: String? = null
    private val window = IncidentWindow()
    private val events = java.util.ArrayDeque<JSONObject>()
    private val metadata = JSONObject().put("channel", channel).put("player", identity)
        .put("version", ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName)
        .put("device", Build.MANUFACTURER + " " + Build.MODEL).put("android", Build.VERSION.RELEASE)
        .put("schema", 1).put("publicationTiming", "Not observed: client load times and HTTP Date are not server segment publication times")
    private var id: String? = null
    private var pre = JSONArray()
    private var leadEvents = JSONArray()
    private val after = java.util.ArrayDeque<IncidentSample>()
    private val incidentEvents = java.util.ArrayDeque<JSONObject>()
    private var begin = 0L
    private var stableAt = 0L
    private var lastTick = 0L
    private var lastSnapshot = 0L
    private var last: IncidentSample? = null
    private var lastTrigger = 0L
    private var cooldown = 0L
    private data class Segment(val path: String, val start: Long, val end: Long)
    private val segments = java.util.ArrayDeque<Segment>()
    private var surfaceReady = true
    private val retries = LinkedHashMap<Long, Int>()
    init { player.addAnalyticsListener(this); window.transition(SystemClock.elapsedRealtime()) }
    private fun sampleJson(s: IncidentSample) = JSONObject().put("elapsedMs", s.at).put("positionMs", s.position).put("periodPositionMs", s.progressPosition)
        .put("qualityMode", s.qualityMode ?: JSONObject.NULL).put("rendition", s.rendition ?: JSONObject.NULL)
        .put("estimatedBandwidth", s.bandwidth ?: JSONObject.NULL)
        .put("bufferAheadMs", s.ahead).put("liveOffsetMs", s.offset ?: JSONObject.NULL)
        .put("state", s.state).put("playWhenReady", s.wants).put("loading", s.loading).put("isPlaying", s.playing)
        .put("renderedFrames", s.rendered ?: JSONObject.NULL).put("droppedFrames", s.dropped ?: JSONObject.NULL)
        .put("contentWallTimeMs", s.reference ?: JSONObject.NULL).put("segmentAtPlayheadEstimate", s.segmentReference ?: JSONObject.NULL)
    fun event(kind: String, detail: String, checkpoint: Boolean = false) {
        val bytes = detail.toByteArray(Charsets.UTF_8)
        val bounded = if (bytes.size > 480) bytes.copyOf(480).toString(Charsets.UTF_8) else detail
        val e = JSONObject().put("elapsedMs", SystemClock.elapsedRealtime()).put("wallTimeMs", System.currentTimeMillis())
            .put("kind", kind).put("detail", bounded)
        events.addLast(e); while (events.size > 80) events.removeFirst()
        if (id != null) { incidentEvents.addLast(e); while (incidentEvents.size > 120) {
            val critical = setOf("incident", "recovery trigger", "recovery action", "clear media", "reattach", "Watch start", "Watch finished", "Watch failure", "lease replacement", "position discontinuity", "player replaced")
            val victim = incidentEvents.drop(40).firstOrNull { it.optString("kind") !in critical } ?: incidentEvents.elementAt(40)
            incidentEvents.remove(victim)
        } }
        if (checkpoint && id != null) persist("checkpoint")
    }
    fun transition(reason: String) { if (reason == "media reattach" || reason == "view/player transfer") segments.clear(); event("expected transition", reason); window.transition(SystemClock.elapsedRealtime()) }
    fun bind(next: ExoPlayer) {
        event("player replaced", "old=" + System.identityHashCode(player) + " new=" + System.identityHashCode(next), true)
        player.removeAnalyticsListener(this); player = next; player.addAnalyticsListener(this); transition("view/player transfer")
    }
    fun trigger(reason: String, manual: Boolean = false) {
        val now = SystemClock.elapsedRealtime()
        if (!manual && (!window.canTrigger(now) || now < cooldown)) return
        lastTrigger = now; stableAt = 0
        if (id == null) {
            id = "%013d-%s".format(System.currentTimeMillis(), UUID.randomUUID().toString().take(8))
            begin = now; pre = JSONArray(window.history.map(::sampleJson)); leadEvents = JSONArray(events.toList())
            after.clear(); incidentEvents.clear()
            event("incident", reason)
            persist("checkpoint") // First evidence survives a subsequent force-close/reboot.
        } else event("related trigger", reason)
    }
    fun tick() {
        val now = SystemClock.elapsedRealtime()
        if (now - lastTick < 1000) return
        lastTick = now
        val counters = player.videoDecoderCounters?.also { it.ensureUpdated() }
        val offset = player.currentLiveOffset.takeUnless { it == C.TIME_UNSET }
        val timeline = player.currentTimeline
        val timelineWindow = if (timeline.isEmpty) null else timeline.getWindow(player.currentMediaItemIndex, Timeline.Window())
        val start = timelineWindow?.windowStartTimeMs ?: C.TIME_UNSET
        val periodPosition = player.currentPosition + (timelineWindow?.positionInFirstPeriodMs ?: 0L)
        val segment = segments.lastOrNull { periodPosition >= it.start && periodPosition < it.end }
        val segmentRef = segment?.let { "${it.path} mediaStartMs=${it.start} mediaEndMs=${it.end} periodPositionMs=$periodPosition" }
        val s = IncidentSample(now, player.currentPosition, player.totalBufferedDuration, offset, player.playbackState,
            player.playWhenReady, player.isLoading, player.isPlaying,
            if (player.videoFormat == null) null else counters?.renderedOutputBufferCount, counters?.droppedBufferCount,
            if (start == C.TIME_UNSET) null else start + player.currentPosition, segmentRef, periodPosition, qualityMode, player.videoFormat?.let { "${it.width}x${it.height} ${it.bitrate}bps ${it.codecs}" }, estimatedBandwidth)
        if (!surfaceReady) window.transition(now)
        val reason = window.sample(s)
        if (reason != null) trigger(reason)
        if (id != null) {
            after.addLast(s); while (after.size > 120) after.removeFirst()
            val old = last
            val healthy = s.wants && s.playing && old != null && s.progressPosition > old.progressPosition &&
                (s.rendered == null || old.rendered == null || s.rendered > old.rendered)
            if (healthy && now - lastTrigger >= 1000) { if (stableAt == 0L) stableAt = now } else stableAt = 0
            if (stableAt != 0L && now - stableAt >= 10000) finish("stable for 10 seconds")
            else if (now - begin >= 120000) finish("120-second capture limit; continuing stall suppressed until progress returns")
            else if (now - lastSnapshot >= 5000) persist("checkpoint")
        }
        if (id == null && s.playing && last?.let { s.progressPosition > it.progressPosition && (s.rendered == null || it.rendered == null || s.rendered > it.rendered) } == true) cooldown = 0
        last = s
    }
    private fun persist(status: String) {
        val key = id ?: return
        lastSnapshot = SystemClock.elapsedRealtime()
        val report = JSONObject().put("id", key).put("status", status).put("metadata", JSONObject(metadata.toString()))
            .put("startElapsedMs", begin).put("preSamples", pre).put("preEvents", leadEvents)
            .put("samples", JSONArray(after.map(::sampleJson))).put("events", JSONArray(incidentEvents.toList()))
        store.save(key, report.toString(2))
    }
    private fun finish(reason: String) { event("capture finished", reason); persist(reason); id = null; cooldown = Long.MAX_VALUE }
    fun close() { if (id != null) finish("selection ended before post-window completed"); player.removeAnalyticsListener(this) }
    override fun onPositionDiscontinuity(t: AnalyticsListener.EventTime, old: Player.PositionInfo, next: Player.PositionInfo, reason: Int) {
        event("position discontinuity", "reason=$reason old=${old.positionMs} new=${next.positionMs} oldItem=${old.mediaItemIndex} newItem=${next.mediaItemIndex} beforeOffsetMs=${last?.offset} afterOffsetMs=${player.currentLiveOffset} beforeContentWallMs=${last?.reference}", true)
        if (reason == Player.DISCONTINUITY_REASON_SEEK || reason == Player.DISCONTINUITY_REASON_SEEK_ADJUSTMENT) transition("user/player seek")
    }
    override fun onPlaybackStateChanged(t: AnalyticsListener.EventTime, state: Int) {
        event("player state", "state=$state")
        if (state == Player.STATE_BUFFERING && player.playWhenReady) trigger("Media3 rebuffer")
    }
    override fun onPlayWhenReadyChanged(t: AnalyticsListener.EventTime, wants: Boolean, reason: Int) {
        event("playWhenReady", "value=$wants reason=$reason"); window.transition(SystemClock.elapsedRealtime())
    }
    override fun onSurfaceSizeChanged(t: AnalyticsListener.EventTime, width: Int, height: Int) { surfaceReady = width > 0 && height > 0; transition("surface ${width}x$height") }
    override fun onRenderedFirstFrame(t: AnalyticsListener.EventTime, output: Any, renderTimeMs: Long) { transition("first frame/surface") }
    override fun onVideoDecoderInitialized(t: AnalyticsListener.EventTime, name: String, timestamp: Long, duration: Long) {
        metadata.put("decoder", name); event("decoder initialized", "$name durationMs=$duration")
    }
    override fun onVideoInputFormatChanged(t: AnalyticsListener.EventTime, format: Format, reuse: androidx.media3.exoplayer.DecoderReuseEvaluation?) {
        metadata.put("videoFormat", format.toString())
        val rendition = "${format.width}x${format.height} ${format.bitrate}bps ${format.codecs}"
        if (lastQualityFormat != rendition) { event("quality switch", "$qualityMode $rendition"); lastQualityFormat = rendition }
    }
    override fun onBandwidthEstimate(t: AnalyticsListener.EventTime, totalLoadTimeMs: Int, totalBytesLoaded: Long, bitrateEstimate: Long) {
        estimatedBandwidth = bitrateEstimate.takeIf { it > 0 }
    }
    override fun onDroppedVideoFrames(t: AnalyticsListener.EventTime, count: Int, elapsed: Long) { event("dropped frames", "count=$count intervalMs=$elapsed") }
    override fun onAudioUnderrun(t: AnalyticsListener.EventTime, size: Int, duration: Long, elapsed: Long) { event("audio underrun", "bytes=$size durationMs=$duration sinceFeedMs=$elapsed") }
    override fun onVideoCodecError(t: AnalyticsListener.EventTime, error: Exception) { event("video codec error", error.javaClass.simpleName + ": " + error.message, true) }
    override fun onAudioCodecError(t: AnalyticsListener.EventTime, error: Exception) { event("audio codec error", error.javaClass.simpleName + ": " + error.message, true) }
    override fun onPlayerError(t: AnalyticsListener.EventTime, error: PlaybackException) { event("media player error", error.errorCodeName, true) }
    private fun load(kind: String, info: LoadEventInfo, data: MediaLoadData, error: IOException? = null) {
        val status = (error as? androidx.media3.datasource.HttpDataSource.InvalidResponseCodeException)?.responseCode
        val headers = info.responseHeaders.filterKeys { it.equals("Date", true) || it.equals("Last-Modified", true) }
        event(kind, "task=${info.loadTaskId} type=${data.dataType} segment=${info.uri.path} " +
            "loadEventElapsedMs=${info.elapsedRealtimeMs} durationMs=${info.loadDurationMs} bytes=${info.bytesLoaded} " +
            "mediaStartMs=${data.mediaStartTimeMs} mediaEndMs=${data.mediaEndTimeMs} " +
            "retry=${retries[info.loadTaskId] ?: 0} http=${status ?: "not exposed"} headers=$headers error=${error?.javaClass?.simpleName ?: "none"}")
    }
    override fun onLoadStarted(t: AnalyticsListener.EventTime, info: LoadEventInfo, data: MediaLoadData) { load("media load start", info, data) }
    override fun onLoadCompleted(t: AnalyticsListener.EventTime, info: LoadEventInfo, data: MediaLoadData) {
        if (data.dataType == C.DATA_TYPE_MEDIA && data.mediaStartTimeMs != C.TIME_UNSET && data.mediaEndTimeMs > data.mediaStartTimeMs) {
            segments.addLast(Segment(info.uri.path.orEmpty().take(180), data.mediaStartTimeMs, data.mediaEndTimeMs))
            while (segments.size > 48) segments.removeFirst()
        }
        load("media load complete", info, data)
    }
    override fun onLoadCanceled(t: AnalyticsListener.EventTime, info: LoadEventInfo, data: MediaLoadData) { load("media load canceled", info, data) }
    override fun onLoadError(t: AnalyticsListener.EventTime, info: LoadEventInfo, data: MediaLoadData, error: IOException, canceled: Boolean) {
        retries[info.loadTaskId] = (retries[info.loadTaskId] ?: 0) + 1
        while (retries.size > 64) retries.remove(retries.keys.first())
        load("media load error retryTask canceled=$canceled", info, data, error)
    }
}
