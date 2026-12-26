package com.netscooby.rooftoptv.phone

import android.os.Build
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.media3.common.Player
import com.netscooby.rooftoptv.Controller
import com.netscooby.rooftoptv.RecoveryState

@OptIn(ExperimentalLayoutApi::class, ExperimentalMaterial3Api::class)
@Composable
internal fun PhonePlayer(c: Controller, menu: PhoneMenuActions, onGuide: () -> Unit) {
    val channel = c.current
    val recovery = c.liveRecovery
    val connecting = c.liveLoading || (!c.firstFrame && recovery == null)
    val controlsVisible = c.barVisible
    val recent = c.recentChannels
    val narrow = LocalConfiguration.current.screenWidthDp < 700
    var recentOpen by rememberSaveable { mutableStateOf(false) }
    fun tuneRecent(channel: com.netscooby.rooftoptv.Channel) { recentOpen = false; c.watchFromGuide(channel.guide) }
    val clock = c.timeText
    val navigationInsets = WindowInsets.navigationBarsIgnoringVisibility
    // Older Android versions can report zero stable insets after entering immersive mode.
    val transportInsets = if (Build.VERSION.SDK_INT < 30) navigationInsets.union(WindowInsets(bottom = 48.dp))
        else navigationInsets

    Box(Modifier.fillMaxSize()) {
        Box(Modifier.matchParentSize().clickable(
            onClickLabel = if (controlsVisible) "Hide playback controls" else "Show playback controls",
        ) {
            if (controlsVisible) c.hideUnifiedControls() else c.showPhoneControls()
        })
        if (controlsVisible || connecting || recovery != null || menu.expanded) {
            Surface(Modifier.align(Alignment.TopCenter).fillMaxWidth()
                .windowInsetsPadding(WindowInsets.systemBarsIgnoringVisibility.union(WindowInsets.displayCutout)
                    .only(WindowInsetsSides.Top + WindowInsetsSides.Horizontal)), color = Color(0xe6151f2e)) {
                Row(Modifier.padding(horizontal = 10.dp, vertical = 3.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    PhoneMenu(menu)
                    Column(Modifier.weight(1f).padding(horizontal = 8.dp)) {
                        Text(channel?.let { "$it  ${c.chName(it)}" }.orEmpty(),
                            style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        channel?.let { c.now(it)?.title }?.let {
                            Text(it, style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                    }
                    TextButton(onGuide) { Text("Guide") }
                }
            }
        }

        when {
            recovery != null -> Surface(
                Modifier.align(Alignment.Center).padding(horizontal = 20.dp).widthIn(max = 420.dp)
                    .semantics { liveRegion = LiveRegionMode.Polite },
                shape = MaterialTheme.shapes.medium, color = Color(0xf2151f2e),
            ) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(c.liveRecoveryTitle, style = MaterialTheme.typography.titleLarge)
                    Text(c.liveRecoveryError, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.Center) {
                        if (recovery == RecoveryState.FAILED) Button({ c.retryRecovery() }) { Text("Retry") }
                        else CircularProgressIndicator(Modifier.size(24.dp))
                        TextButton(c::stopFromGuide) { Text("Stop playback") }
                    }
                }
            }
            connecting || c.liveBuffering -> Surface(
                Modifier.align(Alignment.Center).padding(horizontal = 20.dp)
                    .semantics { liveRegion = LiveRegionMode.Polite },
                shape = MaterialTheme.shapes.medium, color = Color(0xea151f2e),
            ) {
                Row(Modifier.padding(12.dp), verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    CircularProgressIndicator(Modifier.size(20.dp))
                    Text(if (connecting) "Connecting to channel ${channel.orEmpty()}…" else "Buffering…")
                }
            }
        }
        if (controlsVisible && recovery == null) {
            val seekable = c.liveReady && c.player.isCommandAvailable(Player.COMMAND_SEEK_IN_CURRENT_MEDIA_ITEM)
            val atLive = c.liveReady && c.player.isCommandAvailable(Player.COMMAND_SEEK_TO_DEFAULT_POSITION)
            Surface(Modifier.align(Alignment.BottomCenter).fillMaxWidth()
                .windowInsetsPadding(transportInsets.union(WindowInsets.displayCutout)
                    .only(WindowInsetsSides.Bottom + WindowInsetsSides.Horizontal)), color = Color(0xeb151f2e)) {
                Column(Modifier.fillMaxWidth().padding(horizontal = 10.dp, vertical = 4.dp),
                    horizontalAlignment = Alignment.CenterHorizontally) {
                    if (clock.isNotBlank()) Text(clock, style = MaterialTheme.typography.labelLarge,
                        color = MaterialTheme.colorScheme.primary)
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp, Alignment.CenterHorizontally)) {
                        PlayerButton("−5m", seekable) { c.activatePhoneControl("-5m") }
                        PlayerButton("−15s", seekable) { c.activatePhoneControl("-15s") }
                        FilledTonalButton({ c.activatePhoneControl("Play/Pause") }, enabled = c.liveReady) {
                            Text(if (c.playing) "Pause" else "Play")
                        }
                        PlayerButton("+30s", seekable) { c.activatePhoneControl("+30s") }
                        PlayerButton("+5m", seekable) { c.activatePhoneControl("+5m") }
                    }
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally)) {
                        val recording = c.recordingCurrent != null
                        PlayerButton(if (recording) "● REC" else "● Rec", recording = recording) { c.activatePhoneControl("Record") }
                        PlayerButton("Go Live", atLive) { c.activatePhoneControl("Live") }
                        PlayerButton("Quality") { c.openPlaybackQuality() }
                        FilterChip(selected = c.ccOn, onClick = { c.activatePhoneControl("CC") }, label = { Text("CC") })
                        PlayerButton("Stop") { c.activatePhoneControl("Stop") }
                    }
                    if (recent.isNotEmpty()) {
                        if (narrow) TextButton({ recentOpen = true }) { Text("Recent") }
                        else FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            recent.forEach { channel ->
                                TextButton({ tuneRecent(channel) }) {
                                    com.netscooby.rooftoptv.ChannelLogo(channel.icon, Modifier.size(24.dp))
                                    Text("${channel.guide} ${channel.name}", maxLines = 1)
                                }
                            }
                        }
                    }
                }
            }
        }
        if (recentOpen) ModalBottomSheet(onDismissRequest = { recentOpen = false }) {
            Text("Recent Channels", Modifier.padding(horizontal = 20.dp), style = MaterialTheme.typography.titleMedium)
            recent.forEach { channel ->
                ListItem(headlineContent = { Text("${channel.guide} ${channel.name}") },
                    leadingContent = { com.netscooby.rooftoptv.ChannelLogo(channel.icon, Modifier.size(32.dp)) },
                    modifier = Modifier.clickable { tuneRecent(channel) })
            }
            Spacer(Modifier.height(16.dp))
        }
    }
}

@Composable
private fun PlayerButton(label: String, enabled: Boolean = true, recording: Boolean = false, onClick: () -> Unit) {
    TextButton(onClick, enabled = enabled, contentPadding = PaddingValues(horizontal = 10.dp, vertical = 8.dp)) {
        Text(label, color = if (recording) Color(0xffff8997) else LocalContentColor.current,
            fontWeight = if (recording) FontWeight.Bold else null)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun PhoneRecordingPlayer(c: Controller, onBack: () -> Unit) {
    val item = c.recItem ?: return
    val error = c.message
    val controlsVisible = c.barVisible
    val navigationInsets = WindowInsets.navigationBarsIgnoringVisibility
    val transportInsets = if (Build.VERSION.SDK_INT < 30) navigationInsets.union(WindowInsets(bottom = 48.dp))
        else navigationInsets

    Box(Modifier.fillMaxSize()) {
        Box(Modifier.matchParentSize().clickable(
            onClickLabel = if (controlsVisible) "Hide playback controls" else "Show playback controls",
        ) {
            if (controlsVisible) c.hideUnifiedControls() else c.showPhoneControls()
        })
        if (controlsVisible) {
            Surface(Modifier.align(Alignment.TopCenter).fillMaxWidth()
                .windowInsetsPadding(WindowInsets.systemBarsIgnoringVisibility.union(WindowInsets.displayCutout)
                    .only(WindowInsetsSides.Top + WindowInsetsSides.Horizontal)), color = Color(0xe6151f2e)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    TextButton(onBack) { Text("Back") }
                    Text(item.title, maxLines = 1, overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.padding(end = 12.dp))
                }
            }
            Surface(Modifier.align(Alignment.BottomCenter).fillMaxWidth()
                .windowInsetsPadding(transportInsets.union(WindowInsets.displayCutout)
                    .only(WindowInsetsSides.Bottom + WindowInsetsSides.Horizontal)), color = Color(0xeb151f2e)) {
                Column(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 4.dp),
                    horizontalAlignment = Alignment.CenterHorizontally) {
                    if (c.timeText.isNotBlank()) Text(c.timeText, style = MaterialTheme.typography.labelLarge)
                    val seek = c.recordingSeekable && error.isBlank()
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(2.dp, Alignment.CenterHorizontally)) {
                        PlayerButton("−30m", seek) { c.activatePhoneControl("−30m") }
                        PlayerButton("−5m", seek) { c.activatePhoneControl("-5m") }
                        PlayerButton("−15s", seek) { c.activatePhoneControl("-15s") }
                        PlayerButton(if (c.playing || c.player.playWhenReady) "Pause" else "Play", error.isBlank()) {
                            c.activatePhoneControl("Play/Pause")
                        }
                    }
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(2.dp, Alignment.CenterHorizontally)) {
                        PlayerButton("+30s", seek) { c.activatePhoneControl("+30s") }
                        PlayerButton("+5m", seek) { c.activatePhoneControl("+5m") }
                        PlayerButton("+30m", seek) { c.activatePhoneControl("+30m") }
                        PlayerButton("Stop Playback") { c.activatePhoneControl("Stop") }
                        FilterChip(selected = c.ccOn, onClick = { c.activatePhoneControl("CC") }, label = { Text("CC") })
                    }
                }
            }
        }
        if (!controlsVisible && error.isBlank() && c.dlg == null && c.currentCommercial != null) {
            Surface(Modifier.align(Alignment.BottomCenter).padding(24.dp), shape = MaterialTheme.shapes.medium) {
                Column(Modifier.padding(12.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                    Text("Commercial break")
                    Row {
                        TextButton({ c.commercialAction(false) }) { Text("← Dismiss") }
                        TextButton({ c.commercialAction(true) }) { Text("Skip →") }
                    }
                }
            }
        }
        if (error.isNotBlank()) {
            Surface(Modifier.align(Alignment.Center).padding(horizontal = 18.dp).widthIn(max = 420.dp)
                .semantics { liveRegion = LiveRegionMode.Polite }, shape = MaterialTheme.shapes.medium) {
                Column(Modifier.padding(16.dp)) {
                    Text("Recording playback failed", style = MaterialTheme.typography.titleMedium)
                    Text(error)
                    Row {
                        TextButton(c::retryUnifiedRecording) { Text("Retry") }
                        TextButton(onBack) { Text("Recording details") }
                    }
                }
            }
        } else if (!c.firstFrame) {
            Surface(Modifier.align(Alignment.Center), shape = MaterialTheme.shapes.medium) {
                Text("Loading recording…", Modifier.padding(12.dp))
            }
        }
    }
}
