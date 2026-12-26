package com.netscooby.rooftoptv

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.media3.exoplayer.ExoPlayer
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import java.util.Locale

/** Telemetry lives only in UI memory; leaving playback cancels polling. */
@Composable
internal fun DiagnosticsOverlay(enabled: Boolean, player: ExoPlayer, api: Api?, guide: String?) {
    if (!enabled) return
    var text by remember(player, api, guide) { mutableStateOf("") }
    LaunchedEffect(player, api, guide) {
        while (true) {
            val sample = if (api != null && guide != null && !api.recordingBacked) {
                withContext(Dispatchers.IO) { runCatching { api.tunerDiagnostics(guide) }.getOrNull() }
            } else null
            fun metric(key: String, suffix: String = ""): String =
                sample?.takeUnless { it.isNull(key) }?.opt(key)?.let { it.toString() + suffix } ?: "Unavailable"
            val size = player.videoSize
            val rate = sample?.takeUnless { it.isNull("streaming_rate") }?.optLong("streaming_rate")
            val frequency = sample?.takeUnless { it.isNull("frequency") }?.optDouble("frequency")
            text = "Resolution: " + (if (size.width > 0 && size.height > 0) "${size.width} × ${size.height}" else "Unavailable") +
                "\nStreaming rate: ${if (rate == 0L) "0 bps" else playbackRate(rate)}" +
                "\nModulation: ${metric("modulation")}" +
                "\nSignal strength: ${metric("signal_strength", "%")}" +
                "\nSignal quality: ${metric("signal_quality", "%")}" +
                "\nSymbol quality: ${metric("symbol_quality", "%")}" +
                "\nFrequency: " + (frequency?.let { String.format(Locale.ROOT, "%.3f MHz", it / 1e6) } ?: "Unavailable")
            delay(3000)
        }
    }
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val top = if (maxHeight < 240.dp) 8.dp else 42.dp
        val font = minOf(12f, (maxHeight.value - top.value - 16f) / 9.8f,
            (maxWidth.value - 32f) / 20f).coerceAtLeast(5f)
        Text(text, color = Color.White, fontSize = font.sp, lineHeight = (font * 1.4f).sp,
            modifier = Modifier.align(Alignment.TopEnd).padding(top = top, end = 8.dp)
                .background(Color(0xCC000000)).padding(6.dp))
    }
}
