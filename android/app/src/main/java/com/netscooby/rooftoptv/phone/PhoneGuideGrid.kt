package com.netscooby.rooftoptv.phone

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.Orientation
import androidx.compose.foundation.gestures.rememberScrollableState
import androidx.compose.foundation.gestures.scrollable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.netscooby.rooftoptv.Channel
import com.netscooby.rooftoptv.GUIDE_TYPES
import com.netscooby.rooftoptv.Program
import com.netscooby.rooftoptv.guide.GuideFilter
import com.netscooby.rooftoptv.guide.GuideSchedule
import com.netscooby.rooftoptv.guide.GuideSelection
import com.netscooby.rooftoptv.guide.HALF_HOUR
import com.netscooby.rooftoptv.guide.RecordingStatus
import com.netscooby.rooftoptv.guide.halfHour
import com.netscooby.rooftoptv.guide.key
import kotlin.math.ceil
import kotlin.math.floor
import kotlinx.coroutines.launch

private const val DP_PER_MINUTE = 5f
private val channelWidth = 88.dp

@Composable
internal fun PhoneGuideGrid(
    schedule: GuideSchedule, channels: List<Channel>, now: Long, position: MutableState<Double?>,
    filter: GuideFilter, type: String?, onFilter: (GuideFilter, String?, Long, Long) -> Unit,
    status: String, playing: String?, selection: GuideSelection?, listState: LazyListState, onRefresh: () -> Unit,
    onChannel: (Channel) -> Unit, onProgram: (Channel, Program) -> Unit, modifier: Modifier = Modifier,
    openFilters: Boolean = false, onFiltersDismissed: () -> Unit = {},
) {
    var filtersOpen by remember { mutableStateOf(false) }
    LaunchedEffect(openFilters) { if (openFilters) { filtersOpen = true; onFiltersDismissed() } }
    var typesOpen by remember { mutableStateOf(false) }
    val line = MaterialTheme.colorScheme.outline.copy(alpha = .24f)
    val earliest = halfHour(now - 3600L)
    val end = remember(schedule) { schedule.latestEnd }
    val density = LocalDensity.current
    val timeTextStyle = MaterialTheme.typography.labelMedium
    val titleTextStyle = MaterialTheme.typography.bodyMedium
    val timeHeight = with(density) { timeTextStyle.lineHeight.toDp() }
    val titleHeight = with(density) { titleTextStyle.lineHeight.toDp() }
    val rowHeight = maxOf(60.dp, timeHeight + titleHeight + 12.dp)

    BoxWithConstraints(modifier.fillMaxWidth()) {
        val trackWidth = (maxWidth - channelWidth).coerceAtLeast(1.dp)
        val secondsPerPixel = 60.0 / with(density) { DP_PER_MINUTE.dp.toPx() }
        val span = ceil(trackWidth.value * 60 / DP_PER_MINUTE).toLong()
        val latest = (end - span).coerceAtLeast(halfHour(now))
        fun leftEdge() = (position.value ?: halfHour(now).toDouble()).coerceIn(earliest.toDouble(), latest.toDouble())
        val left = leftEdge()
        val start = floor(left).toLong()
        val stop = start + span + 1
        val horizontal = rememberScrollableState { delta ->
            val current = leftEdge()
            val next = (current - delta * secondsPerPixel).coerceIn(earliest.toDouble(), latest.toDouble())
            if (next != current) position.value = next
            ((current - next) / secondsPerPixel).toFloat()
        }
        val scope = rememberCoroutineScope()
        val typeLabel = GUIDE_TYPES.firstOrNull { it.first == type }?.second
        val filterLabel = when {
            typeLabel == null -> filter.label
            filter == GuideFilter.ALL -> typeLabel
            else -> "${filter.label} · $typeLabel"
        }
        val gridSemantics = Modifier.semantics {
            horizontalScrollAxisRange = ScrollAxisRange(
                value = { ((left - earliest) / secondsPerPixel).toFloat() },
                maxValue = { ((latest - earliest) / secondsPerPixel).toFloat() },
            )
            scrollBy { x, _ ->
                if (x == 0f) false else {
                    scope.launch { horizontal.scroll { scrollBy(-x) } }
                    true
                }
            }
        }
        fun offset(time: Double) = (((time - left) / 60) * DP_PER_MINUTE).dp

        Column {
            Row(Modifier.fillMaxWidth().padding(horizontal = 6.dp),
                verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = { position.value = null }) { Text("Now") }
                Text(dayAndTime(start), Modifier.weight(1f), style = timeTextStyle,
                    maxLines = 1, overflow = TextOverflow.Ellipsis)
                Box {
                    TextButton(onClick = { filtersOpen = true }, modifier = Modifier.semantics {
                        contentDescription = if (typeLabel == null) "Guide filters, ${filter.label}"
                            else "Guide filters, ${filter.label}, $typeLabel"
                    }) {
                        Text(filterLabel, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                    DropdownMenu(expanded = filtersOpen, onDismissRequest = { filtersOpen = false }) {
                        GuideFilter.entries.forEach { option ->
                            DropdownMenuItem(text = { Text(option.label + if (filter == option) "  ✓" else "") },
                                onClick = {
                                    filtersOpen = false
                                    onFilter(option, type, start, stop)
                                })
                        }
                        DropdownMenuItem(text = { Text("Type") }, onClick = {
                            filtersOpen = false
                            typesOpen = true
                        })
                        if (type != null) DropdownMenuItem(text = { Text("Clear program type") }, onClick = {
                            filtersOpen = false
                            onFilter(filter, null, start, stop)
                        })
                    }
                }
            }
            if (typesOpen) AlertDialog(onDismissRequest = { typesOpen = false },
                title = { Text("Program type") }, text = {
                    LazyColumn {
                        items(GUIDE_TYPES, key = { it.first }) { (code, label) ->
                            DropdownMenuItem(text = { Text(label + if (type == code) "  ✓" else "") },
                                onClick = {
                                    typesOpen = false
                                    onFilter(filter, code, start, stop)
                                })
                        }
                    }
                }, confirmButton = {
                    TextButton(onClick = { typesOpen = false }) { Text("Close") }
                })
            if (status.isNotBlank()) Row(Modifier.padding(start = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(status, Modifier.weight(1f), style = timeTextStyle)
                TextButton(onClick = onRefresh) { Text("Refresh") }
            }
            Column(Modifier.weight(1f).then(gridSemantics).scrollable(horizontal, Orientation.Horizontal)) {
                Row(Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.surface),
                    verticalAlignment = Alignment.CenterVertically) {
                    Text("Channel", Modifier.width(channelWidth).padding(horizontal = 8.dp), style = timeTextStyle)
                    Box(Modifier.weight(1f).height(timeHeight + 8.dp).clipToBounds()) {
                        var tick = halfHour(start)
                        if (tick < start) tick += HALF_HOUR
                        while (tick < stop) {
                            Text(timeOf(tick), Modifier.offset(x = offset(tick.toDouble())).padding(start = 4.dp),
                                color = MaterialTheme.colorScheme.onSurfaceVariant, style = timeTextStyle, maxLines = 1)
                            tick += HALF_HOUR
                        }
                    }
                }
                HorizontalDivider(color = line)
                if (channels.isEmpty()) {
                    Text(if (schedule.channels.isEmpty()) "No channels available" else "No channels match these filters",
                        Modifier.padding(16.dp), style = titleTextStyle)
                }
                LazyColumn(state = listState) {
                    items(channels, key = { it.guide }) { channel ->
                        val listings = remember(schedule, channel.guide, start, stop) {
                            schedule.window(channel.guide, start, stop - start)
                        }
                        Row(Modifier.fillMaxWidth().height(rowHeight)) {
                            val channelSelected = selection == GuideSelection(channel.guide)
                            Column(Modifier.width(channelWidth).fillMaxHeight()
                                .background(if (channelSelected || playing == channel.guide) MaterialTheme.colorScheme.secondaryContainer
                                    else MaterialTheme.colorScheme.surface)
                                .clickable { onChannel(channel) }.semantics { selected = channelSelected }
                                .padding(horizontal = 8.dp),
                                verticalArrangement = Arrangement.Center) {
                                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                    com.netscooby.rooftoptv.ChannelLogo(channel.icon, Modifier.size(22.dp))
                                    Text(channel.guide, style = titleTextStyle, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                }
                                Text(channel.name, style = timeTextStyle, color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    maxLines = 1, overflow = TextOverflow.Ellipsis)
                            }
                            Box(Modifier.weight(1f).fillMaxHeight().clipToBounds()) {
                                if (listings.isEmpty()) Text("No listings", Modifier.align(Alignment.CenterStart).padding(start = 8.dp),
                                    style = timeTextStyle, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                listings.forEach { program ->
                                    val x = offset(maxOf(program.start.toDouble(), left))
                                    val edge = offset(minOf(program.end.toDouble(), left + span))
                                    val width = (edge - x).coerceAtMost(trackWidth - x).coerceAtLeast(0.dp)
                                    if (width > 0.dp) key(program.key) {
                                        val identity = GuideSelection(channel.guide, program.key)
                                        ProgramCell(program, now in program.start until program.end, schedule.recordings[identity],
                                            selection == identity,
                                            Modifier.offset(x = x).width(width).fillMaxHeight()
                                                .padding(start = 1.dp, bottom = 1.dp)) { onProgram(channel, program) }
                                    }
                                }
                            }
                        }
                        HorizontalDivider(color = line)
                    }
                }
            }
        }
    }
}

@Composable
private fun ProgramCell(program: Program, airing: Boolean, recording: RecordingStatus?, chosen: Boolean, modifier: Modifier,
                        onClick: () -> Unit) {
    val colors = MaterialTheme.colorScheme
    val background = when {
        chosen -> Color(0xff2f5278)
        airing -> colors.secondaryContainer
        else -> colors.surfaceVariant
    }
    Column(modifier.background(background).clickable(onClick = onClick)
        .semantics {
            selected = chosen
            if (recording != null) stateDescription = recording.label
        }
        .padding(horizontal = 5.dp), verticalArrangement = Arrangement.Center) {
        Text(program.title, style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Row(verticalAlignment = Alignment.CenterVertically) {
            if (recording != null) Box(Modifier.padding(end = 4.dp).size(6.dp).background(
                if (recording == RecordingStatus.RECORDING) Color(0xffffa099) else colors.primary,
                shape = MaterialTheme.shapes.extraLarge))
            Text(timeOf(program.start), style = MaterialTheme.typography.labelMedium,
                color = colors.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}
