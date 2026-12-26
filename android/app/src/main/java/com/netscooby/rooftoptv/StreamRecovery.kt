package com.netscooby.rooftoptv

/** Clock-driven policy: neither player readiness nor a watch response proves recovery. */
enum class RecoveryState { PLAYING, INTERRUPTED, RETRYING, FAILED }

class StreamRecovery {
    var state = RecoveryState.RETRYING
        private set
    var attempts = 0
        private set
    var interrupted = false
        private set
    private var lastPosition: Double? = null
    private var lastSample = 0L
    private var lastProgress = 0L
    private var stableSince = 0L
    private var progressSamples = 0

    fun canCarry(transferred: Boolean): Boolean = !interrupted && (state == RecoveryState.PLAYING || transferred)

    fun reset(now: Long) {
        state = RecoveryState.RETRYING; attempts = 0; interrupted = false
        attached(now)
    }
    fun attached(now: Long) {
        lastPosition = null; lastSample = now; lastProgress = now
        progressSamples = 0; stableSince = 0
    }
    fun interrupt() {
        if (state == RecoveryState.FAILED || interrupted && state != RecoveryState.PLAYING) return
        state = RecoveryState.INTERRUPTED; interrupted = true; stableSince = 0
    }
    fun failedAttempt() {
        interrupted = true
        state = if (attempts >= 3) RecoveryState.FAILED else RecoveryState.INTERRUPTED
    }
    fun requireRetry() {
        interrupted = true
        state = RecoveryState.FAILED
    }
    fun beginAttempt(now: Long): Boolean {
        if (state != RecoveryState.INTERRUPTED) return false
        if (attempts >= 3) { state = RecoveryState.FAILED; return false }
        attempts++; state = RecoveryState.RETRYING; attached(now)
        return true
    }
    fun backoffMs(): Long = listOf(1000L, 3000L, 7000L)[attempts.coerceAtMost(2)]

    fun sample(now: Long, position: Double, wantsPlay: Boolean, ready: Boolean) {
        if (state == RecoveryState.INTERRUPTED || state == RecoveryState.FAILED) return
        val before = lastPosition
        val delta = if (before == null) 0.0 else position - before
        if (!wantsPlay) lastProgress = now // intentional pause is not a stall
        else if (ready && before != null && delta > 0.04 && delta < maxOf(2.5, (now - lastSample) / 500.0)) {
            if (now - lastProgress > 2000) { progressSamples = 0; stableSince = 0 }
            lastProgress = now; progressSamples++
            if (progressSamples >= 2 && state != RecoveryState.FAILED) {
                state = RecoveryState.PLAYING; interrupted = false
                if (stableSince == 0L) stableSince = now
                if (now - stableSince >= 20000) attempts = 0
            }
        } else if (before != null && (delta < -0.5 || delta > 2.5)) {
            lastProgress = now; progressSamples = 0 // seek/discontinuity is not proof of playback
        }
        lastPosition = position; lastSample = now
        if (wantsPlay && state == RecoveryState.PLAYING && now - lastProgress >= 20000) interrupt()
        else if (wantsPlay && state == RecoveryState.RETRYING && now - lastProgress >= 25000) failedAttempt()
    }
}

/** Source admission can take longer than interruption backoff without consuming that budget. */
class SourceStartupWait {
    private var deadline: Long? = null

    fun shouldWait(reason: String, now: Long): Boolean {
        if (reason != "source_starting" && reason != "recording_priority") return false
        val limit = deadline ?: (now + 45000L).also { deadline = it }
        return now < limit
    }
}
