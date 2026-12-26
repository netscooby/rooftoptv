package com.netscooby.rooftoptv

import android.os.SystemClock
import androidx.media3.exoplayer.ExoPlayer
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout

class HttpError(val code: Int, message: String, val reason: String = "") : Exception(message)
class WatchHealth(val alive: Boolean, val reason: String = "")
data class Lease(val guide: String, val generation: String, val attachment: Int, val request: String) {
    val recording get() = guide == "5.1"
}

/** Blocking API fixture for the real playback owner and gate. */
class Api(private val broker: Broker, private val multiview: Boolean = true, val sid: Int = broker.ids.incrementAndGet()) {
    val pendingQuality: String? = null
    fun discoverQuality(): String? = null
    var lastLayout: Boolean? = null
    fun layoutPath(multiview: Boolean, current: String): String { lastLayout = multiview; return current }

    private var lease: Lease? = null
    val brokered get() = lease != null
    val recordingBacked get() = lease?.recording == true
    fun captureIdentity() = lease?.let { "fixture/live/${it.generation}" }
    fun diagnosticIdentity() = "viewer=$sid lease=$lease"
    fun url(path: String) = "http://test.invalid$path"
    fun playbackOwner(@Suppress("UNUSED_PARAMETER") recover: Boolean = false) = Api(broker, multiview)
    fun watch(guide: String, mv: Boolean, request: String): String {
        check(mv == multiview)
        val current = broker.watch(sid, guide, request)
        lease = current
        return if (current.recording) "/rec/active/index.m3u8" else "/hls/$guide/index.m3u8"
    }
    fun ping(guide: String, mv: Boolean): WatchHealth {
        check(mv == multiview)
        return broker.ping(sid, guide, lease)
    }
    fun stop(guide: String, mv: Boolean, @Suppress("UNUSED_PARAMETER") prompt: Boolean = false, request: String = "") {
        check(mv == multiview)
        broker.stop(sid, guide, request, lease)
    }
    fun cancelWatch(guide: String, mv: Boolean, request: String) {
        check(mv == multiview)
        broker.stop(sid, guide, request, null)
    }
}

class Broker {
    val ids = AtomicInteger()
    private val leases = mutableMapOf<Int, Lease>()
    private val watches = mutableListOf<String>()
    private val pings = mutableMapOf<Int, Int>()
    private val pendingOnce = mutableSetOf("15.1")
    private val cancelled = mutableSetOf<Pair<Int, String>>()
    @Volatile var pingTimeout = false
    @Volatile var capacity = 4
    @Volatile var hold: Hold? = null

    class Hold(val guide: String) {
        val entered = CountDownLatch(1)
        val reply = CountDownLatch(1)
    }

    fun watch(sid: Int, guide: String, request: String): Lease {
        synchronized(this) { watches.add(guide) }
        val wait = hold?.takeIf { it.guide == guide }
        if (wait != null) {
            wait.entered.countDown()
            check(wait.reply.await(8, TimeUnit.SECONDS)) { "held Watch did not receive a reply" }
        }
        synchronized(this) {
            if (pendingOnce.remove(guide)) throw HttpError(429, "Waiting for source", "source_starting")
            val live = leases.values.filterNot { it.recording }.map { it.guide }.toSet()
            if (guide != "5.1" && guide !in live && live.size + 1 >= capacity)
                throw HttpError(429, "All tuners are in use", "no_tuner")
            // A held success may arrive after cancellation, to exercise the client's second cleanup.
            if (wait == null) check((sid to request) !in cancelled)
            val generation = leases.values.firstOrNull { it.guide == guide }?.generation ?: ("g-" + ids.incrementAndGet())
            return Lease(guide, generation, ids.incrementAndGet(), request).also { leases[sid] = it }
        }
    }

    @Synchronized fun ping(sid: Int, guide: String, lease: Lease?): WatchHealth {
        pings[sid] = (pings[sid] ?: 0) + 1
        if (pingTimeout) throw java.net.SocketTimeoutException("test heartbeat")
        return WatchHealth(lease != null && lease.guide == guide && leases[sid] == lease)
    }
    @Synchronized fun stop(sid: Int, guide: String, request: String, lease: Lease?) {
        if (request.isNotEmpty()) cancelled.add(sid to request)
        val current = leases[sid] ?: return
        if (current.guide == guide && (current == lease || current.request == request)) leases.remove(sid)
    }
    @Synchronized fun lease(sid: Int) = leases[sid]
    @Synchronized fun watches(guide: String) = watches.count { it == guide }
    @Synchronized fun pings(sid: Int) = pings[sid] ?: 0
    @Synchronized fun cancelled(sid: Int) = cancelled.any { it.first == sid }
}

fun main() = runBlocking {
    val scope = CoroutineScope(coroutineContext + SupervisorJob())
    val broker = Broker()
    val gate = WatchGate()
    val players = List(4) { ExoPlayer() }
    val tiles = mutableListOf<LivePlayback>()
    fun start(tile: Int, guide: String, retry: Boolean = false): LivePlayback =
        LivePlayback(scope, gate, players[tile], Api(broker), guide, true, 0, log = {}).also { it.start(retry = retry) }
    suspend fun await(label: String, condition: () -> Boolean) {
        try { withTimeout(12_000) { while (!condition()) delay(20) } }
        catch (e: Exception) { throw AssertionError(label, e) }
    }
    fun snapshot() = tiles.map { broker.lease(it.api.sid) }
    fun healthy(index: Int, lease: Lease?) {
        val tile = tiles[index]
        check(tile.verified && tile.notice == null && tile.player === players[index] && tile.player.isPlaying)
        check(broker.lease(tile.api.sid) == lease)
        val uri = tile.player.item?.uri.orEmpty()
        check(if (lease?.recording == true) "/rec/active/" in uri else ("/hls/" + tile.guide + "/") in uri)
    }
    try {
        listOf("5.1", "7.1", "9.1", "11.1").forEachIndexed { i, g -> tiles += start(i, g) }
        await("four verified tiles") { tiles.all { it.verified } }
        players[0].bandwidth(8_000_000)
        check(tiles[0].diagnostics == null && tiles[0].bandwidthEstimate == 8_000_000L)
        players[0].bandwidth(-1)
        check(tiles[0].bandwidthEstimate == null)
        println("PASS quality throughput remains available with incident recording disabled")
        snapshot().forEachIndexed(::healthy)
        check(tiles[0].api.recordingBacked)

        // Match Controller.mvStart: stop the old owner and bind a new owner to the same player.
        val original = snapshot()
        tiles[1].stop()
        await("old live lease detached") { broker.lease(tiles[1].api.sid) == null }
        tiles[1] = start(1, "13.1")
        await("other live tile changed") { tiles[1].verified }
        for (i in listOf(0, 2, 3)) healthy(i, original[i])
        val live = snapshot()

        tiles[0].stop()
        tiles[0] = start(0, "15.1")
        await("pending then hard capacity denial") { tiles[0].notice == RecoveryState.FAILED }
        check(tiles[0].recoveryTitle == "No tuners available")
        check(tiles[0].error == "Select Retry when a tuner is available." && tiles[0].player.item == null)
        check(broker.watches("15.1") == 2 && broker.lease(tiles[0].api.sid) == null)
        for (i in 1..3) healthy(i, live[i])
        println("PASS recording-backed tile capacity denial leaves three live tiles and their leases healthy")

        val held = Broker.Hold("15.1")
        broker.hold = held
        broker.capacity = 5
        tiles[0].stop()
        tiles[0] = start(0, "15.1", retry = true)
        await("manual Retry entered Watch") { held.entered.count == 0L }
        check(broker.watches("15.1") == 3)
        val previousWatches = broker.watches("9.1")
        val otherPings = broker.pings(tiles[3].api.sid)
        val otherPosition = players[3].currentPosition
        SystemClock.offset += 11_000
        players[2].mediaError()
        await("interrupted tile reached queued recovery and healthy tile pinged") {
            tiles[2].notice == RecoveryState.RETRYING && broker.pings(tiles[3].api.sid) > otherPings
        }
        check(tiles[2].recoveryTitle == "Stream interrupted")
        check(broker.watches("9.1") == previousWatches && broker.lease(tiles[2].api.sid) == live[2])
        healthy(1, live[1]); healthy(3, live[3])
        check(players[3].currentPosition > otherPosition)

        val cancelledSid = tiles[0].api.sid
        tiles[0].stop()
        await("Stop cancels held acquisition") { broker.cancelled(cancelledSid) }
        tiles[0] = start(0, "17.1")
        held.reply.countDown()
        await("new tile and queued recovery verified") { tiles[0].verified && tiles[2].verified }
        check(broker.lease(cancelledSid) == null && players[0].item!!.uri.contains("/hls/17.1/"))
        val recovered = broker.lease(tiles[2].api.sid)!!
        check(recovered.generation == live[2]!!.generation && recovered.attachment != live[2]!!.attachment)
        check(broker.watches("9.1") == previousWatches + 1)
        healthy(1, live[1]); healthy(3, live[3])
        println("PASS Watch queue delays recovery without stopping healthy tiles; late success is cleaned up after Stop")

        val startupBroker = Broker().apply { capacity = 0 }
        val startupPlayer = ExoPlayer()
        val startup = LivePlayback(scope, gate, startupPlayer, Api(startupBroker, multiview = false), "15.1", false, 0, log = {})
        try {
            startup.start(singleStartupAttempt = true)
            await("startup denial needs explicit Retry") { startup.notice == RecoveryState.FAILED }
            delay(1400)
            check(startupBroker.watches("15.1") == 1 && startupPlayer.item == null)
            check(startupBroker.lease(startup.api.sid) == null)
            println("PASS startup makes one Watch even when the source reports pending")
        } finally {
            startup.stop()
        }

        val timeoutBroker = Broker()
        val timeoutPlayer = ExoPlayer()
        val longManifest = androidx.media3.exoplayer.hls.HlsManifest(
            androidx.media3.exoplayer.hls.HlsManifest.Playlist(10, listOf(
                androidx.media3.exoplayer.hls.HlsManifest.Segment("seg_10.ts",0,120_000_000))))
        timeoutPlayer.currentManifest = longManifest
        val timeoutOwner = LivePlayback(scope, gate, timeoutPlayer, Api(timeoutBroker, multiview=false),
            "19.1", false, 0, log={})
        try {
            timeoutOwner.start()
            await("timeout test established") { timeoutOwner.verified }
            val lease = timeoutBroker.lease(timeoutOwner.api.sid)
            timeoutBroker.pingTimeout = true
            repeat(3) {
                val before = timeoutBroker.pings(timeoutOwner.api.sid)
                SystemClock.offset += 11000
                await("heartbeat timed out") { timeoutBroker.pings(timeoutOwner.api.sid) > before }
            }
            check(timeoutBroker.watches("19.1")==1 && timeoutPlayer.item != null && timeoutOwner.notice==null)
            check(timeoutBroker.lease(timeoutOwner.api.sid)==lease)
            // A short media stall recovers in place while heartbeat requests are failing.
            timeoutPlayer.stalled = true; timeoutPlayer.totalBufferedDuration = 0
            delay(700); timeoutPlayer.stalled = false; delay(600)
            check(timeoutBroker.watches("19.1")==1)
            // A longer stall is bounded by the existing 20-second progress deadline.
            timeoutPlayer.stalled = true
            val stoppedAt = timeoutPlayer.currentPosition
            SystemClock.offset += 18000; delay(600)
            check(timeoutBroker.watches("19.1")==1 && timeoutPlayer.item != null)
            SystemClock.offset += 4000
            await("stalled media reattached") { timeoutBroker.watches("19.1")==2 && timeoutOwner.verified }
            check(timeoutBroker.lease(timeoutOwner.api.sid)?.generation==lease?.generation)
            check(timeoutPlayer.currentPosition >= stoppedAt)
            println("PASS heartbeat-only timeouts keep media/lease; short stall recovers in place; bounded stalled recovery resumes the saved segment")
            // Make the retained segment expire before another recovery attachment.
            timeoutPlayer.nextManifest = androidx.media3.exoplayer.hls.HlsManifest(
                androidx.media3.exoplayer.hls.HlsManifest.Playlist(11, listOf(
                    androidx.media3.exoplayer.hls.HlsManifest.Segment("seg_11.ts",0,120_000_000))))
            timeoutPlayer.mediaError()
            await("expired resume fell back and played") { timeoutBroker.watches("19.1")==3 && timeoutOwner.verified }
            check(timeoutPlayer.currentPosition < stoppedAt)
            println("PASS expired saved segment falls back to live default")
            delay(600)
            val seeks = timeoutPlayer.seekCount
            val defaultSeeks = timeoutPlayer.defaultSeekCount
            timeoutPlayer.mediaError()
            await("saved seek applied before verification") { timeoutBroker.watches("19.1")==4 && timeoutPlayer.seekCount>seeks }
            timeoutPlayer.mediaError(httpStatus=404)
            await("missing retained media recovered at default") { timeoutOwner.verified }
            check(timeoutPlayer.defaultSeekCount==defaultSeeks+1 && timeoutBroker.watches("19.1")==4)
            println("PASS saved-content HTTP 404 falls back once without another Watch")
        } finally { timeoutOwner.stop() }

        val decodeBroker = Broker()
        val decodePlayer = ExoPlayer()
        val decodeOwner = LivePlayback(scope, gate, decodePlayer, Api(decodeBroker), "7.1", true, 0, log = {})
        try {
            decodeOwner.start()
            await("decoder test playing") { decodeOwner.verified }
            decodePlayer.mediaError(code = "ERROR_CODE_DECODER_INIT_FAILED")
            await("decoder error requires Retry") { decodeOwner.notice == RecoveryState.FAILED }
            check(decodeOwner.recoveryTitle == "Device cannot decode this stream")
            check(decodeOwner.error.contains("This device"))
            delay(600)
            check(decodeBroker.watches("7.1") == 1)
            println("PASS local decoder failure has device-specific message and does not loop Watch requests")
        } finally { decodeOwner.stop() }

        val handoffBroker = Broker()
        val originalPlayer = ExoPlayer()
        val handoff = LivePlayback(scope, gate, originalPlayer, Api(handoffBroker, multiview = false),
            "5.1", false, 0, log = {})
        try {
            val pending = Broker.Hold("5.1")
            handoffBroker.hold = pending
            handoff.start()
            await("single-view Watch pending") { pending.entered.count == 0L }
            val tilePlayer = ExoPlayer()
            handoff.replacePlayerAtLiveEdge(tilePlayer)
            handoff.changeLayout(true)
            pending.reply.countDown()
            await("pending Watch attached to its replacement player") { handoff.verified }
            check(handoff.mv && handoff.api.lastLayout == true)
            check(originalPlayer.item == null && tilePlayer.item?.uri?.contains("/rec/active/") == true)
            val lease = handoffBroker.lease(handoff.api.sid)
            handoff.changeLayout(false)
            check(!handoff.mv && handoff.api.lastLayout == false)
            check(lease?.recording == true)
            val replacement = ExoPlayer()
            handoff.replacePlayerAtLiveEdge(replacement)
            tilePlayer.mediaError()
            check(tilePlayer.item == null && replacement.isPlaying && handoff.notice == null)
            check(replacement.item?.uri?.contains("/rec/active/") == true)
            check(handoffBroker.watches("5.1") == 1 && handoffBroker.lease(handoff.api.sid) == lease)
            println("PASS player rebind preserves pending Watch and recording-backed lease")
        } finally {
            handoffBroker.hold?.reply?.countDown()
            handoff.stop()
        }
        await("rebound owner cleans up the original lease") { handoffBroker.lease(handoff.api.sid) == null }
    } finally {
        broker.hold?.reply?.countDown()
        tiles.forEach { it.stop() }
        scope.cancel()
    }
}
