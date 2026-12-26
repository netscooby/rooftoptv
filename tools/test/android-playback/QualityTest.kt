package com.netscooby.rooftoptv
import androidx.media3.common.MediaItem
import androidx.media3.exoplayer.ExoPlayer
fun main() {
    check(playbackRate(349721700) == "349.7 Mbps")
    check(playbackRate(6000000) == "6.0 Mbps")
    check(playbackRate(192000) == "192 kbps")
    check(playbackRate(null) == "unavailable")
    check(playbackRate(-1) == "unavailable")
    check(playbackRate(0) == "unavailable")
    check(PlaybackMode.saved(null, true) == PlaybackMode.COMPATIBILITY)
    check(PlaybackMode.saved(null, false) == PlaybackMode.NORMAL)
    check(PlaybackMode.saved("NORMAL", true) == PlaybackMode.NORMAL)
    check(PlaybackMode.saved("COMPATIBILITY", false) == PlaybackMode.COMPATIBILITY)
    check(PlaybackMode.saved("unknown", true) == PlaybackMode.COMPATIBILITY)
    check(PlaybackQuality.saved(null) == PlaybackQuality.AUTOMATIC)
    check(PlaybackQuality.saved("unknown") == PlaybackQuality.AUTOMATIC)
    val viewer = ExoPlayer()
    val other = ExoPlayer()
    val media = MediaItem.fromUri("http://fixture/master.m3u8")
    viewer.setMediaItem(media, 25000)
    val seeks = viewer.seekCount
    for (mode in PlaybackQuality.entries) {
        applyPlaybackQuality(viewer, mode)
        check(viewer.trackSelectionParameters.lowest == (mode == PlaybackQuality.LOW))
        check(viewer.trackSelectionParameters.highest == (mode == PlaybackQuality.HIGHEST || mode == PlaybackQuality.MEDIUM))
        check(viewer.trackSelectionParameters.maxHeight == if (mode == PlaybackQuality.MEDIUM) 720 else Int.MAX_VALUE)
        check(viewer.trackSelectionParameters.maxBitrate == if (mode == PlaybackQuality.MEDIUM) 3500000 else Int.MAX_VALUE)
        check(viewer.trackSelectionParameters.captions)
        check(viewer.item === media && viewer.currentPosition == 25000L)
        check(viewer.seekCount == seeks && viewer.defaultSeekCount == 0)
        check(!other.trackSelectionParameters.lowest && !other.trackSelectionParameters.highest)
    }
    println("PASS Automatic/Highest/Medium/Low use local track selection without seeking, replacing media, changing captions, or affecting another player")
}
