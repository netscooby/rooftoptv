@file:Suppress("UNUSED_PARAMETER")
package com.netscooby.rooftoptv
import androidx.media3.exoplayer.ExoPlayer
/** Diagnostics are disabled in owner behavior tests; real adapter is exercised on emulator. */
class PlaybackDiagnostics {
    fun tick() {}
    fun trigger(reason: String) {}
    fun event(kind: String, detail: String, checkpoint: Boolean = false) {}
    fun transition(reason: String) {}
    fun bind(next: ExoPlayer) {}
    fun close() {}
}
