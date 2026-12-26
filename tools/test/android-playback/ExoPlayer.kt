package androidx.media3.exoplayer

import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player

class ExoPlayer {
    var trackSelectionParameters = androidx.media3.common.TrackSelectionParameters()
    private val listeners = mutableSetOf<Player.Listener>()
    private val analytics = mutableSetOf<androidx.media3.exoplayer.analytics.AnalyticsListener>()
    fun addAnalyticsListener(listener: androidx.media3.exoplayer.analytics.AnalyticsListener) { analytics.add(listener) }
    fun removeAnalyticsListener(listener: androidx.media3.exoplayer.analytics.AnalyticsListener) { analytics.remove(listener) }
    fun bandwidth(value: Long) { analytics.toList().forEach {
        it.onBandwidthEstimate(androidx.media3.exoplayer.analytics.AnalyticsListener.EventTime(), 100, 1000, value)
    } }
    private var started = 0L
    private var position = 0L
    var item: MediaItem? = null
        private set
    var playWhenReady = false
        private set
    var stalled = false
        set(value) { position = currentPosition; started = System.nanoTime() / 1_000_000; field = value }
    val isPlaying get() = playWhenReady && item != null && !stalled
    var totalBufferedDuration = 12000L
    var currentManifest: Any? = null
    var nextManifest: Any? = null
    val currentTimeline get() = androidx.media3.common.Timeline(currentManifest == null)
    val currentMediaItemIndex = 0
    var seekCount = 0
    var defaultSeekCount = 0
    fun seekTo(target: Long) { seekCount++; position = target; started = System.nanoTime() / 1_000_000 }
    fun seekToDefaultPosition() { defaultSeekCount++; seekTo(0) }
    val currentLiveOffset get() = 1000L
    val currentPosition get() = position + if (isPlaying) System.nanoTime() / 1_000_000 - started else 0

    fun addListener(listener: Player.Listener) { listeners.add(listener) }
    fun removeListener(listener: Player.Listener) { listeners.remove(listener) }
    fun clearMediaItems() { item = null }
    fun setMediaItem(media: MediaItem, offset: Long = 0) { item = media; position = offset; nextManifest?.let { currentManifest = it; nextManifest = null } }
    fun prepare() { stalled = false; listeners.toList().forEach { it.onTimelineChanged(currentTimeline, 0) } }
    fun play() { started = System.nanoTime() / 1_000_000; playWhenReady = true }
    fun pause() { position = currentPosition; playWhenReady = false }
    fun stop() = pause()
    fun mediaError(httpStatus: Int? = null, code: String = "ERROR_CODE_IO_UNSPECIFIED") {
        val error = PlaybackException(code)
        if (httpStatus != null) error.initCause(androidx.media3.datasource.HttpDataSource.InvalidResponseCodeException(httpStatus))
        listeners.toList().forEach { it.onPlayerError(error) }
    }
}
