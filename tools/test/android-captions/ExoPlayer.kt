package androidx.media3.exoplayer

import androidx.media3.common.*

class ExoPlayer {
    var currentTracks = Tracks(emptyList())
    var trackSelectionParameters = TrackSelectionParameters()
    private val listeners = mutableListOf<Player.Listener>()
    fun addListener(listener: Player.Listener) { listeners.add(listener) }
    fun tracks(vararg groups: Tracks.Group) {
        currentTracks = Tracks(groups.toList())
        listeners.forEach { it.onTracksChanged(currentTracks) }
    }
}
