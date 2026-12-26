package com.netscooby.rooftoptv

// JVM-only regressions for the Android recovery policy, with no Media3/network/Android runtime.
fun main() {
    var checks = 0
    fun expect(name: String, actual: Boolean) {
        check(actual) { name }
        println("PASS $name"); checks++
    }
    val r = StreamRecovery()
    r.reset(1000)
    r.sample(1500, 0.0, true, true)
    r.sample(2000, 0.0, true, true)
    expect("readiness without progress is not playback", r.state == RecoveryState.RETRYING)
    r.sample(2500, 0.5, true, true)
    r.sample(3000, 1.0, true, true)
    expect("two advances verify playback", r.state == RecoveryState.PLAYING)
    r.sample(8000, 1.0, true, false)
    expect("short buffering is tolerated", r.state == RecoveryState.PLAYING)
    r.sample(23000, 1.0, true, false)
    expect("stalled playback interrupts", r.state == RecoveryState.INTERRUPTED)
    r.sample(23500, 1.5, true, true)
    r.sample(24000, 2.0, true, true)
    expect("stale media cannot clear interruption", r.state == RecoveryState.INTERRUPTED)
    expect("retry starts once", r.beginAttempt(25000) && !r.beginAttempt(25000) && r.attempts == 1)
    r.sample(25500, 0.0, true, true)
    r.sample(26000, 120.0, true, true)
    expect("seek is not verified recovery", r.state == RecoveryState.RETRYING)
    r.sample(51000, 120.0, true, true)
    expect("unverified attempt times out", r.state == RecoveryState.INTERRUPTED)
    expect("second retry has bounded backoff", r.backoffMs() == 3000L && r.beginAttempt(54000))
    r.failedAttempt()
    expect("third retry has bounded backoff", r.backoffMs() == 7000L && r.beginAttempt(61000))
    r.failedAttempt(); r.interrupt()
    expect("no fourth automatic attempt", r.state == RecoveryState.FAILED && !r.beginAttempt(62000))
    r.reset(63000); r.interrupt()
    expect("manual retry gets a fresh budget", r.backoffMs() == 1000L && r.beginAttempt(64000) && r.attempts == 1)
    r.sample(64500, 0.0, true, true)
    r.sample(65000, 0.5, true, true)
    r.sample(65500, 1.0, true, true)
    expect("actual recovery dismisses interruption", r.state == RecoveryState.PLAYING && !r.interrupted)
    for (i in 1..41) r.sample(65500 + i * 500L, 1 + i * 0.5, true, true)
    expect("sustained progress restores retry budget", r.attempts == 0)
    r.sample(120000, 21.5, false, true)
    expect("intentional pause is not a stall", r.state == RecoveryState.PLAYING)
    r.requireRetry()
    r.interrupt()
    expect("capacity or administrative release requires manual retry",
        r.state == RecoveryState.FAILED && !r.beginAttempt(121000))
    r.reset(122000)
    r.sample(122500, 30.0, false, false)
    expect("paused transferred attachment survives another layout change",
        r.canCarry(true) && !r.canCarry(false))
    r.interrupt()
    expect("an interrupted transfer is not eligible to carry", !r.canCarry(true))
    val startup = SourceStartupWait()
    expect("startup pending remains distinct from hard tuner exhaustion",
        !startup.shouldWait("no_tuner", 0) && startup.shouldWait("source_starting", 1000)
            && startup.shouldWait("recording_priority", 44999))
    expect("source startup wait is bounded", !startup.shouldWait("source_starting", 46000))
    val replacement = SourceStartupWait()
    val denied = StreamRecovery()
    expect("pending tile replacement does not mask hard capacity denial",
        replacement.shouldWait("source_starting", 0) && !replacement.shouldWait("no_tuner", 1000)
            && !replacement.shouldWait("stream_limit", 1000))
    denied.requireRetry()
    expect("hard denial never starts automatic recovery", !denied.beginAttempt(45000))
    println("$checks Android policy checks passed")
}
