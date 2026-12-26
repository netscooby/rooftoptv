package com.netscooby.rooftoptv

import android.os.SystemClock
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.Player
import androidx.media3.common.Timeline
import java.util.Locale

/** Formats the position for both single-view and zoom controls. */
internal class PlaybackClock(private val elapsedMs: () -> Long = SystemClock::elapsedRealtime) : Player.Listener {
    private var timelineAtMs = elapsedMs()

    fun reset() { timelineAtMs = elapsedMs() }

    override fun onMediaItemTransition(mediaItem: MediaItem?, reason: Int) = reset()
    override fun onTimelineChanged(timeline: Timeline, reason: Int) { timelineAtMs = elapsedMs() }

    fun label(player: Player, recording: Boolean = false): String {
        val duration = player.duration
        if (player.playbackState == Player.STATE_IDLE || player.currentMediaItem == null ||
            duration == C.TIME_UNSET || duration <= 0) {
            reset()
            return ""
        }
        val position = player.currentPosition
        if (recording) return "${format(position / 1000)} / ${format(duration / 1000)}"

        val windowOffset = (duration - position).coerceAtLeast(0L)
        val liveOffset = player.currentLiveOffset
        val window = if (player.currentTimeline.isEmpty) null else
            player.currentTimeline.getWindow(player.currentMediaItemIndex, Timeline.Window())
        val targetOffset = window?.liveConfiguration?.targetOffsetMs ?: C.TIME_UNSET
        val defaultPosition = window?.defaultPositionMs ?: C.TIME_UNSET
        val behind = when {
            !player.isCurrentMediaItemDynamic -> windowOffset
            defaultPosition >= 0 -> {
                // Use the actual Go Live point, including segment/keyframe
                // rounding. Project between updates, bounded by published media;
                // a stale playlist must not create an imaginary edge.
                val projection = (elapsedMs() - timelineAtMs).coerceIn(0L, (duration - defaultPosition).coerceAtLeast(0L))
                (defaultPosition + projection - position).coerceAtLeast(0L)
            }
            liveOffset != C.TIME_UNSET && targetOffset >= 0 -> (liveOffset - targetOffset).coerceAtLeast(0L)
            else -> {
                windowOffset
            }
        }
        return if (behind < 8_000) "LIVE" else "-${format(Math.round(behind / 1000.0))}"
    }

    private fun format(seconds: Long): String {
        val hours = seconds / 3600
        val minutes = seconds / 60 % 60
        val remainder = seconds % 60
        return if (hours > 0) String.format(Locale.getDefault(), "%d:%02d:%02d", hours, minutes, remainder)
        else String.format(Locale.getDefault(), "%d:%02d", minutes, remainder)
    }
}
