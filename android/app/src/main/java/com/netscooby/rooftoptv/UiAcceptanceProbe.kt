package com.netscooby.rooftoptv

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.media3.common.Timeline
import androidx.media3.exoplayer.hls.HlsManifest
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/** Explicit debug-intent acceptance probe. Contains no URLs, preferences, viewer IDs or lease values. */
@Composable
@androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)
internal fun UiAcceptanceProbe(c: Controller, directory: File) {
    LaunchedEffect(c) {
        while (true) {
            val tiles = JSONArray()
            c.mvWins.forEach { tile ->
                val p = tile.player
                val timeline = p.currentTimeline
                val window = if (timeline.isEmpty) null else timeline.getWindow(p.currentMediaItemIndex, Timeline.Window())
                val counters = p.videoDecoderCounters?.also { it.ensureUpdated() }
                val playlist = (p.currentManifest as? HlsManifest)?.mediaPlaylist
                tiles.put(JSONObject().put("id", tile.id).put("guide", tile.guide)
                    .put("owner", tile.owner?.let(System::identityHashCode) ?: 0).put("player", System.identityHashCode(p))
                    .put("watchCalls", tile.owner?.api?.watchCalls ?: 0).put("sessionHash", tile.owner?.api?.sessionIdentityHash ?: 0)
                    .put("mode", tile.owner?.api?.playbackMode?.name ?: "").put("recordingBacked", tile.owner?.api?.recordingBacked == true)
                    .put("verified", tile.owner?.verified == true).put("state", p.playbackState).put("playing", p.isPlaying)
                    .put("wantsPlay", p.playWhenReady).put("positionMs", p.currentPosition).put("durationMs", p.duration)
                    .put("absoluteMs", p.currentPosition + (window?.positionInFirstPeriodMs ?: 0))
                    .put("defaultMs", window?.defaultPositionMs ?: -1).put("seekable", window?.isSeekable == true)
                    .put("dynamic", window?.isDynamic == true).put("liveOffsetMs", p.currentLiveOffset)
                    .put("playlistMs", (playlist?.durationUs ?: 0) / 1000).put("segments", playlist?.segments?.size ?: 0)
                    .put("rendered", counters?.renderedOutputBufferCount ?: 0).put("dropped", counters?.droppedBufferCount ?: 0))
            }
            val text = JSONObject().put("elapsedMs", android.os.SystemClock.elapsedRealtime()).put("layer", c.layer.name)
                .put("zoom", c.mvFullId ?: -1).put("mode", c.playbackMode.name).put("current", c.current ?: "")
                .put("lineup", JSONArray(c.channels.map { it.guide })).put("tiles", tiles)
            val p = c.player
            val window = if (p.currentTimeline.isEmpty) null else p.currentTimeline.getWindow(p.currentMediaItemIndex, Timeline.Window())
            val playlist = (p.currentManifest as? HlsManifest)?.mediaPlaylist
            text.put("main", JSONObject().put("label", c.timeText).put("positionMs", p.currentPosition)
                .put("durationMs", p.duration).put("defaultMs", window?.defaultPositionMs ?: -1)
                .put("windowOffsetMs", window?.positionInFirstPeriodMs ?: 0).put("windowStartMs", window?.windowStartTimeMs ?: -1)
                .put("liveOffsetMs", p.currentLiveOffset).put("targetOffsetMs", window?.liveConfiguration?.targetOffsetMs ?: -1)
                .put("playing", p.isPlaying).put("wantsPlay", p.playWhenReady).put("state", p.playbackState)
                .put("dynamic", p.isCurrentMediaItemDynamic).put("playlistMs", (playlist?.durationUs ?: 0) / 1000)
                .put("targetDurationMs", (playlist?.targetDurationUs ?: 0) / 1000)
                .put("programDateTime", playlist?.hasProgramDateTime == true).put("playlistStartMs", (playlist?.startTimeUs ?: 0) / 1000)
                .put("startOffsetMs", (playlist?.startOffsetUs ?: 0) / 1000))
            withContext(Dispatchers.IO) {
                val temp = File(directory, "ui-acceptance.json.tmp")
                runCatching { temp.writeText(text.toString()); temp.renameTo(File(directory, "ui-acceptance.json")) }
            }
            delay(500)
        }
    }
}
