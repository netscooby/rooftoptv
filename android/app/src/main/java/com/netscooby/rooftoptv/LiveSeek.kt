package com.netscooby.rooftoptv

import androidx.media3.common.C
import androidx.media3.common.Player
import androidx.media3.common.Timeline

/** Forward skips that reach live use the player's safe live point, never future media. */
internal fun seekLiveBy(player: Player, deltaMs: Long) {
    if (player.currentTimeline.isEmpty ||
        !player.isCommandAvailable(Player.COMMAND_SEEK_IN_CURRENT_MEDIA_ITEM)) return
    val position = player.currentPosition
    val requested = (position + deltaMs).coerceAtLeast(0L)
    val window = player.currentTimeline.getWindow(player.currentMediaItemIndex, Timeline.Window())
    val live = if (player.isCurrentMediaItemDynamic &&
        player.isCommandAvailable(Player.COMMAND_SEEK_TO_DEFAULT_POSITION)) window.defaultPositionMs else C.TIME_UNSET
    if (deltaMs > 0 && live >= 0 && requested >= live) {
        // Already-live playback can be ahead of the default point. Do not rewind it.
        if (live > position + 1_000) player.seekToDefaultPosition()
        return
    }
    val end = if (player.duration > 0) (player.duration - 2_000).coerceAtLeast(0L)
        else if (live >= 0) live else return
    player.seekTo(requested.coerceAtMost(end))
}
