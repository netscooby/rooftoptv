package com.netscooby.rooftoptv

import androidx.media3.common.*

private class SeekPlayer : Player {
    override var duration = 100_000L
    override var currentPosition = 73_000L
    override val currentLiveOffset = C.TIME_UNSET
    override var currentTimeline = Timeline(window = Timeline.Window(88_000L))
    override val currentMediaItemIndex = 0
    override val playbackState = Player.STATE_READY
    override val currentMediaItem = MediaItem()
    override var isCurrentMediaItemDynamic = true
    var commands = setOf(Player.COMMAND_SEEK_IN_CURRENT_MEDIA_ITEM, Player.COMMAND_SEEK_TO_DEFAULT_POSITION)
    val seeks = mutableListOf<Long>()
    var liveSeeks = 0
    override fun isCommandAvailable(command: Int) = command in commands
    override fun seekTo(positionMs: Long) { seeks += positionMs }
    override fun seekToDefaultPosition() { liveSeeks++ }
}

fun main() {
    // A 15-second delay plus a 30-second skip must seek to Go Live, not 3 seconds into the future.
    for (delta in listOf(15_000L, 30_000L, 300_000L, 1_800_000L)) {
        val player = SeekPlayer()
        seekLiveBy(player, delta)
        check(player.liveSeeks == 1 && player.seeks.isEmpty())
    }
    for (position in listOf(87_500L, 88_000L, 92_000L)) {
        val player = SeekPlayer().apply { currentPosition = position }
        repeat(5) { seekLiveBy(player, 30_000L) }
        check(player.liveSeeks == 0 && player.seeks.isEmpty()) { "Already-live skip must not rewind or seek into the future" }
    }
    val player = SeekPlayer().apply { currentPosition = 40_000L }
    seekLiveBy(player, 30_000)
    seekLiveBy(player, -15_000)
    seekLiveBy(player, -300_000)
    check(player.liveSeeks == 0 && player.seeks == listOf(70_000L, 25_000L, 0L))
    player.seeks.clear()
    player.currentTimeline.window.defaultPositionMs = 50_000L
    seekLiveBy(player, 30_000)
    check(player.liveSeeks == 1 && player.seeks.isEmpty()) { "Use the current rolling timeline" }
    for (dynamic in listOf(true, false)) {
        val fallback = SeekPlayer().apply {
            isCurrentMediaItemDynamic = dynamic
            currentTimeline.window.defaultPositionMs = C.TIME_UNSET
        }
        seekLiveBy(fallback, 300_000)
        check(fallback.seeks == listOf(98_000L) && fallback.liveSeeks == 0)
        fallback.duration = C.TIME_UNSET
        fallback.seeks.clear()
        seekLiveBy(fallback, 30_000)
        check(fallback.seeks.isEmpty())
    }
    val unavailable = SeekPlayer().apply { commands = emptySet() }
    seekLiveBy(unavailable, 30_000)
    check(unavailable.seeks.isEmpty() && unavailable.liveSeeks == 0)
    unavailable.commands = setOf(Player.COMMAND_SEEK_IN_CURRENT_MEDIA_ITEM)
    seekLiveBy(unavailable, 300_000)
    check(unavailable.seeks == listOf(98_000L) && unavailable.liveSeeks == 0)
    val empty = SeekPlayer().apply { currentTimeline = Timeline(isEmpty = true) }
    seekLiveBy(empty, 30_000)
    check(empty.seeks.isEmpty() && empty.liveSeeks == 0)
    println("PASS live skip overshoot/exact edge, repeated-live no-op, ordinary seeks, rolling timeline and unavailable fallbacks")
}
