package com.netscooby.rooftoptv

import androidx.media3.common.*
import java.util.Locale

private class ClockPlayer : Player {
    override var duration = 100_000L
    override var currentPosition = 88_000L
    override var currentLiveOffset = 12_000L
    override var currentTimeline = Timeline(window = Timeline.Window(88_000L, LiveConfiguration(12_000L)))
    override val currentMediaItemIndex = 0
    override var playbackState = Player.STATE_READY
    override var currentMediaItem: MediaItem? = MediaItem()
    override var isCurrentMediaItemDynamic = true
}

fun main() {
    var now = 0L
    val clock = PlaybackClock { now }
    val player = ClockPlayer()
    for (safety in listOf(8_333L, 12_000L, 18_000L, 24_000L)) {
        player.currentTimeline.window.liveConfiguration!!.targetOffsetMs = safety
        for (segmentPhase in listOf(0L, 1_000L, 4_000L, 6_000L, 8_254L)) {
            player.currentLiveOffset = safety + segmentPhase
            check(clock.label(player) == "LIVE") { "Normal target/segment phase counted as timeshift" }
        }
        player.currentLiveOffset = safety + 20_000L
        player.currentPosition = 68_000L
        check(clock.label(player) == "-0:20")
        player.currentLiveOffset += 15_000L
        player.currentPosition -= 15_000L
        check(clock.label(player) == "-0:35")
        player.currentLiveOffset = safety
        player.currentPosition = 88_000L
        check(clock.label(player) == "LIVE") { "Old peak survived Go Live" }
    }
    player.currentLiveOffset = C.TIME_UNSET
    player.currentTimeline.window.defaultPositionMs = 88_000L
    clock.reset()
    check(clock.label(player) == "LIVE")
    now = 4_000; player.currentPosition = 92_000
    check(clock.label(player) == "LIVE")
    player.duration = 104_000; player.currentTimeline.window.defaultPositionMs = 92_000
    clock.onTimelineChanged(player.currentTimeline, 0)
    now = 8_000; player.currentPosition = 96_000
    check(clock.label(player) == "LIVE")
    player.duration = 124_000; player.currentTimeline.window.defaultPositionMs = 112_000
    clock.onTimelineChanged(player.currentTimeline, 0)
    check(clock.label(player) == "-0:16") { "Pause must accumulate extra delay without program-date-time" }
    // A rolling window reindexes both positions; no historical peak/seek adjustment applies.
    player.duration = 100_000; player.currentTimeline.window.defaultPositionMs = 88_000; player.currentPosition = 78_000
    clock.onTimelineChanged(player.currentTimeline, 0)
    check(clock.label(player) == "-0:10")
    player.currentPosition = 88_000
    check(clock.label(player) == "LIVE")
    now += 60_000
    check(clock.label(player) == "-0:12") { "Stale playlist projected beyond published media" }
    player.isCurrentMediaItemDynamic = false; player.currentPosition = 20_000
    check(clock.label(player) == "-1:20")
    check(clock.label(player, recording = true) == "0:20 / 1:40")
    val originalLocale = Locale.getDefault()
    try {
        Locale.setDefault(Locale.US)
        check(clock.label(player, recording = true) == "0:20 / 1:40")
        player.currentPosition = 7_384_000; player.duration = 11_045_000
        check(clock.label(player, recording = true) == "2:03:04 / 3:04:05")
        Locale.setDefault(Locale.forLanguageTag("ar-EG"))
        check(clock.label(player, recording = true) == "٢:٠٣:٠٤ / ٣:٠٤:٠٥")
        player.currentPosition = 20_000; player.duration = 100_000
        check(clock.label(player, recording = true) == "٠:٢٠ / ١:٤٠")
        check(clock.label(player) == "-١:٢٠")
    } finally { Locale.setDefault(originalLocale) }
    println("PASS playback clock preserves current-locale digits and hour/minute padding in English and Arabic")
    player.playbackState = Player.STATE_IDLE
    check(clock.label(player).isEmpty())
    println("PASS live clock: normal safety delay/segment phases, pause, rewind, Go Live, rolling/stale windows, recordings")
}
