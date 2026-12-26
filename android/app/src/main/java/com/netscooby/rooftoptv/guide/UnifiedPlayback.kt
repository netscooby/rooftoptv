package com.netscooby.rooftoptv.guide

import android.view.KeyEvent
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.focusable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.netscooby.rooftoptv.Channel
import com.netscooby.rooftoptv.Program
import com.netscooby.rooftoptv.Controller
import com.netscooby.rooftoptv.DialogView
import com.netscooby.rooftoptv.Layer
import com.netscooby.rooftoptv.PersistentVideo
import com.netscooby.rooftoptv.PlayMode
import com.netscooby.rooftoptv.RecoveryState
import kotlinx.coroutines.delay

internal data class GuidePlaybackActions(
    val previewStatus: String,
    val menuActions: List<Pair<String, () -> Unit>>,
    val autoplay: Boolean,
    val watch: (String) -> Unit,
    val setAutoplay: (Boolean) -> Unit,
    val changeServer: () -> Unit,
    val exit: () -> Unit,
    val openRecordings: () -> Unit,
    val openStatus: () -> Unit,
    val recordProgram: (Channel, Program) -> Unit,
)

private sealed interface MultiviewGuide {
    data object Browse : MultiviewGuide
    data object Add : MultiviewGuide
    data class Change(val tileId: Int) : MultiviewGuide
}

@Composable
internal fun UnifiedPlayback(controller: Controller, openLegacy: () -> Unit, onExit: () -> Unit) {
    val c = controller
    var statusOpen by rememberSaveable { mutableStateOf(false) }
    var recordingProgram by remember { mutableStateOf<Pair<Channel, Program>?>(null) }
    var libraryOpen by rememberSaveable { mutableStateOf(false) }
    val multiview = c.layer == Layer.MULTI
    var multiviewGuide by remember { mutableStateOf<MultiviewGuide?>(null) }
    LaunchedEffect(multiview) { if (!multiview) multiviewGuide = null }
    val destination = multiviewGuide.takeIf { multiview }
    val tile = c.mvWins.getOrNull(c.mvSel)
    val tileChannel = tile?.guide
    var multiviewPreview by remember { mutableStateOf<Rect?>(null) }
    val assignment = destination != null && destination != MultiviewGuide.Browse
    val returnToGrid = { multiviewGuide = null }
    val exitMultiview = {
        c.exitUnifiedMultiview()
        multiviewGuide = null
    }
    val baseSchedule = rememberLiveGuide(c)
    val playingChannel = if (multiview) tileChannel else c.current.takeIf { c.liveReady }
    val schedule = remember(baseSchedule, playingChannel) {
        baseSchedule.withPlayback(playingChannel, baseSchedule.recordings)
    }
    val menu = buildList<Pair<String, () -> Unit>> {
        add((if (multiview) "Resume Multiview" else "Start Multiview") to
            if (multiview) returnToGrid else c::enterUnifiedMultiview)
        if (c.current != null || c.mvWins.any { it.owner != null } || c.playMode == PlayMode.REC)
            add("Resume Playback" to {
                libraryOpen = false; statusOpen = false
                if (multiview) returnToGrid() else c.showPhoneLive()
            })
        add("Stop Playback" to { if (multiview) tile?.takeIf { it.owner != null }?.let(c::toggleTilePlayback) else c.stopFromGuide() })
    }
    val status = when {
        c.liveRecovery != null -> "${c.liveRecoveryTitle}\n${c.liveRecoveryError}"
        c.liveLoading -> "Starting ${c.current.orEmpty()}…"
        c.current != null && !c.firstFrame -> "Waiting for video…"
        else -> ""
    }
    val dialog = c.dlg
    val full = c.fullscreen
    BackHandler(enabled = full || dialog != null) {
        when {
            dialog != null -> c.dismissDlg()
            c.playMode == PlayMode.REC && c.message.isNotBlank() -> c.stopFromGuide()
            full && c.barVisible && c.liveRecovery == null -> c.hideUnifiedControls()
            c.playMode == PlayMode.REC -> c.stopFromGuide()
            else -> c.showUnifiedGuide()
        }
    }
    Box(Modifier.fillMaxSize().background(Color.Black)) {
        UnifiedGuide(onOpenLegacy = {
            if (multiview) c.stopUnifiedMultiview()
            c.showUnifiedGuide()
            openLegacy()
        }, data = schedule, status = c.guideStatus, lastChannel = c.rememberedChannel,
            initialFilter = GuideFilter.entries[c.filter], onFilterChanged = c::setGuideChannelFilter,
            onPreviewBounds = { if (multiview) multiviewPreview = it else if (!full) c.videoRect = it },
            visible = !libraryOpen && !statusOpen && !full && c.foreground && (!multiview || destination != null),
            viewingChannel = if (multiview) tileChannel else c.current.takeIf { c.canResumeViewing },
            onResumeViewing = if (multiview) returnToGrid else if (c.canResumeViewing) c::resumeFromGuide else null,
            playbackDialogOpen = dialog != null,
            viewing = when {
                assignment -> GuideViewing.ASSIGN_TILE
                multiview -> GuideViewing.MULTIVIEW
                else -> GuideViewing.SINGLE
            },
            heading = when (destination) {
                MultiviewGuide.Add -> "Add Screen"
                is MultiviewGuide.Change -> "Change Channel"
                else -> "TV Guide"
            },
            live = GuidePlaybackActions(if (multiview) "" else status, menu + listOf("Settings" to { c.openAppSettings() }), c.startupAutoplay,
                { channel ->
                    when (destination) {
                        MultiviewGuide.Add, is MultiviewGuide.Change -> {
                            c.assignMultiviewChannel((destination as? MultiviewGuide.Change)?.tileId, channel)
                                .also { if (it) returnToGrid() }
                        }
                        MultiviewGuide.Browse -> Unit
                        null -> c.watchFromGuide(channel)
                    }
                }, c::saveStartupAutoplay, {
                    if (multiview) c.stopUnifiedMultiview()
                    c.changeUnifiedServer()
                }, onExit, { libraryOpen = true }, { statusOpen = true }, { channel, program ->
                    c.clearDvrActionError(); recordingProgram = channel to program
                }))
        if (multiview) UnifiedMultiview(c, showingGuide = destination != null || libraryOpen || statusOpen,
            previewBounds = multiviewPreview.takeUnless { libraryOpen },
            onGuide = { multiviewGuide = MultiviewGuide.Browse },
            onAdd = { multiviewGuide = MultiviewGuide.Add },
            onChange = { multiviewGuide = MultiviewGuide.Change(it.id) },
            onExitMultiview = exitMultiview)
        else PersistentVideo(c, unified = true)
        if (full) PlaybackControls(c)
        if (libraryOpen) UnifiedRecordings(c, visible = !full && c.foreground, onClose = { libraryOpen = false })
        if (statusOpen) {
            BackHandler { statusOpen = false }
            com.netscooby.rooftoptv.phone.PhoneStatus(c, onBack = { statusOpen = false })
        }
        recordingProgram?.let { (channel, program) ->
            com.netscooby.rooftoptv.phone.PhoneSchedule(c, channel, program, onClose = { recordingProgram = null })
        }
        if (dialog != null) DialogView(c, dialog)
        if (c.toast.isNotBlank()) Text(c.toast, Modifier.align(Alignment.TopCenter).padding(top = 20.dp)
            .background(Color(0xff151f2e)).padding(10.dp), color = Color.White, fontSize = 16.sp)
    }
}

@Composable
private fun PlaybackControls(c: Controller) {
    val controls = remember { FocusRequester() }
    val recovery = c.liveRecovery
    val recording = c.recItem
    val recordingError = recording != null && c.message.isNotBlank()
    val hasErrorOrRecovery = recovery != null || recordingError
    val visible = c.barVisible
    val dialog = c.dlg
    val windowFocused = LocalWindowInfo.current.isWindowFocused
    val connectingChannel = c.connectingChannelNumber
    val recent = c.recentChannels
    var recentIndex by remember { mutableIntStateOf(0) }
    var inRecent by remember { mutableStateOf(false) }
    LaunchedEffect(visible, recent) {
        if (!visible || recent.isEmpty()) inRecent = false
        recentIndex = recentIndex.coerceIn(0, (recent.size - 1).coerceAtLeast(0))
    }
    var showBuffering by remember { mutableStateOf(false) }
    LaunchedEffect(c.liveBuffering) {
        if (c.liveBuffering) delay(900)
        showBuffering = c.liveBuffering
    }
    LaunchedEffect(windowFocused, dialog, visible, hasErrorOrRecovery) { if (windowFocused) controls.requestFocus() }
    Box(Modifier.fillMaxSize().focusRequester(controls)
        .onPreviewKeyEvent { event ->
            val key = event.nativeKeyEvent
            val select = key.keyCode == KeyEvent.KEYCODE_DPAD_CENTER || key.keyCode == KeyEvent.KEYCODE_ENTER ||
                key.keyCode == KeyEvent.KEYCODE_NUMPAD_ENTER
            if (dialog != null) return@onPreviewKeyEvent c.unifiedDialogKey(key)
            if (key.keyCode !in setOf(KeyEvent.KEYCODE_DPAD_UP, KeyEvent.KEYCODE_DPAD_DOWN,
                    KeyEvent.KEYCODE_DPAD_LEFT, KeyEvent.KEYCODE_DPAD_RIGHT, KeyEvent.KEYCODE_DPAD_CENTER,
                    KeyEvent.KEYCODE_ENTER, KeyEvent.KEYCODE_NUMPAD_ENTER)) return@onPreviewKeyEvent false
            if (key.action != KeyEvent.ACTION_DOWN) return@onPreviewKeyEvent true
            if (select && key.repeatCount > 0) return@onPreviewKeyEvent true
            if (visible && !hasErrorOrRecovery) c.moveUnifiedBar(0) // Renew the controls deadline during Recent navigation too.
            if (hasErrorOrRecovery) {
                if (key.keyCode == KeyEvent.KEYCODE_DPAD_LEFT || key.keyCode == KeyEvent.KEYCODE_DPAD_RIGHT)
                    c.moveUnifiedRecovery(key.keyCode == KeyEvent.KEYCODE_DPAD_RIGHT)
                if (select && key.repeatCount == 0) c.activateUnifiedRecovery()
            } else if (!visible) {
                if (key.repeatCount == 0) when (key.keyCode) {
                    KeyEvent.KEYCODE_DPAD_RIGHT -> c.commercialAction(true)
                    KeyEvent.KEYCODE_DPAD_LEFT -> c.commercialAction(false)
                    KeyEvent.KEYCODE_DPAD_DOWN -> Unit
                    else -> c.showUnifiedControls()
                }
            } else if (inRecent && recent.isNotEmpty()) when (key.keyCode) {
                KeyEvent.KEYCODE_DPAD_LEFT -> recentIndex = (recentIndex - 1).coerceAtLeast(0)
                KeyEvent.KEYCODE_DPAD_RIGHT -> recentIndex = (recentIndex + 1).coerceAtMost(recent.lastIndex)
                KeyEvent.KEYCODE_DPAD_UP -> inRecent = false
                KeyEvent.KEYCODE_DPAD_DOWN -> c.hideUnifiedControls()
                else -> if (select) { inRecent = false; c.watchFromGuide(recent[recentIndex].guide) }
            } else when (key.keyCode) {
                KeyEvent.KEYCODE_DPAD_LEFT -> c.moveUnifiedBar(-1)
                KeyEvent.KEYCODE_DPAD_RIGHT -> c.moveUnifiedBar(1)
                KeyEvent.KEYCODE_DPAD_UP -> if (recording == null) c.showUnifiedGuide()
                KeyEvent.KEYCODE_DPAD_DOWN -> if (recording == null && recent.isNotEmpty()) { inRecent = true; recentIndex = 0 } else c.hideUnifiedControls()
                else -> if (select && key.repeatCount == 0) c.activateUnifiedBar()
            }
            true
        }.focusable()) {
        if (hasErrorOrRecovery) {
            Column(Modifier.align(Alignment.BottomCenter).padding(24.dp).widthIn(max = 560.dp)
                .background(Color(0xff151f2e), RoundedCornerShape(12.dp)).padding(18.dp)
                .semantics { liveRegion = LiveRegionMode.Polite },
                verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    if (!recordingError && recovery != RecoveryState.FAILED) CircularProgressIndicator(Modifier.size(20.dp),
                        color = Color(0xff81c1ff), strokeWidth = 2.dp)
                    Text(if (recordingError) "Recording playback failed" else c.liveRecoveryTitle,
                        color = Color.White, fontSize = 20.sp)
                }
                Text(if (recordingError) c.message else c.liveRecoveryError, color = Color.LightGray, fontSize = 15.sp)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    c.unifiedRecoveryButtons.forEachIndexed { i, label ->
                        GuideButton(label, isSelected = c.recoverySel == i) { c.activateUnifiedRecovery(i) }
                    }
                }
            }
        } else if (visible) {
            Column(Modifier.align(Alignment.BottomCenter).fillMaxWidth().background(Color(0xdd101826)).padding(18.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp)) {
                val title = recording?.title ?: "${c.current.orEmpty()}  ${c.current?.let(c::chName).orEmpty()}"
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Text(listOf(title, c.timeText).filter { it.isNotBlank() }.joinToString("  ·  "),
                        modifier = Modifier.weight(1f), color = Color.White, fontSize = 17.sp)
                    if (recording != null) {
                        val cc = c.unifiedBarButtons.lastIndex
                        GuideButton("CC", isSelected = c.barSel == cc || c.ccOn) { c.activateUnifiedBar(cc) }
                    }
                }
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    val buttons = c.unifiedBarButtons
                    (if (recording == null) buttons else buttons.dropLast(1)).forEachIndexed { i, label ->
                        val isRecord = label == "Record"
                        val isRecording = isRecord && c.recordingCurrent != null
                        GuideButton(if (isRecord) { if (isRecording) "● REC" else "● Rec" } else label,
                            isSelected = !inRecent && c.barSel.coerceAtMost(c.unifiedBarButtons.lastIndex) == i ||
                                label == "CC" && c.ccOn,
                            recorded = isRecording, fontWeight = if (isRecording) FontWeight.Bold else null) { c.activateUnifiedBar(i) }
                    }
                }
                if (recording == null && recent.isNotEmpty()) {
                    Text("Recent", color = Color.LightGray, fontSize = 14.sp)
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        recent.forEachIndexed { index, channel ->
                            GuideButton("${channel.guide} ${channel.name}", Modifier.weight(1f), channelIcon = channel.icon,
                                isSelected = inRecent && index == recentIndex) { inRecent = false; c.watchFromGuide(channel.guide) }
                        }
                    }
                }
            }
        }
        if (!visible && !hasErrorOrRecovery && dialog == null && c.currentCommercial != null) {
            Row(Modifier.align(Alignment.BottomCenter).padding(24.dp)
                .background(Color(0xee101826), RoundedCornerShape(12.dp)).padding(12.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Commercial break", color = Color.White, fontSize = 17.sp)
                GuideButton("← Dismiss") { c.commercialAction(false) }
                GuideButton("Skip →") { c.commercialAction(true) }
            }
        }
        if (!hasErrorOrRecovery && (connectingChannel != null || showBuffering && c.liveBuffering ||
                recording != null && !c.firstFrame)) {
            Row(Modifier.align(Alignment.TopCenter).padding(24.dp)
                .background(Color(0xff151f2e), RoundedCornerShape(12.dp)).padding(horizontal = 18.dp, vertical = 12.dp)
                .semantics { liveRegion = LiveRegionMode.Polite },
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                CircularProgressIndicator(Modifier.size(20.dp), color = Color(0xff81c1ff), strokeWidth = 2.dp)
                Text(if (connectingChannel != null) "Connecting to channel $connectingChannel..." else "Buffering...",
                    color = Color.White, fontSize = 19.sp)
            }
        }
    }
}
