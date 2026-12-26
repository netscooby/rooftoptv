package com.netscooby.rooftoptv.guide

import android.view.KeyEvent as NativeKey
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Image
import androidx.compose.ui.res.painterResource
import com.netscooby.rooftoptv.R
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.focusable
import androidx.compose.foundation.gestures.scrollBy
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.*
import androidx.compose.runtime.snapshots.SnapshotStateMap
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import com.netscooby.rooftoptv.Channel
import com.netscooby.rooftoptv.Program
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.collectLatest
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle

private val background = Color(0xff0e1521)
private val panel = Color(0xff151f2e)
private val block = Color(0xff1a2637)
private val airing = Color(0xff24364e)
private val playing = Color(0xff233e59)
private val selected = Color(0xff2f5278)
private val ink = Color(0xffeef4fc)
private val muted = Color(0xffa5b6cb)
private val blue = Color(0xff59e2b7)
private val red = Color(0xffff8997)
private val line = Color(0xff2a394d)
private val shape = RoundedCornerShape(5.dp)
private val colorScheme = darkColorScheme(primary = blue, background = background, surface = panel, onSurface = ink)

@Composable
internal fun UnifiedGuide(
    onOpenLegacy: () -> Unit,
    data: GuideSchedule? = null,
    status: String = "",
    lastChannel: String? = null,
    onPreviewBounds: (Rect) -> Unit = {},
    visible: Boolean = true,
    live: GuidePlaybackActions? = null,
    viewingChannel: String? = null,
    onResumeViewing: (() -> Unit)? = null,
    playbackDialogOpen: Boolean = false,
    viewing: GuideViewing = GuideViewing.SINGLE,
    heading: String = "TV Guide",
    initialFilter: GuideFilter = GuideFilter.ALL,
    onFilterChanged: (GuideFilter) -> Unit = {},
) {
    val startup = remember { Instant.now().epochSecond }
    val zone = remember { ZoneId.systemDefault() }
    val time = remember(zone) { DateTimeFormatter.ofLocalizedTime(FormatStyle.SHORT).withZone(zone) }
    val date = remember(zone) { DateTimeFormatter.ofPattern("EEE, MMM d").withZone(zone) }
    val targets = remember { mutableStateMapOf<GuideFocus, FocusRequester>() }
    val gridAnchor = remember { FocusRequester() }
    var guideHasFocus by remember { mutableStateOf(false) }
    val rows = rememberLazyListState()
    var pageScroll by remember { mutableStateOf<Triple<Int, Int, Int>?>(null) }
    val navigationState = remember {
        mutableStateOf(GuideNavigation(data ?: guideFixtures(startup), startup,
            selection = lastChannel?.let { GuideSelection(it) }, viewing = viewing).enterAtNow(startup, viewingChannel).filterBy(initialFilter))
    }
    var navigation by navigationState
    var overlays by remember { mutableStateOf(GuideOverlays()) }
    var wasVisible by remember { mutableStateOf(visible) }
    LaunchedEffect(data, visible, viewing) {
        val mode = navigation.copy(viewing = viewing)
        val updated = if (data != null) mode.replace(data) else mode.resolve()
        navigation = if (visible && !wasVisible) updated.enterAtNow(Instant.now().epochSecond, viewingChannel).filterBy(initialFilter)
            else updated
        if (!visible) overlays = GuideOverlays()
        wasVisible = visible
    }
    var unavailable by remember { mutableStateOf("") }
    val overlay = overlays.current
    BackHandler(enabled = visible && overlay == null && !playbackDialogOpen) {
        if (onResumeViewing != null) onResumeViewing()
        else navigation = navigation.enterAtNow(Instant.now().epochSecond).filterBy(navigation.filter)
    }
    fun open(next: GuideOverlay) { overlays = overlays.open(next) }
    fun close() { overlays = overlays.close() }
    fun action(action: GuideAction) {
        if (action == GuideAction.WATCH && live != null) {
            navigation.selectedChannel?.let { live.watch(it.guide) }
            overlays = GuideOverlays()
            return
        }
        if (live != null && action != GuideAction.WATCH) {
            val channel = navigation.selectedChannel ?: return
            val program = navigation.program ?: return
            if (overlays.current == GuideOverlay.PROGRAM) close()
            live.recordProgram(channel, program)
            return
        }
        unavailable = action.label
        open(GuideOverlay.UNAVAILABLE)
    }
    fun timeline(index: Int) {
        when (index) {
            2 -> navigation = navigation.toNow(Instant.now().epochSecond)
            5 -> open(GuideOverlay.DATE)
            else -> navigation = navigation.jump(timelineOffsets[index])
        }
    }
    fun activate() {
        when (navigation.region) {
            Region.MENU -> open(GuideOverlay.MENU)
            Region.ACTIONS -> navigation.actions.getOrNull(navigation.action.coerceAtMost(navigation.actions.lastIndex))?.let(::action)
            Region.TIMELINE -> timeline(navigation.timeline)
            Region.GRID -> open(if (navigation.selectedChannel == null) GuideOverlay.FILTER else GuideOverlay.PROGRAM)
        }
    }
    LaunchedEffect(Unit) {
        while (true) {
            delay(15_000)
            navigation = navigation.copy(now = Instant.now().epochSecond).resolve()
        }
    }
    val focus = navigation.focus
    val rowIndex = navigation.rows.indexOfFirst { it.guide == navigation.selection?.channel }
    val windowFocused = LocalWindowInfo.current.isWindowFocused
    val entryReady = visible && wasVisible
    LaunchedEffect(focus, rowIndex, overlay, windowFocused, entryReady) {
        if (!entryReady || overlay != null || !windowFocused) return@LaunchedEffect
        if (!guideHasFocus || targets[focus] == null) gridAnchor.requestFocus()
        if (focus is GuideFocus.Grid && rowIndex >= 0) {
            pageScroll?.takeIf { it.first == rowIndex }?.let {
                rows.scrollToItem(it.second, it.third)
                pageScroll = null
            }
            rows.reveal(rowIndex)
        }
        // Lazy rows may attach their requester after the scroll. Cancel when the target changes.
        snapshotFlow { targets[focus] to guideHasFocus }.collectLatest { (requester, hasFocus) ->
            if (requester == null) return@collectLatest
            withFrameNanos { }
            if (!hasFocus && !guideHasFocus) gridAnchor.requestFocus()
            requester.requestFocus()
        }
    }
    if (!entryReady) return
    MaterialTheme(colorScheme = colorScheme) {
        BoxWithConstraints(
            Modifier.fillMaxSize().background(background).padding(horizontal = 24.dp, vertical = 12.dp)
                .focusRequester(gridAnchor)
                .onFocusChanged { guideHasFocus = it.hasFocus }
                .onPreviewKeyEvent { event ->
                    val key = event.nativeKeyEvent
                    val direction = when (key.keyCode) {
                        NativeKey.KEYCODE_DPAD_UP -> Direction.UP
                        NativeKey.KEYCODE_DPAD_DOWN -> Direction.DOWN
                        NativeKey.KEYCODE_DPAD_LEFT -> Direction.LEFT
                        NativeKey.KEYCODE_DPAD_RIGHT -> Direction.RIGHT
                        else -> null
                    }
                    when {
                        overlay != null -> false
                        key.keyCode == NativeKey.KEYCODE_CHANNEL_UP || key.keyCode == NativeKey.KEYCODE_PAGE_UP ||
                            key.keyCode == NativeKey.KEYCODE_CHANNEL_DOWN || key.keyCode == NativeKey.KEYCODE_PAGE_DOWN -> {
                            if (key.action == NativeKey.ACTION_DOWN) {
                                val info = rows.layoutInfo
                                val page = guidePageSize(info.viewportEndOffset - info.viewportStartOffset,
                                    info.visibleItemsInfo.firstOrNull()?.size ?: 0)
                                val step = if (key.keyCode == NativeKey.KEYCODE_CHANNEL_UP || key.keyCode == NativeKey.KEYCODE_PAGE_UP) -1 else 1
                                val next = navigation.pageChannels(step, page)
                                val index = next.rows.indexOfFirst { it.guide == next.selection?.channel }
                                if (index >= 0 && index != rowIndex) pageScroll = Triple(index,
                                    (rows.firstVisibleItemIndex + index - rowIndex.coerceAtLeast(0)).coerceAtLeast(0), rows.firstVisibleItemScrollOffset)
                                navigation = next
                            }
                            true
                        }
                        direction != null -> {
                            if (key.action == NativeKey.ACTION_DOWN) {
                                if (direction == Direction.LEFT && navigation.copy(now = System.currentTimeMillis() / 1000).leftOpensMenu) {
                                    if (key.repeatCount == 0) open(GuideOverlay.MENU)
                                } else navigation = navigation.move(direction)
                            }
                            true
                        }
                        key.isSelect() -> {
                            if (activatesSelect(key.action == NativeKey.ACTION_DOWN, key.repeatCount)) activate()
                            true
                        }
                        else -> false
                    }
                }.focusable()
        ) {
            val layout = GuideLayout.forSize(maxWidth.value.toInt(), maxHeight.value.toInt())
            LaunchedEffect(layout.span) { navigation = navigation.copy(span = layout.span).resolve() }
            val track = maxWidth - layout.label.dp
            Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row(Modifier.fillMaxWidth().height(44.dp).background(panel, shape).padding(horizontal = 10.dp),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    GuideButton("Menu", targets.target(GuideFocus.Menu)) {
                        navigation = navigation.copy(region = Region.MENU)
                        open(GuideOverlay.MENU)
                    }
                    Image(painterResource(R.drawable.roof_mark), contentDescription = null, modifier = Modifier.size(36.dp))
                    Text(buildAnnotatedString {
                        append("Rooftop TV")
                    }, color = ink, fontWeight = FontWeight.Bold, fontSize = 21.sp)
                    Spacer(Modifier.weight(1f))
                    Text(time.format(Instant.ofEpochSecond(navigation.now)), color = ink, fontSize = 15.sp)
                }
                GuideOverview(navigation, layout.preview.dp, time, date, targets, onPreviewBounds,
                    if (live == null) "Preview unavailable in fixture mode" else live.previewStatus) { index, choice ->
                    navigation = navigation.copy(region = Region.ACTIONS, action = index)
                    action(choice)
                }
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                    Column(Modifier.weight(1f)) {
                        Text(heading, color = ink, fontSize = 17.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
                        Text(listOf("${navigation.filter.label} · ${date.format(Instant.ofEpochSecond(navigation.origin))}", status)
                            .filter { it.isNotBlank() }.joinToString(" · "),
                            color = muted, fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                    timelineLabels.forEachIndexed { index, label ->
                        GuideButton(label, targets.target(GuideFocus.Timeline(index))) {
                            navigation = navigation.copy(region = Region.TIMELINE, timeline = index)
                            timeline(index)
                        }
                    }
                }
                Column(Modifier.weight(1f).fillMaxWidth()) {
                    Row(Modifier.fillMaxWidth().height(27.dp).background(panel)) {
                        Text("Channel", Modifier.width(layout.label.dp).padding(start = 8.dp, top = 4.dp), color = muted, fontSize = 12.sp)
                        Box(Modifier.width(track).fillMaxHeight().clip(RoundedCornerShape(0.dp))) {
                            val firstTick = halfHour(navigation.origin + HALF_HOUR - 1)
                            for (tick in firstTick until navigation.origin + navigation.span step HALF_HOUR) {
                                Text(time.format(Instant.ofEpochSecond(tick)),
                                    Modifier.offset(x = track * ((tick - navigation.origin).toFloat() / navigation.span)).padding(start = 6.dp, top = 4.dp),
                                    color = muted, fontSize = 12.sp, maxLines = 1)
                            }
                            NowMarker(navigation.now, navigation.origin, navigation.span, track)
                        }
                    }
                    val select = remember {
                        { channel: String?, choice: Program? ->
                            if (channel == null) {
                                navigation = navigation.copy(region = Region.GRID)
                                open(GuideOverlay.FILTER)
                            } else {
                                navigation = if (choice == null) navigation.copy(region = Region.GRID,
                                    selection = GuideSelection(channel), anchor = navigation.origin)
                                else navigation.select(channel, choice)
                                open(GuideOverlay.PROGRAM)
                            }
                        }
                    }
                    GuideGrid(navigationState, rows, layout, track, targets, select)
                }
            }
        }
        if (overlay != null) {
            GuideDialog(overlay, navigation, zone, unavailable, onClose = ::close, onOpen = ::open,
                onAction = ::action, onLegacy = onOpenLegacy,
                live = live,
                restoredIndex = overlays.focusedIndex, onFocusIndex = { overlays = overlays.rememberFocus(overlay, it) },
                onFilter = { navigation = navigation.filterBy(it); onFilterChanged(it); close() },
                onType = { navigation = navigation.typeBy(it); close() },
                onDate = { navigation = navigation.goToDate(it, zone); close() },
                onSearch = { channel, program ->
                    navigation = navigation.select(channel, program)
                    overlays = GuideOverlays()
                })
        }
    }
}

private val timelineLabels = listOf("−1h", "−30m", "Now", "+12h", "+24h", "Go to date")
private val timelineOffsets = listOf(-3600L, -1800L, 0L, 43200L, 86400L)

@Composable
private fun GuideOverview(
    state: GuideNavigation, preview: Dp, time: DateTimeFormatter, date: DateTimeFormatter,
    targets: MutableMap<GuideFocus, FocusRequester>, onPreviewBounds: (Rect) -> Unit, previewStatus: String,
    onAction: (Int, GuideAction) -> Unit,
) {
    val channel = state.selectedChannel
    val program = state.program
    Row(Modifier.fillMaxWidth().height(preview * (9f / 16f)), horizontalArrangement = Arrangement.spacedBy(16.dp)) {
        Box(Modifier.width(preview).fillMaxHeight().background(Color(0xff05080e), shape).border(1.dp, line, shape)
            .onGloballyPositioned { onPreviewBounds(it.boundsInRoot()) },
            contentAlignment = Alignment.Center) {
            if (previewStatus.isNotBlank()) Text(previewStatus, Modifier.padding(8.dp), color = muted, fontSize = 13.sp)
        }
        Column(Modifier.weight(1f).fillMaxHeight(), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            val channelLabel = channel?.let { "${it.guide} ${it.name}" }.orEmpty()
            val whenLabel = program?.let {
                val start = Instant.ofEpochSecond(it.start)
                val end = Instant.ofEpochSecond(it.end)
                val endDate = if (date.format(start) == date.format(end)) "" else date.format(end) + " "
                "${date.format(start)} · ${time.format(start)}–$endDate${time.format(end)}"
            }.orEmpty()
            Text(listOf(channelLabel, whenLabel).filter { it.isNotEmpty() }.joinToString(" · "),
                color = blue, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(program?.title ?: if (channel != null) "No program listings" else "TV Guide",
                color = ink, fontSize = 23.sp, fontWeight = FontWeight.Bold, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(listOfNotNull(program?.sub, program?.desc).filter { it.isNotBlank() }.joinToString(" · "),
                Modifier.weight(1f), color = muted, fontSize = 14.sp, maxLines = 3, overflow = TextOverflow.Ellipsis)
            Row(horizontalArrangement = Arrangement.spacedBy(7.dp), verticalAlignment = Alignment.CenterVertically) {
                state.actions.forEachIndexed { index, action ->
                    GuideButton(state.actionLabel(action), targets.target(GuideFocus.Action(index)), primary = index == 0) { onAction(index, action) }
                }
                state.recording?.let { Text("● ${it.label}", color = red, fontSize = 13.sp) }
            }
        }
    }
}

@Composable
private fun GuideGrid(
    state: State<GuideNavigation>, rows: LazyListState, layout: GuideLayout, track: Dp,
    targets: SnapshotStateMap<GuideFocus, FocusRequester>, onSelect: (String?, Program?) -> Unit,
) {
    val channels by remember(state) { derivedStateOf(structuralEqualityPolicy()) { state.value.rows } }
    if (channels.isEmpty()) {
        val empty by remember(state) { derivedStateOf { state.value.schedule.channels.isEmpty() } }
        Box(Modifier.fillMaxWidth().height(50.dp), contentAlignment = Alignment.CenterStart) {
            GuideButton(if (empty) "No channels available" else "No channels match this filter",
                targets.target(GuideFocus.Grid(null))) { onSelect(null, null) }
        }
    } else {
        LazyColumn(state = rows, modifier = Modifier.fillMaxSize()) {
            items(channels, key = { it.guide }) { channel ->
                GuideRow(state, channel, layout, track, targets) { onSelect(channel.guide, it) }
            }
        }
    }
}

private suspend fun LazyListState.reveal(index: Int) {
    val layout = layoutInfo
    val visible = layout.visibleItemsInfo
    val item = visible.firstOrNull { it.index == index }
    val last = visible.lastOrNull()
    // A step past the bottom should reveal one row instead of replacing the viewport.
    val delta = when {
        item != null -> when {
            item.offset < layout.viewportStartOffset -> item.offset - layout.viewportStartOffset
            item.offset + item.size > layout.viewportEndOffset -> item.offset + item.size - layout.viewportEndOffset
            else -> 0
        }
        last != null && index == last.index + 1 -> last.offset + 2 * last.size - layout.viewportEndOffset
        else -> {
            scrollToItem(index)
            return
        }
    }
    if (delta != 0) scrollBy(delta.toFloat())
}

@Composable
private fun GuideRow(
    state: State<GuideNavigation>, channel: Channel, layout: GuideLayout, track: Dp,
    targets: MutableMap<GuideFocus, FocusRequester>, onSelect: (Program?) -> Unit,
) {
    val schedule by remember(state) { derivedStateOf(referentialEqualityPolicy()) { state.value.schedule } }
    val origin by remember(state) { derivedStateOf(structuralEqualityPolicy()) { state.value.origin } }
    val span by remember(state) { derivedStateOf(structuralEqualityPolicy()) { state.value.span } }
    val now by remember(state) { derivedStateOf(structuralEqualityPolicy()) { state.value.now } }
    val selection by remember(state, channel.guide) {
        derivedStateOf(structuralEqualityPolicy()) { state.value.selection?.takeIf { it.channel == channel.guide } }
    }
    val blocks = remember(schedule, origin, span, channel.guide) {
        schedule.blocks(channel.guide, origin, span)
    }
    val own = schedule.playing == channel.guide
    val channelOnly = GuideSelection(channel.guide)
    Row(Modifier.fillMaxWidth().height(layout.row.dp)) {
        Box(Modifier.width(layout.label.dp).fillMaxHeight().padding(end = 1.dp, bottom = 1.dp)) {
            val focusTarget = if (blocks.isEmpty() || selection == channelOnly) targets.target(GuideFocus.Grid(channelOnly)) else Modifier
            GuideButton("${channel.guide}  ${channel.name}", focusTarget.fillMaxSize(), isSelected = selection == channelOnly,
                fill = if (own) playing else panel, compact = true, channelIcon = channel.icon) { onSelect(null) }
        }
        Box(Modifier.width(track).fillMaxHeight().clip(RoundedCornerShape(0.dp))) {
            if (blocks.isEmpty()) Text("No listings", Modifier.align(Alignment.CenterStart).padding(start = 8.dp), color = muted, fontSize = 12.sp)
            blocks.forEach { segment ->
                val item = segment.program
                val choice = GuideSelection(channel.guide, item.key)
                val live = now in item.start until item.end
                val status = schedule.recordings[choice]
                key(choice) {
                    GuideButton((if (status != null) "● " else "") + item.title,
                        targets.target(GuideFocus.Grid(choice)).offset(x = track * segment.offset)
                            .width(track * segment.width).fillMaxHeight().padding(end = 2.dp, bottom = 2.dp),
                        isSelected = selection == choice,
                        fill = if (own && live) playing else if (live) airing else block,
                        compact = true, recorded = status != null) { onSelect(item) }
                }
            }
            NowMarker(now, origin, span, track)
        }
    }
}

@Composable
private fun NowMarker(now: Long, origin: Long, span: Long, track: Dp) {
    if (now in origin until origin + span) {
        Box(Modifier.offset(x = track * ((now - origin).toFloat() / span))
            .width(1.dp).fillMaxHeight().background(red))
    }
}

@Composable
private fun MutableMap<GuideFocus, FocusRequester>.target(key: GuideFocus): Modifier {
    val requester = remember(key) { FocusRequester() }
    DisposableEffect(key, requester) {
        put(key, requester)
        onDispose { if (get(key) === requester) remove(key) }
    }
    return Modifier.focusRequester(requester)
}

@Composable
internal fun GuideButton(
    label: String, modifier: Modifier = Modifier, isSelected: Boolean = false, primary: Boolean = false,
    fill: Color = panel, compact: Boolean = false, recorded: Boolean = false, channelIcon: String = "",
    onFocused: (() -> Unit)? = null, fontWeight: FontWeight? = null, onClick: () -> Unit,
) {
    var focused by remember { mutableStateOf(false) }
    val surface = if (primary) blue else if (isSelected || focused) selected else fill
    val stroke = if (focused) Color.White else if (recorded) red else if (isSelected || primary) blue else line
    Box(modifier.heightIn(min = 34.dp).clip(shape).background(surface)
        .border(if (focused) 3.dp else 1.dp, stroke, shape)
        .onFocusChanged {
            focused = it.isFocused
            if (focused) onFocused?.invoke()
        }
        .onPreviewKeyEvent { event -> event.nativeKeyEvent.let {
            if (!it.isSelect()) false
            else { if (activatesSelect(it.action == NativeKey.ACTION_DOWN, it.repeatCount)) onClick(); true }
        } }
        .clickable(role = Role.Button, onClick = onClick)
        .semantics { selected = isSelected }
        .padding(horizontal = if (compact) 6.dp else 9.dp), contentAlignment = Alignment.CenterStart) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(if (channelIcon.isBlank()) 0.dp else 5.dp)) {
            if (channelIcon.isNotBlank()) com.netscooby.rooftoptv.ChannelLogo(channelIcon, Modifier.size(24.dp))
            Text(label, color = if (primary) background else if (recorded) red else ink,
                fontWeight = fontWeight,
                fontSize = if (compact) 13.sp else 14.sp, maxLines = if (compact) 2 else 1, overflow = TextOverflow.Ellipsis)
        }
    }
}

private fun NativeKey.isSelect() = keyCode == NativeKey.KEYCODE_DPAD_CENTER ||
    keyCode == NativeKey.KEYCODE_ENTER || keyCode == NativeKey.KEYCODE_NUMPAD_ENTER
