package com.netscooby.rooftoptv

import android.os.SystemClock
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Timeline
import androidx.media3.exoplayer.hls.HlsManifest
import androidx.media3.datasource.HttpDataSource.InvalidResponseCodeException
import androidx.media3.common.Player
import androidx.media3.exoplayer.ExoPlayer
import java.util.UUID
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

/** Serialize tune requests across the main player and tiles; canceled owners never start queued work. */
class WatchGate {
    private val mutex = Mutex()
    suspend fun watch(api: Api, guide: String, mv: Boolean, requestId: String, valid: () -> Boolean): String? = mutex.withLock {
        if (!valid()) return@withLock null
        delay(350)
        if (!valid()) return@withLock null
        var acquired = false
        var handedOff = false
        try {
            val path = withContext(Dispatchers.IO) { api.watch(guide, mv, requestId).also { acquired = true } }
            if (!valid()) return@withLock null
            handedOff = true
            path
        } finally {
            // Also clean up a late success from a backend that ignores request cancellation.
            if (acquired && !handedOff) withContext(NonCancellable + Dispatchers.IO) {
                try { api.cancelWatch(guide, mv, requestId) } catch (_: Exception) {}
            }
        }
    }
}

/** One intended live selection, one viewer lease, and one recovery loop. Main-thread owned. */
@androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)
class LivePlayback(
    private val scope: CoroutineScope, private val gate: WatchGate, player: ExoPlayer,
    api: Api, val guide: String, mv: Boolean, private val stagger: Long,
    private val log: (String) -> Unit,
    val diagnostics: PlaybackDiagnostics? = null
) {
    var mv = mv
        private set
    var player = player
        private set
    private val policy = StreamRecovery()
    var api = api
        private set
    @Volatile var active = true
        private set
    var notice by mutableStateOf<RecoveryState?>(null)
        private set
    var verified by mutableStateOf(false)
        private set
    var error by mutableStateOf("")
        private set
    private var watchFailureReason = ""
    val recoveryTitle: String get() = when {
        watchFailureReason == "device_decoder" -> "Device cannot decode this stream"
        watchFailureReason == "no_nextgen_tuner" -> "No NextGen tuner available"
        watchFailureReason == "capture_failed" -> "Channel capture failed"
        notice != RecoveryState.FAILED -> "Stream interrupted"
        watchFailureReason == "no_tuner" -> "No tuners available"
        else -> "Unable to resume playback"
    }
    val loading: Boolean get() = !verified && notice == null
    val canCarry: Boolean get() = path != null && policy.canCarry(transferred)
    var path: String? = null
        private set
    var upgrade: Job? = null
    private var diagnosticJob: Job? = null
    private var qualityDiscovery: Job? = null
    private var job: Job? = null
    private var ping: Job? = null
    private var pingAt = 0L
    private var pingFailures = 0
    private var mediaEpoch = 0
    private var released = false
    private var restartLease = false
    private var transferred = false
    private var watchRequest = ""
    private var initialOnly = false
    private var resumePoint: ResumePoint? = null
    private var lastPlaybackPoint: ResumePoint? = null
    private var waitingResume = false
    private var resumeFallbackAvailable = false
    private var resumeWantedPlay = true

    private fun playlistSegments(manifest: HlsManifest) = manifest.mediaPlaylist.segments.map {
        ResumeSegment(it.url, it.relativeStartTimeUs / 1000, it.durationUs / 1000)
    }
    private fun bookmark(): ResumePoint? {
        val manifest = player.currentManifest as? HlsManifest ?: return null
        return saveResumePoint(api.captureIdentity(), manifest.mediaPlaylist.mediaSequence,
            manifest.mediaPlaylist.segments, player.currentPosition,
            { it.url }, { it.relativeStartTimeUs / 1000 }, { it.durationUs / 1000 })
    }
    private fun resolveResume(ready: Boolean = false) {
        if (!waitingResume) return
        val manifest = player.currentManifest as? HlsManifest
        if (manifest == null && !ready) return
        val point = resumePoint
        val target = if (manifest != null && point != null) resumePosition(point, api.captureIdentity(),
            manifest.mediaPlaylist.mediaSequence, playlistSegments(manifest)) else null
        waitingResume = false // seek/prepare callbacks may be synchronous
        resumeFallbackAvailable = target != null
        diagnostics?.event("resume decision", "position=${target ?: "live default"} savedSequence=${point?.sequence} sameCapture=${point?.capture == api.captureIdentity()} ${api.diagnosticIdentity()}", true)
        if (target != null) player.seekTo(target) else { resumePoint = null; player.seekToDefaultPosition() }
        if (resumeWantedPlay) player.play()
    }

    private val listener = object : Player.Listener {
        override fun onPlayerError(error: PlaybackException) {
            if (error.errorCodeName in setOf("ERROR_CODE_DECODER_INIT_FAILED", "ERROR_CODE_DECODER_QUERY_FAILED", "ERROR_CODE_DECODING_FAILED", "ERROR_CODE_DECODING_FORMAT_UNSUPPORTED", "ERROR_CODE_DECODING_FORMAT_EXCEEDS_CAPABILITIES")) {
                watchFailureReason = "device_decoder"
                fault("This device could not decode the video. Close another Multiview screen or try lower quality. The tuner may still be available.")
                policy.requireRetry(); publish()
                return
            }
            val unavailable = error.errorCodeName == "ERROR_CODE_BEHIND_LIVE_WINDOW" ||
                generateSequence(error.cause) { it.cause }.any { it is InvalidResponseCodeException && it.responseCode in listOf(404, 410) }
            if (resumeFallbackAvailable && unavailable) {
                resumeFallbackAvailable = false; resumePoint = null
                diagnostics?.event("resume fallback", "saved content unavailable; live default; ${error.errorCodeName}", true)
                policy.attached(SystemClock.elapsedRealtime())
                player.seekToDefaultPosition(); player.prepare()
                if (resumeWantedPlay) player.play()
            } else fault("Playback error: ${error.errorCodeName}")
        }
        override fun onTimelineChanged(timeline: Timeline, reason: Int) { if (!timeline.isEmpty) resolveResume() }
        override fun onPlaybackStateChanged(state: Int) {
            if (state == Player.STATE_READY) resolveResume(ready = true)
            if (state == Player.STATE_ENDED) fault("The live stream ended")
        }
    }
    // The quality screen needs only this small counter, not incident recording.
    var bandwidthEstimate: Long? = null
        private set
    private val bandwidthListener = object : androidx.media3.exoplayer.analytics.AnalyticsListener {
        override fun onBandwidthEstimate(t: androidx.media3.exoplayer.analytics.AnalyticsListener.EventTime,
            totalLoadTimeMs: Int, totalBytesLoaded: Long, bitrateEstimate: Long) {
            bandwidthEstimate = bitrateEstimate.takeIf { it > 0 }
        }
    }
    init { player.addListener(listener); player.addAnalyticsListener(bandwidthListener) }

    /** Rebind the current source without replacing the broker owner or its pending Watch. */
    fun replacePlayerAtLiveEdge(next: ExoPlayer) {
        check(active && next !== player)
        waitingResume = false; resumePoint = null; lastPlaybackPoint = null; resumeFallbackAvailable = false
        player.removeListener(listener)
        player.removeAnalyticsListener(bandwidthListener)
        player.stop()
        player.clearMediaItems()
        player = next
        next.addListener(listener)
        next.addAnalyticsListener(bandwidthListener)
        diagnostics?.bind(next)
        val url = path ?: return
        policy.attached(SystemClock.elapsedRealtime())
        next.setMediaItem(MediaItem.fromUri(url))
        next.prepare()
        next.play()
    }

    private fun publish() {
        val resumed = notice != null && policy.state == RecoveryState.PLAYING
        verified = policy.state == RecoveryState.PLAYING
        if (verified) { resumePoint = null; resumeFallbackAvailable = false }
        notice = if (policy.interrupted && !verified) policy.state else null
        if (resumed) log("playback resumed $guide")
    }
    private fun fault(reason: String) {
        if (!active || path == null || !player.playWhenReady || policy.state == RecoveryState.FAILED) return
        if (policy.state == RecoveryState.PLAYING) resumePoint = bookmark() ?: lastPlaybackPoint
        diagnostics?.event("recovery trigger", reason, true)
        diagnostics?.trigger(reason)
        error = reason
        if (initialOnly && !verified) policy.requireRetry()
        else if (policy.state == RecoveryState.RETRYING && policy.interrupted) policy.failedAttempt()
        else policy.interrupt()
        publish()
    }
    private fun clearMedia() {
        qualityDiscovery?.cancel(); qualityDiscovery = null
        diagnostics?.event("clear media", "position=${player.currentPosition} offset=${player.currentLiveOffset} ${api.diagnosticIdentity()}", true)
        waitingResume = false; resumeFallbackAvailable = false
        path = null; mediaEpoch++; ping?.cancel(); ping = null
        player.stop(); player.clearMediaItems()
    }
    fun changeLayout(multiview: Boolean) {
        mv = multiview
        val current = path ?: return
        val next = api.layoutPath(multiview, current)
        if (next == current) return
        resumePoint = bookmark()
        val position = player.currentPosition
        val wants = player.playWhenReady
        attach(next, if (resumePoint == null) position else null, wants, carried = true)
    }
    private fun attach(url: String, position: Long? = null, playWhenReady: Boolean = true, carried: Boolean = false) {
        val preserving = position == null && resumePoint != null && resumePoint?.capture == api.captureIdentity()
        diagnostics?.event("reattach", "position=${position ?: if (preserving) "saved segment pending timeline" else "live default"} ${api.diagnosticIdentity()} path=${android.net.Uri.parse(url).path}", true)
        diagnostics?.transition("media reattach")
        clearMedia()
        path = url; error = ""; watchFailureReason = ""; pingAt = SystemClock.elapsedRealtime(); pingFailures = 0
        transferred = carried
        policy.attached(pingAt)
        if (position != null && api.brokered) pingAt -= 10000
        waitingResume = preserving; resumeWantedPlay = playWhenReady
        if (!preserving) resumePoint = null
        if (preserving) player.pause() // Recovery only: resolve the saved segment before any live-default output.
        val item = MediaItem.fromUri(url)
        if (position == null) player.setMediaItem(item) else player.setMediaItem(item, position)
        player.prepare()
        if (!preserving) { if (playWhenReady) player.play() else player.pause() }
        if (api.pendingQuality != null) qualityDiscovery = scope.launch {
            delay(500)
            while (active && path == url) {
                val master = withContext(Dispatchers.IO) { runCatching { api.discoverQuality() }.getOrNull() }
                if (master != null && active && path == url) {
                    resumePoint = bookmark()
                    val position = player.currentPosition
                    val wants = player.playWhenReady
                    diagnostics?.event("renditions discovered", "preserving timeline at $position", true)
                    attach(api.url(master), if (resumePoint == null) position else null, wants)
                    return@launch
                }
                delay(1000)
            }
        }
    }
    private suspend fun acquire() {
        var requestId = ""
        var attached = false
        try {
            if (restartLease) {
                restartLease = false
                val old = api
                withContext(Dispatchers.IO) { try { old.stop(guide, mv, prompt = true) } catch (_: Exception) {} }
                if (!active) return
                api = old.playbackOwner(recover = true)
                diagnostics?.event("lease replacement", "old=${old.diagnosticIdentity()} new=${api.diagnosticIdentity()}", true)
            }
            requestId = UUID.randomUUID().toString()
            watchRequest = requestId
            val startup = SourceStartupWait()
            while (active) {
                try {
                    val watchAt = SystemClock.elapsedRealtime()
                    diagnostics?.event("Watch start", api.diagnosticIdentity(), true)
                    val next = try { gate.watch(api, guide, mv, requestId) { active } } finally {
                        diagnostics?.event("Watch finished", "waitMs=${SystemClock.elapsedRealtime() - watchAt} ${api.diagnosticIdentity()}", true)
                    } ?: return
                    if (active) {
                        attach(api.layoutPath(mv, api.url(next)))
                        attached = true
                    }
                    return
                } catch (e: HttpError) {
                    if (initialOnly || !startup.shouldWait(e.reason, SystemClock.elapsedRealtime())) throw e
                    delay(1000)
                }
            }
        } catch (e: CancellationException) { throw e }
        catch (e: Exception) {
            if (!active) return
            diagnostics?.event("Watch failure", e.javaClass.simpleName + ": " + (e as? HttpError)?.reason.orEmpty(), true)
            val reason = (e as? HttpError)?.reason.orEmpty()
            watchFailureReason = reason
            error = when (reason) {
                "no_tuner" -> "Select Retry when a tuner is available."
                "stream_limit" -> "Live stream limit reached. Select Retry when a stream closes."
                "released" -> "The tuner was released. Select Retry to tune again."
                else -> if (e is HttpError && e.code == 429) e.message.orEmpty()
                        else "Could not reach or start the stream"
            }
            when {
                initialOnly -> policy.requireRetry()
                reason in setOf("no_tuner", "no_nextgen_tuner", "capture_failed", "stream_limit", "released", "source_starting", "recording_priority") -> policy.requireRetry()
                else -> policy.failedAttempt()
            }
            log("watch $guide failed: ${e.message}")
        } finally {
            watchRequest = ""
            if (requestId.isNotEmpty() && !attached && active) {
                val session = api
                scope.launch(Dispatchers.IO + NonCancellable) {
                    try { session.cancelWatch(guide, mv, requestId) } catch (_: Exception) {}
                }
            }
        }
    }
    private fun heartbeat(now: Long) {
        if (path == null || ping?.isActive == true || now - pingAt < 10000) return
        pingAt = now
        val epoch = mediaEpoch
        val session = api
        ping = scope.launch {
            try {
                val health = withContext(Dispatchers.IO) { session.ping(guide, mv) }
                if (!active || epoch != mediaEpoch) return@launch
                diagnostics?.event("heartbeat success", "alive=${health.alive} reason=${health.reason}")
                pingFailures = 0
                if (health.reason == "released") {
                    error = "The tuner was released. Select Retry to tune again."
                    policy.requireRetry(); publish()
                } else if (!health.alive && policy.state == RecoveryState.PLAYING) fault("The stream session was lost")
            } catch (e: CancellationException) { throw e }
            catch (e: Exception) {
                diagnostics?.event("heartbeat failure", e.javaClass.simpleName)
                if (active && epoch == mediaEpoch && ++pingFailures >= 2)
                    diagnostics?.event("heartbeat recovery deferred", "media retained; aheadMs=${player.totalBufferedDuration}; wait for progress or existing 20-second stall deadline", true)
            }
        }
    }
    fun start(existing: String? = null, position: Long? = null, debounce: Long = 0, retry: Boolean = false,
              playWhenReady: Boolean = true, carried: Boolean = false, singleStartupAttempt: Boolean = false) {
        if (!active || job?.isActive == true) return
        diagnosticJob = diagnostics?.let { recorder ->
            scope.launch { while (isActive && active) { recorder.tick(); delay(1000) } }
        }
        initialOnly = singleStartupAttempt
        policy.reset(SystemClock.elapsedRealtime())
        if (retry) policy.interrupt()
        if (carried && existing != null) attach(existing, position, playWhenReady, carried = true)
        publish()
        job = scope.launch {
            if (debounce > 0) delay(debounce)
            if (!active) return@launch
            if (existing != null && !carried) attach(existing, position, playWhenReady)
            else if (existing == null && !retry) acquire()
            while (isActive && active) {
                if (initialOnly && policy.state == RecoveryState.INTERRUPTED) policy.requireRetry()
                if (policy.state == RecoveryState.PLAYING) initialOnly = false
                publish()
                when (policy.state) {
                    RecoveryState.FAILED -> { clearMedia(); releaseLease(); return@launch }
                    RecoveryState.INTERRUPTED -> {
                        diagnostics?.trigger("Rooftop TV recovery entry: " + error)
                        diagnostics?.event("recovery action", "clear=true restartLease=$restartLease backoffMs=${policy.backoffMs() + stagger} ${api.diagnosticIdentity()}", true)
                        clearMedia(); delay(policy.backoffMs() + stagger)
                        if (!active) return@launch
                        if (policy.beginAttempt(SystemClock.elapsedRealtime())) {
                            publish(); log("recovering $guide (${policy.attempts}/3)"); acquire()
                        }
                    }
                    else -> {
                        delay(500)
                        if (!active || path == null) continue
                        val now = SystemClock.elapsedRealtime()
                        if (policy.state == RecoveryState.PLAYING) bookmark()?.let { lastPlaybackPoint = it }
                        val timeline = player.currentTimeline
                        val windowOffset = if (timeline.isEmpty) 0L else timeline.getWindow(player.currentMediaItemIndex, Timeline.Window()).positionInFirstPeriodMs
                        val wasInterrupted = policy.state == RecoveryState.INTERRUPTED
                        policy.sample(now, (player.currentPosition + windowOffset) / 1000.0, player.playWhenReady, player.isPlaying)
                        if (!wasInterrupted && policy.state == RecoveryState.INTERRUPTED) {
                            if (resumePoint == null) resumePoint = bookmark() ?: lastPlaybackPoint
                            // First try the existing capture. Escalate only after an unsuccessful attachment.
                            if (policy.attempts > 0 && !api.recordingBacked) restartLease = true
                        }
                        heartbeat(now)
                    }
                }
            }
        }
    }
    private fun releaseLease(prompt: Boolean = false, requestId: String = "") {
        if (released) return
        released = true
        // Only the bounded detach outlives the UI scope. Watches/retries are canceled.
        val session = api
        scope.launch(Dispatchers.IO + NonCancellable) {
            try { session.stop(guide, mv, prompt, requestId) } catch (_: Exception) {}
        }
    }
    fun stop(release: Boolean = true, prompt: Boolean = true) {
        if (!active) return
        val requestId = watchRequest
        active = false; diagnosticJob?.cancel(); job?.cancel(); upgrade?.cancel()
        player.removeListener(listener); player.removeAnalyticsListener(bandwidthListener); clearMedia()
        diagnostics?.close()
        if (release) releaseLease(prompt, requestId)
    }
}
