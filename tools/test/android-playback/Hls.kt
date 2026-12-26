package androidx.media3.exoplayer.hls
class HlsManifest(val mediaPlaylist: Playlist) {
    class Playlist(val mediaSequence: Long, val segments: List<Segment>)
    class Segment(val url: String, val relativeStartTimeUs: Long, val durationUs: Long)
}
