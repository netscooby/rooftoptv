package com.netscooby.rooftoptv.guide

import com.netscooby.rooftoptv.exportStatus
import com.netscooby.rooftoptv.commercialStatus
import com.netscooby.rooftoptv.readiness

import android.view.KeyEvent
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.focusProperties
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import com.netscooby.rooftoptv.Controller
import com.netscooby.rooftoptv.DvrItem
import com.netscooby.rooftoptv.Series
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first

internal enum class RecordingFilter(val label: String) {
    ALL("All"), ACTIVE("Recording"), SCHEDULED("Scheduled"), COMPLETE("Completed"), ISSUES("Issues"), SERIES("Series");

    fun includes(item: DvrItem) = when (this) {
        ALL -> true
        ACTIVE -> item.status == "recording"
        SCHEDULED -> item.status == "scheduled"
        COMPLETE -> item.status == "done" && !item.hasDvrIssue()
        ISSUES -> item.hasDvrIssue()
        SERIES -> false
    }
}

private val background = Color(0xff0e1521)
private val panel = Color(0xff151f2e)
private val muted = Color(0xffa5b6cb)
private val dateTime = DateTimeFormatter.ofLocalizedDateTime(FormatStyle.MEDIUM, FormatStyle.SHORT)
    .withZone(ZoneId.systemDefault())

@Composable
internal fun UnifiedRecordings(c: Controller, visible: Boolean, onClose: () -> Unit) {
    val library = c.dvr
    var filter by rememberSaveable { mutableStateOf(RecordingFilter.ALL) }
    var detailsId by rememberSaveable { mutableStateOf<String?>(null) }
    var returnRequest by remember { mutableStateOf(c.recordingLibraryReturn) }
    var rowWanted by rememberSaveable { mutableStateOf(false) }
    var group by rememberSaveable { mutableStateOf<String?>(null) }
    var selecting by rememberSaveable { mutableStateOf(false) }
    var checked by remember { mutableStateOf<Set<String>>(emptySet()) }
    var confirmation by remember { mutableStateOf<List<String>?>(null) }
    var actionsWanted by remember { mutableStateOf(false) }
    var pendingRows by remember { mutableStateOf(false) }
    val actionTarget = remember { FocusRequester() }
    val selections = remember { mutableStateMapOf<RecordingFilter, String>() }
    val scrollStates = remember { RecordingFilter.entries.associateWith { LazyListState() } }
    val categoryTargets = remember { RecordingFilter.entries.associateWith { FocusRequester() } }
    val rowTarget = remember(filter, group) { FocusRequester() }
    val activeCategory = categoryTargets.getValue(filter)
    val showingSeries = filter == RecordingFilter.SERIES
    val results = remember(library, filter) { recordingEntries(library?.items.orEmpty(), filter) }
    val titleList = filter.isGrouped() && group == null
    val displayed = if (titleList) recordingGroups(results) else
        results.filter { group == null || recordingTitleKey(it.title) == group }
    val series = if (showingSeries) library?.series.orEmpty() else emptyList()
    val ids = if (showingSeries) series.map { it.id } else displayed.map { it.id }
    val groupScrolls = remember { mutableMapOf<String, LazyListState>() }
    val groupSelections = remember { mutableStateMapOf<String, String>() }
    val location = filter.name + ":" + (group?.let { "group:$it" } ?: "titles")
    val scroll = if (group == null) scrollStates.getValue(filter) else groupScrolls.getOrPut(location) { LazyListState() }
    val saved = if (group == null) selections[filter] else groupSelections[location]
    val focusId = saved?.takeIf(ids::contains) ?: ids.firstOrNull()
    val returningToRows = returnRequest != c.recordingLibraryReturn
    val detail = results.firstOrNull { !returningToRows && it.id == detailsId }
    val rule = series.firstOrNull { it.id == detailsId }
    val returning = visible && detail == null && rule == null
    val windowFocused = LocalWindowInfo.current.isWindowFocused
    LaunchedEffect(c.recordingLibraryReturn) {
        if (returningToRows) detailsId = null
        returnRequest = c.recordingLibraryReturn
    }
    LaunchedEffect(visible) {
        if (!visible) return@LaunchedEffect
        while (true) {
            c.refreshDvr()
            delay(15_000)
        }
    }
    val missingSelection = rowWanted && saved != null && saved != focusId
    LaunchedEffect(returning, windowFocused, rowWanted, missingSelection, location, selecting, pendingRows) {
        if (!returning || !windowFocused) return@LaunchedEffect
        if (actionsWanted && !pendingRows) return@LaunchedEffect
        val index = ids.indexOf(focusId)
        if ((rowWanted || pendingRows) && index >= 0) {
            if (scroll.layoutInfo.visibleItemsInfo.none { it.key == focusId }) scroll.scrollToItem(index)
            snapshotFlow { scroll.layoutInfo.visibleItemsInfo.any { it.key == focusId } }.first { it }
            withFrameNanos { }
            rowTarget.requestFocus()
        } else {
            withFrameNanos { }
            activeCategory.requestFocus()
        }
    }
    BackHandler(enabled = returning) {
        when { selecting -> { selecting = false; checked = emptySet(); actionsWanted = false; rowWanted = true; pendingRows = true }
            group != null -> { group = null; rowWanted = true; pendingRows = true }
            else -> onClose() }
    }
    if (!visible) return

    fun openDetails(id: String) {
        if (group == null) selections[filter] = id else groupSelections[location] = id
        rowWanted = true
        pendingRows = true
        c.clearDvrActionError()
        detailsId = id
    }

    Column(Modifier.fillMaxSize().background(background).padding(horizontal = 28.dp, vertical = 22.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text("Recordings", color = Color.White, fontSize = 28.sp)
        Row(Modifier.onPreviewKeyEvent { event ->
            if (event.nativeKeyEvent.keyCode != KeyEvent.KEYCODE_DPAD_DOWN) false
            else {
                if (event.nativeKeyEvent.action == KeyEvent.ACTION_DOWN) {
                    if (filter == RecordingFilter.COMPLETE) { actionsWanted = true; actionTarget.requestFocus() }
                    else if (focusId != null) rowWanted = true
                }
                true
            }
        }, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            RecordingFilter.entries.forEach { entry ->
                GuideButton(entry.label, Modifier.focusRequester(categoryTargets.getValue(entry)),
                    isSelected = filter == entry, onFocused = { actionsWanted = false; rowWanted = false }) {
                    filter = entry; group = null; selecting = false; checked = emptySet(); detailsId = null; pendingRows = false
                }
            }
            GuideButton("Back to Guide", onFocused = { rowWanted = false }, onClick = onClose)
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            if (group != null) GuideButton("Back to titles", onFocused = { actionsWanted = true }) { group = null; actionsWanted = false; rowWanted = true; pendingRows = true }
            if (filter == RecordingFilter.COMPLETE) {
                GuideButton(if (selecting) "Done selecting" else "Select", Modifier.focusRequester(actionTarget)
                    .focusProperties { if (focusId != null) down = rowTarget },
                    onFocused = { actionsWanted = true }) { selecting = !selecting; checked = emptySet() }
                if (selecting) {
                    if (group != null) GuideButton("Select all in group", Modifier.focusProperties { if (focusId != null) down = rowTarget }, onFocused = { actionsWanted = true }) {
                        checked = toggleRecordings(checked, displayed.map { it.id })
                    }
                    GuideButton("Delete selected (${checked.size})", Modifier.focusProperties { if (focusId != null) down = rowTarget }, onFocused = { actionsWanted = true }) {
                        if (!c.dvrActionPending) confirmation = results.filter { it.id in checked }.map { it.id }.takeIf { it.isNotEmpty() }
                    }
                }
            }
        }
        if (c.dvrActionError.isNotBlank()) Text(c.dvrActionError, color = Color.White)
        if (c.toast.isNotBlank()) Text(c.toast, color = muted)
        if (c.dvrError.isNotBlank()) Text("Recordings unavailable: ${c.dvrError}", color = Color.White, fontSize = 16.sp)
        library?.problem?.takeIf { it.isNotBlank() }?.let { Text(it, color = muted, fontSize = 16.sp) }
        if (library == null && c.dvrLoading) {
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                CircularProgressIndicator(Modifier.size(20.dp))
                Text("Loading recordings…", color = Color.White, fontSize = 16.sp)
            }
        } else if (ids.isEmpty() && c.dvrError.isBlank()) {
            Text(if (showingSeries) "No series rules" else "No recordings in this view", color = muted, fontSize = 18.sp)
        }
        key(filter, group) {
            LazyColumn(state = scroll, verticalArrangement = Arrangement.spacedBy(6.dp)) {
                itemsIndexed(ids, key = { _, id -> id }) { index, id ->
                    val label = if (showingSeries) series[index].let {
                        "${it.title}  ·  ${if (it.enabled) "Enabled" else "Paused"}  ·  ${it.upcoming} scheduled"
                    } else displayed[index].let {
                        val members = if (titleList) results.filter { entry -> recordingTitleKey(entry.title) == id }.map { entry -> entry.id } else listOf(id)
                        val mark = if (!selecting) "" else if (members.all { entry -> entry in checked }) "[✓] " else if (members.any { entry -> entry in checked }) "[−] " else "[ ] "
                        val entryTitle = if (filter == RecordingFilter.ISSUES)
                            listOf(it.title, it.sub).filter { part -> part.isNotBlank() }.joinToString(" · ")
                            else it.sub.ifBlank { it.title }
                        mark + if (titleList) it.title else listOf("$entryTitle  ·  ${metadata(it)}", it.readiness()).filter { part -> part.isNotBlank() }.joinToString(" · ")
                    }
                    val target = if (id == focusId) Modifier.focusRequester(rowTarget) else Modifier
                    val up = if (index == 0) Modifier.focusProperties { up = activeCategory } else Modifier
                    GuideButton(label, Modifier.fillMaxWidth().then(target).then(up)
                        .focusProperties { if (filter == RecordingFilter.COMPLETE) right = actionTarget },
                        onFocused = {
                            if (group == null) selections[filter] = id else groupSelections[location] = id
                            actionsWanted = false; rowWanted = true; pendingRows = false
                        }) {
                        when {
                            selecting -> checked = toggleRecordings(checked, if (titleList)
                                results.filter { recordingTitleKey(it.title) == id }.map { it.id } else listOf(id))
                            titleList -> { selections[filter] = id; group = id; rowWanted = true; pendingRows = true }
                            else -> openDetails(id)
                        }
                    }
                    if (titleList && selecting) GuideButton("Open group", onFocused = { actionsWanted = true }) { group = id; actionsWanted = false; rowWanted = true; pendingRows = true }
                }
            }
        }
    }
    confirmation?.let { frozen ->
        Dialog(onDismissRequest = { confirmation = null }) {
            Column(Modifier.background(panel).padding(18.dp)) {
                Text("Delete ${frozen.size} recordings and their files?", color = Color.White)
                DialogChoices(listOf(Choice("Keep recordings") { confirmation = null }, Choice("Delete") {
                    confirmation = null
                    c.deleteCompletedRecordings(frozen) { checked = emptySet(); selecting = false; actionsWanted = false; rowWanted = true }
                }), 0) {}
            }
        }
    }
    if (detail != null) RecordingDetails(c, detail, filter == RecordingFilter.COMPLETE || filter == RecordingFilter.ISSUES) { if (detailsId == detail.id) detailsId = null }
    if (rule != null) SeriesDetails(c, rule) { if (detailsId == rule.id) detailsId = null }
}

@Composable
private fun SeriesDetails(c: Controller, rule: Series, onClose: () -> Unit) {
    var confirming by remember(rule.id) { mutableStateOf(false) }
    val close = { if (confirming) confirming = false else onClose() }
    val episodes = c.dvr?.items.orEmpty().filter { it.rule == rule.id && it.status == "scheduled" }.sortedBy { it.start }
    Dialog(onDismissRequest = close) {
        Column(Modifier.width(480.dp).heightIn(max = 460.dp)
            .background(panel, RoundedCornerShape(12.dp)).padding(18.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(rule.title, color = Color.White, fontSize = 23.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (confirming) {
                Text("Delete this series and its scheduled episodes? Active and completed recordings are kept.",
                    color = Color.White, fontSize = 17.sp)
            } else {
                val episodesSetting = if (rule.newOnly) "New episodes only" else "All airings"
                val channelSetting = if (rule.guide.isBlank()) "Any channel" else "Channel ${rule.guide}"
                val status = if (rule.enabled) "Enabled" else "Paused"
                Text("$status · $episodesSetting · $channelSetting · ${rule.post}m extra",
                    color = muted, fontSize = 16.sp)
                if (rule.kwText.isNotBlank()) Text("Keywords ${rule.kwText}", color = muted, fontSize = 16.sp)
                Text("${rule.upcoming} scheduled · ${rule.recorded} recorded", color = muted, fontSize = 16.sp)
                if (episodes.isNotEmpty()) Column(Modifier.heightIn(max = 120.dp).verticalScroll(rememberScrollState())) {
                    episodes.forEach { episode ->
                        Text(listOf(episode.sub.ifBlank { episode.title }, metadata(episode)).joinToString(" · "),
                            color = Color.White, fontSize = 15.sp)
                    }
                }
                if (c.dvrActionPending) Text("Updating series…", color = muted, fontSize = 16.sp)
                if (c.dvrActionError.isNotBlank()) Text(c.dvrActionError, color = Color.White, fontSize = 16.sp)
            }
            val actions = when {
                confirming -> listOf(Choice("Keep Series", close), Choice("Delete Series") {
                    confirming = false
                    c.changeUnifiedSeries(rule.id, rule.enabled, delete = true)
                })
                c.dvrActionPending -> listOf(Choice("Close", onClose))
                else -> listOf(
                    Choice(if (rule.enabled) "Pause Series" else "Enable Series") { c.changeUnifiedSeries(rule.id, rule.enabled) },
                    Choice("Delete Series") { confirming = true },
                    Choice("Close", onClose),
                )
            }
            key(confirming) { DialogChoices(actions, 0) {} }
        }
    }
}

@Composable
private fun RecordingDetails(c: Controller, item: DvrItem, allowDelete: Boolean, onClose: () -> Unit) {
    fun play(resume: Boolean = false, live: Boolean = false) {
        onClose()
        c.playUnifiedRecording(item.id, resume = resume, live = live)
    }
    var confirmedStatus by remember(item.id) { mutableStateOf<String?>(null) }
    val confirm = confirmedStatus != null
    val actionStatus = confirmedStatus ?: item.status
    val destructive = when (actionStatus) {
        "recording" -> "Stop Recording"
        "scheduled" -> "Cancel Recording"
        else -> "Delete"
    }
    val close = { if (confirm) confirmedStatus = null else onClose() }
    Dialog(onDismissRequest = close) {
        Column(Modifier.width(480.dp).heightIn(max = 460.dp)
            .background(panel, RoundedCornerShape(12.dp)).padding(18.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(item.title, color = Color.White, fontSize = 23.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (confirm) {
                Text(when (actionStatus) {
                    "scheduled" -> "Cancel this scheduled recording?"
                    "recording" -> "Stop the recording now? The server will finalize available media."
                    else -> "Delete this recording and its files?"
                }, color = Color.White, fontSize = 17.sp)
            } else {
                Text(metadata(item), color = muted, fontSize = 16.sp)
                item.sub.takeIf { it.isNotBlank() }?.let { Text(it, color = Color.White, fontSize = 17.sp) }
                if (item.desc.isNotBlank()) Text(item.desc, Modifier.heightIn(max = 72.dp)
                    .verticalScroll(rememberScrollState()), color = Color.White, fontSize = 16.sp)
                if (item.note.isNotBlank()) Text(item.note, color = muted, fontSize = 15.sp)
                if (item.status == "done") {
                    Text(item.exportStatus(), color = muted, fontSize = 15.sp)
                    Text(item.commercialStatus(), color = muted, fontSize = 15.sp)
                }
                if (hasResume(item)) Text("Saved position ${clock(item.pos.toLong())}", color = muted, fontSize = 16.sp)
                if (c.dvrActionPending) Text("Updating recording…", color = Color.White, fontSize = 16.sp)
                if (c.dvrActionError.isNotBlank()) Text(c.dvrActionError, color = Color.White,
                    fontSize = 16.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
            val choices = buildList {
                if (confirm) {
                    add(Choice("Keep Recording", close))
                    if (!c.dvrActionPending) add(Choice(destructive) {
                        confirmedStatus = null
                        c.changeUnifiedRecording(item.id, actionStatus, onClose)
                    })
                } else {
                    if (item.status == "done" && item.url.isNotBlank()) {
                        if (hasResume(item)) {
                            add(Choice("Resume") { play(resume = true) })
                            add(Choice("Play From Beginning") { play() })
                        } else add(Choice("Play") { play() })
                    }
                    if (item.status == "recording" && item.url.isNotBlank() && item.bytes > 0) {
                        add(Choice("Watch From Start") { play() })
                        add(Choice("Watch Live") { play(live = true) })
                    }
                    if (item.status == "done") add(Choice(if (item.export?.state == "ready") "Download…" else if (item.export?.state in listOf("queued", "running")) "Export Progress…" else "Export to MP4…") { onClose(); c.exportDialog(item) })
                    val stopping = item.status == "recording" && item.cancelRequested
                    if (!c.dvrActionPending && !stopping && (allowDelete || item.status in listOf("done", "recording", "scheduled"))) add(Choice(destructive) { confirmedStatus = item.status })
                    add(Choice("Close", onClose))
                }
            }
            key(confirm) { DialogChoices(choices, 0) {} }
        }
    }
}

internal fun hasResume(item: DvrItem) =
    item.status == "done" && item.pos >= 30 && (item.durationSeconds <= 0 || item.pos < item.durationSeconds - 10)

internal fun metadata(item: DvrItem): String {
    val channel = listOf(item.guide, item.name).filter { it.isNotBlank() }.joinToString(" ")
    val start = item.libraryTime()
    val duration = item.durationSeconds.takeIf { it > 0 }
        ?: (item.end - item.start).takeIf { item.status == "scheduled" && it > 0 }
    val status = when (item.status) {
        "recording" -> if (item.cancelRequested) "Stopping" else "Recording"
        "scheduled" -> "Scheduled"
        "done" -> if (item.hasDvrIssue()) "Completed with issues" else "Completed"
        else -> item.status.replaceFirstChar { it.uppercase() }.ifBlank { "Unknown status" }
    }
    return listOfNotNull(status, channel.takeIf { it.isNotBlank() },
        start.takeIf { it > 0 }?.let { dateTime.format(Instant.ofEpochSecond(it)) },
        duration?.let(::clock)).joinToString(" · ")
}

private fun clock(seconds: Long): String {
    val minutes = seconds / 60
    val remainder = (seconds % 60).toString().padStart(2, '0')
    return "$minutes:$remainder"
}
