package com.netscooby.rooftoptv.guide

import androidx.compose.runtime.*
import com.netscooby.rooftoptv.MvWin
import com.netscooby.rooftoptv.PlaybackClock
import kotlinx.coroutines.delay

@Composable
internal fun rememberZoomClock(tile: MvWin?): ZoomClockState {
    val clock = remember(tile?.player) { PlaybackClock() }
    var state by remember(tile?.id) { mutableStateOf(ZoomClockState("", true)) }
    DisposableEffect(tile?.player) {
        tile?.player?.addListener(clock)
        onDispose { tile?.player?.removeListener(clock) }
    }
    LaunchedEffect(tile?.player) {
        while (tile != null) {
            state = ZoomClockState(clock.label(tile.player), tile.player.playWhenReady)
            delay(250)
        }
    }
    return state
}

internal data class ZoomClockState(val label: String, val playing: Boolean)
