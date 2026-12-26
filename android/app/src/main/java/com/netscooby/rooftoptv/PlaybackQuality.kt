package com.netscooby.rooftoptv

import androidx.media3.exoplayer.ExoPlayer
import java.util.Locale

fun playbackRate(bitsPerSecond: Long?): String = when {
    bitsPerSecond == null || bitsPerSecond <= 0 -> "unavailable"
    bitsPerSecond >= 1_000_000 -> String.format(Locale.ROOT, "%.1f Mbps", bitsPerSecond / 1_000_000.0)
    bitsPerSecond >= 1_000 -> "${kotlin.math.round(bitsPerSecond / 1_000.0).toLong()} kbps"
    else -> "$bitsPerSecond bps"
}

/** Installation-local intent. The server's manifest determines the available tracks. */
enum class PlaybackQuality(val label: String) {
    AUTOMATIC("Automatic"), HIGHEST("Highest"), MEDIUM("Medium"), LOW("Low");
    companion object { fun saved(value: String?) = entries.firstOrNull { it.name == value } ?: AUTOMATIC }
}

/** Media3 1.4.1 reselects tracks on the existing timeline; never seek or replace media here. */
fun applyPlaybackQuality(player: ExoPlayer, mode: PlaybackQuality) {
    player.trackSelectionParameters = player.trackSelectionParameters.buildUpon()
        .setForceLowestBitrate(mode == PlaybackQuality.LOW)
        .setForceHighestSupportedBitrate(mode == PlaybackQuality.HIGHEST || mode == PlaybackQuality.MEDIUM)
        .setMaxVideoSize(Int.MAX_VALUE, if (mode == PlaybackQuality.MEDIUM) 720 else Int.MAX_VALUE)
        .setMaxVideoBitrate(if (mode == PlaybackQuality.MEDIUM) 3500000 else Int.MAX_VALUE)
        .build()
}
