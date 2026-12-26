package com.netscooby.rooftoptv.phone

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.zIndex
import com.netscooby.rooftoptv.Controller
import com.netscooby.rooftoptv.MultiviewLayout
import com.netscooby.rooftoptv.guide.MultiviewLayoutDialog
import com.netscooby.rooftoptv.MvWin
import com.netscooby.rooftoptv.RecoveryState
import com.netscooby.rooftoptv.guide.MultiviewVideo
import com.netscooby.rooftoptv.guide.rememberZoomClock
import kotlinx.coroutines.delay

private const val CHANNEL_INFO_MS = 5_000L
private const val CONTROLS_MS = 5_000L
private const val VIDEO_ASPECT = 16f / 9f

private data class TileSpace(val column: Int, val row: Int, val span: Int = 1)

private fun tileSpaces(count: Int, portrait: Boolean): List<TileSpace> = when (count) {
    1 -> listOf(TileSpace(0, 0))
    2 -> listOf(TileSpace(0, 0), if (portrait) TileSpace(0, 1) else TileSpace(1, 0))
    3 -> if (portrait) listOf(TileSpace(0, 0, 2), TileSpace(0, 2), TileSpace(1, 2))
        else listOf(TileSpace(0, 0, 2), TileSpace(2, 0), TileSpace(2, 1))
    4 -> List(4) { TileSpace(it % 2, it / 2) }
    else -> emptyList()
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun PhoneMultiview(
    c: Controller, menu: PhoneMenuActions, visible: Boolean, interaction: Int,
    reveal: () -> Unit, onGuide: (Int?) -> Unit, onAddChannel: () -> Unit, previewBounds: Rect? = null,
) {
    var actionsId by remember { mutableStateOf<Int?>(null) }
    var showLayout by remember { mutableStateOf(false) }
    var showInfo by remember { mutableStateOf(false) }
    var showControls by remember { mutableStateOf(false) }
    var recoveries by remember { mutableIntStateOf(0) }
    val density = LocalDensity.current
    val zoom = c.mvWins.firstOrNull { it.id == c.mvFullId }
    val zoomClock = rememberZoomClock(zoom)
    val actionTile = c.mvWins.firstOrNull { it.id == actionsId }

    val interacting = menu.expanded || actionTile != null || showLayout
    LaunchedEffect(visible, interaction, interacting, zoom?.id, zoomClock.playing) {
        showControls = visible
        if (visible && !interacting && (zoom == null || zoomClock.playing)) {
            delay(CONTROLS_MS)
            showControls = false
        }
    }
    LaunchedEffect(visible, interaction, recoveries) {
        showInfo = visible
        if (visible) {
            delay(CHANNEL_INFO_MS)
            showInfo = false
        }
    }
    LaunchedEffect(c) {
        var interrupted = emptySet<Int>()
        snapshotFlow {
            c.mvWins.mapNotNull { tile -> tile.owner?.let { tile.id to (it.notice != null) } }
        }.collect { states ->
            if (states.any { (id, pending) -> id in interrupted && !pending }) recoveries++
            interrupted = states.filter { it.second }.map { it.first }.toSet()
        }
    }
    LaunchedEffect(visible, actionTile) {
        if (!visible || actionTile == null) actionsId = null
        if (!visible) showLayout = false
    }

    fun dismissActions() {
        actionsId = null
        reveal()
    }

    fun returnToTiles() {
        c.closeUnifiedZoom()
        reveal()
    }

    BackHandler(enabled = visible && actionTile == null && !showLayout && c.dlg == null) {
        if (zoom != null) returnToTiles() else onGuide(null)
    }

    Box(Modifier.fillMaxSize().zIndex(if (visible) 0f else 1f).clipToBounds().background(if (visible) Color.Black else Color.Transparent)) {
        if (visible) Box(Modifier.matchParentSize().pointerInput(Unit) { detectTapGestures { reveal() } })
        // Keep the keyed views mounted in the same order when resizing, zooming, or browsing.
        val chromeHeight = 48.dp
        BoxWithConstraints(Modifier.fillMaxSize().then(
            if (zoom == null) Modifier.padding(4.dp)
            else Modifier
        )) {
            val positions = tileSpaces(c.mvWins.size, maxHeight > maxWidth)
            val columns = positions.maxOfOrNull { it.column + it.span } ?: 1
            val rows = positions.maxOfOrNull { it.row + it.span } ?: 1
            val gap = minOf(4.dp, maxWidth / (columns * 2), maxHeight / (rows * 2))
            val unitWidth = minOf((maxWidth - gap * (columns - 1)) / columns,
                (maxHeight - gap * (rows - 1)) / rows * VIDEO_ASPECT).coerceAtLeast(0.dp)
            val unitHeight = unitWidth / VIDEO_ASPECT
            val left = (maxWidth - (unitWidth * columns + gap * (columns - 1))) / 2
            val top = (maxHeight - (unitHeight * rows + gap * (rows - 1))) / 2
            val focusedRects = if (c.mvLayout != MultiviewLayout.BALANCED) c.focusedTileRects() else null
            c.mvWins.forEachIndexed { index, tile ->
                key(tile.id) {
                    val space = positions[index]
                    val preview = !visible && index == c.mvSel && previewBounds != null && tile.owner != null
                    val shown = visible && (zoom == null || zoom === tile) || preview
                    val layout = if (preview && previewBounds != null) Modifier.offset {
                        IntOffset(previewBounds.left.toInt(), previewBounds.top.toInt())
                    }.size(with(density) { previewBounds.width.toDp() }, with(density) { previewBounds.height.toDp() })
                    else if (!visible) Modifier.offset(x = -maxWidth).size(unitWidth * space.span, unitHeight * space.span)
                    else if (zoom === tile) Modifier.fillMaxSize().zIndex(1f)
                    else if (focusedRects != null) {
                        val r = focusedRects[index]
                        Modifier.offset(maxWidth * r.x + gap / 2, maxHeight * r.y + gap / 2)
                            .size((maxWidth * r.width - gap).coerceAtLeast(0.dp),
                                (maxHeight * r.height - gap).coerceAtLeast(0.dp))
                    }
                    else Modifier.offset(left + (unitWidth + gap) * space.column, top + (unitHeight + gap) * space.row)
                        .size(unitWidth * space.span + gap * (space.span - 1),
                            unitHeight * space.span + gap * (space.span - 1))
                    val selected = index == c.mvSel
                    PhoneTile(c, tile, layout.alpha(if (shown) 1f else 0f), c.chName(tile.guide),
                        shown, showInfo && visible, selected && visible, zoom === tile, preview,
                        onSelect = { if (preview) menu.resume() else if (selected) actionsId = tile.id else c.selectUnifiedTile(index); reveal() },
                    )
                }
            }
        }
        if (visible) {
            if (zoom == null) {
                if (showControls) Surface(Modifier.align(Alignment.TopCenter).zIndex(2f).fillMaxWidth(), color = Color(0xe6151f2e)) {
                    Row(Modifier.height(chromeHeight), verticalAlignment = Alignment.CenterVertically) {
                        PhoneMenu(menu)
                        Text("Multiview", Modifier.weight(1f).pointerInput(Unit) { detectTapGestures { reveal() } },
                            style = MaterialTheme.typography.titleMedium)
                        if (c.mvWins.isNotEmpty() && c.mvWins.size < c.maxTiles) {
                            TextButton(onClick = onAddChannel) { Text("Add channel") }
                        }
                    }
                }
                if (c.mvWins.isEmpty()) {
                    FilledTonalButton(onAddChannel, Modifier.align(Alignment.Center)) { Text("Add channel") }
                }
            } else {
                Surface(Modifier.align(Alignment.TopCenter).zIndex(2f).fillMaxWidth().windowInsetsPadding(
                    WindowInsets.systemBarsIgnoringVisibility.union(WindowInsets.displayCutout)
                        .only(WindowInsetsSides.Top + WindowInsetsSides.Horizontal)
                ), color = Color(0xe6151f2e)) {
                    Column(Modifier.padding(8.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                        Row(Modifier.fillMaxWidth().height(chromeHeight), verticalAlignment = Alignment.CenterVertically) {
                            TextButton(onClick = ::returnToTiles) { Text("Back to Multiview") }
                        }
                        Text(zoomClock.label, style = MaterialTheme.typography.labelLarge)
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp, Alignment.CenterHorizontally)) {
                            if (zoom.owner != null && zoom.owner?.notice == null) {
                                TextButton({ c.toggleZoomPlayback(zoom); reveal() }) { Text(if (zoomClock.playing) "Pause" else "Play") }
                                if (c.zoomSeekable(zoom)) {
                                    TextButton({ c.seekZoom(zoom, -15); reveal() }) { Text("−15s") }
                                    TextButton({ c.seekZoom(zoom, -300); reveal() }) { Text("−5m") }
                                    TextButton({ c.seekZoom(zoom, 30); reveal() }) { Text("+30s") }
                                    TextButton({ c.zoomGoLive(zoom); reveal() }) { Text("Go Live") }
                                }
                            }
                            TextButton({ actionsId = zoom.id }) { Text("Tile actions") }
                        }
                    }
                }
            }
            if (c.toast.isNotBlank()) {
                Surface(Modifier.align(Alignment.BottomCenter).zIndex(2f).padding(12.dp), shape = MaterialTheme.shapes.medium) {
                    Text(c.toast, Modifier.padding(horizontal = 12.dp, vertical = 8.dp))
                }
            }
        }
    }

    if (visible && actionTile != null) {
        val tile = actionTile
        val owner = tile.owner
        fun action(run: () -> Unit) {
            dismissActions()
            if (tile in c.mvWins) run()
        }

        Dialog(onDismissRequest = ::dismissActions) {
            Surface(shape = MaterialTheme.shapes.large) {
                Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp)) {
                    Text("Tile actions", style = MaterialTheme.typography.titleLarge)
                    owner?.takeIf { it.notice != null && it.error.isNotBlank() }?.let {
                        Text(it.error, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    if (c.mvWins.size < c.maxTiles) DropdownMenuItem(text = { Text("Add Screen") }, onClick = { action(onAddChannel) })
                    DropdownMenuItem(text = { Text("Remove Screen") }, onClick = { action { c.removeUnifiedTile(tile) } })
                    DropdownMenuItem(text = { Text("Change Channel") }, onClick = { action { onGuide(tile.id) } })
                    DropdownMenuItem(text = { Text("Layout") }, onClick = { action { showLayout = true } })
                    if (c.mvLayout != MultiviewLayout.BALANCED && tile.id != c.mvPrimaryId)
                        DropdownMenuItem(text = { Text("Make Primary") }, onClick = {
                            action { returnToTiles(); c.makePrimary(tile) }
                        })
                    DropdownMenuItem(text = { Text(if (zoom == null) "Zoom" else "Back to Multiview") }, onClick = {
                        action { if (zoom == null) c.mvFullId = tile.id else c.closeUnifiedZoom() }
                    })
                    DropdownMenuItem(text = { Text("Captions…") },
                        onClick = { action { c.toggleTileCaptions(tile) } })
                    DropdownMenuItem(text = { Text(if (owner == null) "Start Playback" else "Stop Playback") },
                        onClick = { action { c.toggleTilePlayback(tile) } })
                    DropdownMenuItem(text = { Text("Quality (all screens)") },
                        onClick = { action { c.openPlaybackQuality() } })
                    DropdownMenuItem(text = { Text("Exit Multiview") }, onClick = { action { c.exitUnifiedMultiview() } })
                    TextButton(onClick = ::dismissActions, modifier = Modifier.align(Alignment.End)) { Text("Close") }
                }
            }
        }
    }
    if (visible && showLayout) MultiviewLayoutDialog(c.mvLayout,
        onSelect = { c.chooseMultiviewLayout(it); showLayout = false; reveal() },
        onClose = { showLayout = false; reveal() })
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun PhoneTile(
    c: Controller, tile: MvWin, modifier: Modifier, name: String, shown: Boolean, showInfo: Boolean,
    active: Boolean, zoom: Boolean, preview: Boolean, onSelect: () -> Unit,
) {
    val select by rememberUpdatedState(onSelect)
    val owner = tile.owner
    val audio = active && owner != null && owner.notice != RecoveryState.FAILED
    val semantics = if (shown) Modifier.semantics {
        contentDescription = if (preview) "Playback preview" else "Tile ${tile.guide}"
        selected = active
        onClick { onSelect(); true }
        if (audio) stateDescription = "Audio active"
    } else Modifier
    Box(modifier.clipToBounds().background(Color.Black).then(semantics)) {
        MultiviewVideo(c, tile)
        if (!shown) return@Box
        if (active && !zoom) Box(Modifier.matchParentSize().border(2.dp, MaterialTheme.colorScheme.primary))
        val status = when {
            owner == null -> "Stopped"
            owner.notice != null -> owner.recoveryTitle
            owner.loading -> "Connecting…"
            else -> null
        }
        if (status != null) {
            Surface(Modifier.align(Alignment.Center).padding(5.dp), shape = MaterialTheme.shapes.small,
                color = Color(0xe6151f2e)) {
                Text(status, Modifier.padding(6.dp), style = MaterialTheme.typography.labelLarge,
                    maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
        }
        if (showInfo) {
            val detail = listOfNotNull("${tile.guide} $name", "Audio".takeIf { audio }, "CC".takeIf { tile.cc })
                .joinToString(" · ")
            val infoModifier = if (zoom) Modifier.align(Alignment.BottomStart).windowInsetsPadding(
                WindowInsets.navigationBarsIgnoringVisibility.union(WindowInsets.displayCutout)
                    .only(WindowInsetsSides.Bottom + WindowInsetsSides.Horizontal)
            ) else Modifier.align(Alignment.TopStart)
            Surface(infoModifier.padding(5.dp), shape = MaterialTheme.shapes.small, color = Color(0xe6151f2e)) {
                Text(detail, Modifier.padding(horizontal = 6.dp, vertical = 4.dp),
                    style = MaterialTheme.typography.labelMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
        }
        // Taps pass through the informational overlays to the tile interaction.
        Box(Modifier.matchParentSize().pointerInput(Unit) { detectTapGestures { select() } })
    }
}
