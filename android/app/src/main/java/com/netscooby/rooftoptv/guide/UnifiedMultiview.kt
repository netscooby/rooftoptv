package com.netscooby.rooftoptv.guide

import android.view.KeyEvent
import android.view.LayoutInflater
import android.view.View
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.focusable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusProperties
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.zIndex
import androidx.media3.ui.PlayerView
import com.netscooby.rooftoptv.Controller
import com.netscooby.rooftoptv.MultiviewLayout
import com.netscooby.rooftoptv.MvWin
import com.netscooby.rooftoptv.R
import com.netscooby.rooftoptv.RecoveryState
import kotlinx.coroutines.delay

private val slate = Color(0xff151f2e)
private val accent = Color(0xff81c1ff)

@Composable
internal fun UnifiedMultiview(
    c: Controller, showingGuide: Boolean, previewBounds: Rect?, onGuide: () -> Unit, onAdd: () -> Unit,
    onChange: (MvWin) -> Unit, onExitMultiview: () -> Unit,
) {
    var infoInteraction by remember { mutableIntStateOf(0) }
    var recoveries by remember { mutableIntStateOf(0) }
    var showInfo by remember { mutableStateOf(false) }
    fun revealInfo() { infoInteraction++ }
    var actionTile by remember { mutableStateOf<Int?>(null) }
    var showLayout by remember { mutableStateOf(false) }
    var showControls by remember { mutableStateOf(false) }
    var controlIndex by remember { mutableIntStateOf(0) }
    var controlInteraction by remember { mutableIntStateOf(0) }
    val zoom = c.mvWins.firstOrNull { it.id == c.mvFullId }
    val zoomClock = rememberZoomClock(zoom)
    val menuTile = c.mvWins.firstOrNull { it.id == actionTile }
    val focus = remember { FocusRequester() }
    val windowFocused = LocalWindowInfo.current.isWindowFocused
    val active = !showingGuide && c.foreground
    LaunchedEffect(active, zoom?.id) { showControls = active && zoom != null; controlIndex = 0 }
    LaunchedEffect(showControls, controlInteraction, zoomClock.playing) {
        if (showControls && zoomClock.playing) { delay(5_000); showControls = false }
    }
    LaunchedEffect(active, infoInteraction, recoveries) {
        showInfo = active
        if (active) { delay(5_000); showInfo = false }
    }
    LaunchedEffect(c) {
        var interrupted = emptySet<Int>()
        snapshotFlow { c.mvWins.mapNotNull { tile -> tile.owner?.let { tile.id to (it.notice != null) } } }
            .collect { states ->
                if (states.any { (id, pending) -> id in interrupted && !pending }) recoveries++
                interrupted = states.filter { it.second }.map { it.first }.toSet()
            }
    }
    val density = LocalDensity.current
    LaunchedEffect(active) { if (!active) { actionTile = null; showLayout = false } }
    LaunchedEffect(active, menuTile, showLayout, windowFocused, c.dlg) {
        if (active && menuTile == null && !showLayout && windowFocused && c.dlg == null) focus.requestFocus()
    }
    fun closeZoom() {
        showControls = false
        c.closeUnifiedZoom()
        revealInfo()
    }
    BackHandler(enabled = active && menuTile == null && !showLayout && c.dlg == null) {
        when {
            zoom != null -> closeZoom()
            else -> onGuide()
        }
    }

    val zoomButtons = if (showControls && zoom != null) zoomChoices(c, zoom, zoomClock.playing,
        onActions = { actionTile = zoom.id }, onClose = ::closeZoom) else emptyList()
    val chosen = controlIndex.coerceIn(0, zoomButtons.lastIndex.coerceAtLeast(0))
    val input = if (active && c.dlg == null && !showLayout) Modifier.focusRequester(focus).onPreviewKeyEvent { event ->
        val key = event.nativeKeyEvent
        val select = key.keyCode == KeyEvent.KEYCODE_DPAD_CENTER || key.keyCode == KeyEvent.KEYCODE_ENTER ||
            key.keyCode == KeyEvent.KEYCODE_NUMPAD_ENTER
        val direction = key.keyCode in KeyEvent.KEYCODE_DPAD_UP..KeyEvent.KEYCODE_DPAD_RIGHT
        if (!select && !direction) return@onPreviewKeyEvent false
        if (key.action != KeyEvent.ACTION_DOWN) return@onPreviewKeyEvent true
        revealInfo()
        if (zoom == null) {
            if (direction) c.moveUnifiedTile(key.keyCode)
            if (select && key.repeatCount == 0) {
                val tile = c.mvWins.getOrNull(c.mvSel)
                if (tile != null) actionTile = tile.id else onAdd()
            }
        } else if (showControls) {
            controlInteraction++
            // Read the latest index for each event, including rapid D-pad/OK bursts
            // arriving before Compose has drawn the preceding focus change.
            val currentIndex = controlIndex.coerceIn(0, zoomButtons.lastIndex)
            when (key.keyCode) {
                KeyEvent.KEYCODE_DPAD_LEFT -> controlIndex = (currentIndex - 1).coerceAtLeast(0)
                KeyEvent.KEYCODE_DPAD_RIGHT -> controlIndex = (currentIndex + 1).coerceAtMost(zoomButtons.lastIndex)
                KeyEvent.KEYCODE_DPAD_DOWN -> showControls = false
                else -> if (select && key.repeatCount == 0) zoomButtons.getOrNull(currentIndex)?.select?.invoke()
            }
        } else { showControls = true; controlInteraction++; controlIndex = 0
        }
        true
    }.focusable() else Modifier

    Box(Modifier.fillMaxSize().clipToBounds().then(input)
        .background(if (showingGuide) Color.Transparent else Color(0xff0e1521))) {
        BoxWithConstraints(Modifier.fillMaxSize().padding(if (zoom == null && !showingGuide) 8.dp else 0.dp)) {
            val count = c.mvWins.size
            val columns = if (count >= 2) 2 else 1
            val gap = 8.dp
            val width = (maxWidth - gap * (columns - 1)) / columns
            val height = if (count >= 3) (maxHeight - gap) / 2 else maxHeight
            val focusedRects = if (c.mvLayout != MultiviewLayout.BALANCED) c.focusedTileRects() else null
            c.mvWins.forEachIndexed { index, tile ->
                key(tile.id) {
                    val spans = count == 3 && index == 2
                    val preview = showingGuide && index == c.mvSel && tile.owner != null && previewBounds != null
                    val layout = if (preview && previewBounds != null) {
                        Modifier.offset { IntOffset(previewBounds.left.toInt(), previewBounds.top.toInt()) }
                            .size(with(density) { previewBounds.width.toDp() }, with(density) { previewBounds.height.toDp() })
                            .zIndex(1f)
                    } else if (showingGuide) Modifier.offset(x = -maxWidth).size(if (spans) maxWidth else width, height)
                    else if (zoom == tile) Modifier.fillMaxSize().zIndex(1f)
                    else if (focusedRects != null) {
                        val r = focusedRects[index]
                        Modifier.offset(x = maxWidth * r.x + gap / 2, y = maxHeight * r.y + gap / 2)
                            .size((maxWidth * r.width - gap).coerceAtLeast(0.dp),
                                (maxHeight * r.height - gap).coerceAtLeast(0.dp))
                    }
                    else Modifier.offset(x = if (spans) 0.dp else (width + gap) * (index % columns),
                        y = (height + gap) * (index / columns)).size(if (spans) maxWidth else width, height)
                    val shown = !showingGuide || preview
                    Tile(c, tile, c.chName(tile.guide), layout.alpha(if (shown) 1f else 0f),
                        index == c.mvSel && zoom == null, index == c.mvSel && tile.owner != null,
                        active, shown, preview, showInfo) {
                        revealInfo()
                        if (index == c.mvSel) actionTile = tile.id else c.selectUnifiedTile(index)
                    }
                }
            }
            if (count == 0 && active) {
                GuideButton("Add Screen", Modifier.align(Alignment.Center).focusProperties { canFocus = false },
                    isSelected = true, onClick = onAdd)
            }
            if (zoom != null && zoomButtons.isNotEmpty() && active) {
                Row(Modifier.align(Alignment.BottomCenter).zIndex(2f).padding(16.dp)
                    .background(slate, RoundedCornerShape(10.dp)).padding(12.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(zoomClock.label, color = Color.White, fontSize = 15.sp)
                    zoomButtons.forEachIndexed { index, choice ->
                        GuideButton(choice.label, Modifier.focusProperties { canFocus = false },
                            isSelected = chosen == index, onClick = { controlInteraction++; choice.select() })
                    }
                }
            }
        }
    }
    if (menuTile != null && active) {
        val tile = menuTile
        val owner = tile.owner
        fun dismiss() { actionTile = null; revealInfo() }
        val choices = buildList {
            if (c.mvWins.size < c.maxTiles) add(Choice("Add Screen") { closeZoom(); onAdd() })
            add(Choice("Remove Screen") { closeZoom(); c.removeUnifiedTile(tile) })
            add(Choice("Change Channel") { closeZoom(); onChange(tile) })
            add(Choice("Layout") { showLayout = true })
            if (c.mvLayout != MultiviewLayout.BALANCED && tile.id != c.mvPrimaryId)
                add(Choice("Make Primary") { closeZoom(); c.makePrimary(tile) })
            add(Choice(if (zoom == null) "Zoom" else "Back to Multiview") {
                if (zoom == null) c.mvFullId = tile.id else c.closeUnifiedZoom()
            })
            add(Choice("Captions…") { c.toggleTileCaptions(tile) })
            add(Choice("Quality (all screens)") { c.openPlaybackQuality() })
            add(Choice(if (owner == null) "Start Playback" else "Stop Playback") { c.toggleTilePlayback(tile) })
            add(Choice("Exit Multiview", onExitMultiview))
            add(Choice("Close") {})
        }
        Dialog(onDismissRequest = ::dismiss) {
            Column(Modifier.width(360.dp).heightIn(max = 460.dp).background(slate, RoundedCornerShape(12.dp)).padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Tile Actions · ${tile.guide}", color = Color.White, fontSize = 20.sp)
                owner?.error?.takeIf { owner.notice != null && it.isNotBlank() }?.let {
                    Text(it, color = Color.White, fontSize = 15.sp)
                }
                DialogChoices(choices.map { choice -> Choice(choice.label) { dismiss(); choice.select() } }, 0) {}
            }
        }
    }
    if (showLayout && active) MultiviewLayoutDialog(c.mvLayout,
        onSelect = { c.chooseMultiviewLayout(it); showLayout = false; revealInfo() },
        onClose = { showLayout = false; revealInfo() })
}

private fun zoomChoices(c: Controller, tile: MvWin, playing: Boolean, onActions: () -> Unit, onClose: () -> Unit): List<Choice> = buildList {
    val owner = tile.owner
    when {
        owner == null -> add(Choice("Start Playback") { c.toggleTilePlayback(tile) })
        owner.notice == RecoveryState.FAILED -> add(Choice("Retry") { c.retryRecovery(tile) })
    }
    if (owner != null && owner.notice == null) {
        add(Choice(if (playing) "Pause" else "Play") { c.toggleZoomPlayback(tile) })
        if (c.zoomSeekable(tile)) {
            add(Choice("−15s") { c.seekZoom(tile, -15) })
            add(Choice("−5m") { c.seekZoom(tile, -300) })
            add(Choice("+30s") { c.seekZoom(tile, 30) })
            add(Choice("Go Live") { c.zoomGoLive(tile) })
        }
    }
    add(Choice("Tile Actions", onActions))
    add(Choice("Multiview", onClose))
}

@Composable
private fun Tile(c: Controller, tile: MvWin, name: String, layout: Modifier, focused: Boolean, audio: Boolean,
                 clickable: Boolean, shown: Boolean, preview: Boolean, showInfo: Boolean, onClick: () -> Unit) {
    val semantics = if (shown) Modifier.semantics {
        contentDescription = if (preview) "Live preview ${tile.guide}" else "Tile ${tile.guide}"
        selected = focused
    } else Modifier
    Box(layout.clipToBounds().background(Color.Black).then(semantics)) {
        MultiviewVideo(c, tile)
        if (!shown) return@Box
        if (clickable) Box(Modifier.matchParentSize().focusProperties { canFocus = false }.clickable(onClick = onClick))
        val owner = tile.owner
        val status = when {
            owner == null -> "Stopped"
            owner.notice != null -> owner.recoveryTitle
            owner.loading -> "Connecting to channel ${owner.guide}..."
            else -> null
        }
        if (status != null) Row(Modifier.align(Alignment.Center).padding(8.dp)
            .background(slate, RoundedCornerShape(8.dp)).padding(horizontal = 12.dp, vertical = 8.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            if (owner != null && owner.notice != RecoveryState.FAILED) {
                CircularProgressIndicator(Modifier.size(16.dp), color = accent, strokeWidth = 2.dp)
            }
            Text(status, color = Color.White, fontSize = 17.sp)
        }
        if (!preview && showInfo) Row(Modifier.align(Alignment.TopStart).padding(8.dp)
            .background(slate, RoundedCornerShape(6.dp)).padding(horizontal = 10.dp, vertical = 5.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("${tile.guide} $name", color = Color.White, fontSize = 15.sp, maxLines = 1)
            if (audio && owner?.notice != RecoveryState.FAILED) Text("Audio", color = accent, fontSize = 15.sp)
            if (tile.cc) Text("CC", color = accent, fontSize = 15.sp)
        }
        if (!preview) Box(Modifier.matchParentSize().border(if (focused) 3.dp else 1.dp, if (focused) Color.White else slate))
    }
}

@Composable
internal fun MultiviewVideo(c: Controller, tile: MvWin) {
    androidx.compose.foundation.layout.Box(Modifier.fillMaxSize()) {
        AndroidView(
            modifier = Modifier.fillMaxSize(),
            factory = { context ->
                // Compose owns the parent and tile size; inflate without attaching an XML parent.
                (LayoutInflater.from(context).inflate(R.layout.player_view, null, false) as PlayerView).apply {
                    player = tile.player
                    importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
                }
            },
            onRelease = { it.player = null },
            update = { if (it.player !== tile.player) it.player = tile.player },
        )
        com.netscooby.rooftoptv.DiagnosticsOverlay(c.diagnosticsOverlay && c.foreground && tile.owner != null, tile.player, tile.owner?.api, tile.owner?.guide)
    }
}
