package androidx.media3.common

object C { const val TIME_UNSET = -9223372036854775807L }
class MediaItem
class LiveConfiguration(var targetOffsetMs: Long = C.TIME_UNSET)
class Timeline(val isEmpty: Boolean = false, val window: Window = Window()) {
    class Window(var defaultPositionMs: Long = 0, var liveConfiguration: LiveConfiguration? = LiveConfiguration())
    fun getWindow(index: Int, target: Window): Window = window
}
interface Player {
    val duration: Long
    val currentPosition: Long
    val currentLiveOffset: Long
    val currentTimeline: Timeline
    val currentMediaItemIndex: Int
    val playbackState: Int
    val currentMediaItem: MediaItem?
    val isCurrentMediaItemDynamic: Boolean
    fun isCommandAvailable(command: Int): Boolean = true
    fun seekTo(positionMs: Long) {}
    fun seekToDefaultPosition() {}
    interface Listener {
        fun onMediaItemTransition(mediaItem: MediaItem?, reason: Int) {}
        fun onTimelineChanged(timeline: Timeline, reason: Int) {}
    }
    companion object {
        const val STATE_IDLE = 1; const val STATE_READY = 3
        const val COMMAND_SEEK_IN_CURRENT_MEDIA_ITEM = 5
        const val COMMAND_SEEK_TO_DEFAULT_POSITION = 4
    }
}
