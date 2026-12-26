package androidx.media3.common

class MediaItem private constructor(val uri: String) {
    companion object { fun fromUri(uri: String) = MediaItem(uri) }
}
class Timeline(val isEmpty: Boolean = true) {
    class Window { val positionInFirstPeriodMs = 0L }
    fun getWindow(index: Int, window: Window) = window
}
class PlaybackException(val errorCodeName: String) : Exception()
interface Player {
    interface Listener {
        fun onTimelineChanged(timeline: Timeline, reason: Int) {}
        fun onPlayerError(error: PlaybackException) {}
        fun onPlaybackStateChanged(state: Int) {}
    }
    companion object { const val STATE_ENDED = 4; const val STATE_READY = 3 }
}

class TrackSelectionParameters(val lowest: Boolean = false, val highest: Boolean = false, val captions: Boolean = true,
    val maxHeight: Int = Int.MAX_VALUE, val maxBitrate: Int = Int.MAX_VALUE) {
    fun buildUpon() = Builder(lowest, highest, captions, maxHeight, maxBitrate)
    class Builder(var lowest: Boolean, var highest: Boolean, val captions: Boolean, var maxHeight: Int, var maxBitrate: Int) {
        fun setForceLowestBitrate(value: Boolean) = apply { lowest = value }
        fun setForceHighestSupportedBitrate(value: Boolean) = apply { highest = value }
        fun setMaxVideoSize(width: Int, height: Int) = apply { maxHeight = height }
        fun setMaxVideoBitrate(value: Int) = apply { maxBitrate = value }
        fun build() = TrackSelectionParameters(lowest, highest, captions, maxHeight, maxBitrate)
    }
}
