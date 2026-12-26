package com.netscooby.rooftoptv.phone

import com.netscooby.rooftoptv.exportStatus
import com.netscooby.rooftoptv.commercialStatus
import com.netscooby.rooftoptv.readiness

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.lazy.LazyListState
import com.netscooby.rooftoptv.guide.recordingEntries
import com.netscooby.rooftoptv.guide.recordingGroups
import com.netscooby.rooftoptv.guide.recordingTitleKey
import com.netscooby.rooftoptv.guide.isGrouped
import com.netscooby.rooftoptv.guide.toggleRecordings
import com.netscooby.rooftoptv.guide.recordingScrollSaver
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.netscooby.rooftoptv.Controller
import com.netscooby.rooftoptv.DvrItem
import com.netscooby.rooftoptv.guide.RecordingFilter
import com.netscooby.rooftoptv.guide.hasResume
import com.netscooby.rooftoptv.guide.metadata
import kotlinx.coroutines.delay

internal enum class PhonePage(val label: String) {
    RECORDINGS("Recordings"), SERIES("Series"), STATUS("Status"), SETTINGS("Settings")
}

@Composable
internal fun PhonePageHeader(page: PhonePage, menu: PhoneMenuActions, onRefresh: (() -> Unit)? = null) {
    Row(Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.surface), verticalAlignment = Alignment.CenterVertically) {
        PhoneMenu(menu)
        Text(page.label, Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
        if (onRefresh != null) TextButton(onRefresh) { Text("Refresh") }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun PhoneDvr(c: Controller, page: PhonePage, menu: PhoneMenuActions, onPlay: (DvrItem, Boolean, Boolean) -> Unit) {
    var filter by rememberSaveable { mutableStateOf(if (page == PhonePage.SERIES) RecordingFilter.SERIES else RecordingFilter.ALL) }
    val seriesPage = filter == RecordingFilter.SERIES
    var selectedId by rememberSaveable { mutableStateOf<String?>(null) }
    var highlightedId by rememberSaveable { mutableStateOf<String?>(null) }
    var returnRequest by rememberSaveable { mutableIntStateOf(c.recordingLibraryReturn) }
    var confirmStatus by rememberSaveable { mutableStateOf<String?>(null) }
    var confirmSeriesDelete by rememberSaveable { mutableStateOf(false) }
    var createSeries by rememberSaveable { mutableStateOf(false) }
    var group by rememberSaveable { mutableStateOf<String?>(null) }
    var selecting by rememberSaveable { mutableStateOf(false) }
    var checked by remember { mutableStateOf<Set<String>>(emptySet()) }
    var confirmation by remember { mutableStateOf<List<String>?>(null) }
    val scrolls = rememberSaveable(saver = recordingScrollSaver) { mutableMapOf<String, LazyListState>() }
    val scroll = scrolls.getOrPut(filter.name + ":" + (group?.let { "group:$it" } ?: "titles")) { LazyListState() }
    val library = c.dvr
    val visibleRecordings = remember(library, filter) {
        recordingEntries(library?.items.orEmpty(), filter)
    }
    val titleList = filter.isGrouped() && group == null
    val displayed = if (titleList) recordingGroups(visibleRecordings) else
        visibleRecordings.filter { group == null || recordingTitleKey(it.title) == group }
    BackHandler(enabled = selectedId == null && (selecting || group != null)) {
        if (selecting) { selecting = false; checked = emptySet() } else group = null
    }

    LaunchedEffect(c, c.foreground) {
        if (!c.foreground) return@LaunchedEffect
        c.refreshDvr(force = true)
        while (true) {
            delay(15_000)
            c.refreshDvr()
        }
    }
    LaunchedEffect(c.recordingLibraryReturn) {
        if (returnRequest != c.recordingLibraryReturn) {
            selectedId = null
            returnRequest = c.recordingLibraryReturn
        }
    }
    LaunchedEffect(library, selectedId, seriesPage) {
        val id = selectedId ?: return@LaunchedEffect
        if (library != null && (if (seriesPage) library.series.none { it.id == id } else library.items.none { it.id == id })) {
            selectedId = null
        }
    }

    fun closeDetail() {
        selectedId = null
        confirmStatus = null
        confirmSeriesDelete = false
        c.clearDvrActionError()
    }

    Column(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background)) {
        PhonePageHeader(PhonePage.RECORDINGS, menu)
        if (c.dvrError.isNotBlank()) Text(c.dvrError, Modifier.padding(horizontal = 16.dp, vertical = 4.dp),
            color = MaterialTheme.colorScheme.error)
        library?.problem?.takeIf(String::isNotBlank)?.let {
            Text(it, Modifier.padding(horizontal = 16.dp, vertical = 4.dp), color = MaterialTheme.colorScheme.error)
        }
        FlowRow(Modifier.padding(horizontal = 12.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            RecordingFilter.entries.forEach { category ->
                FilterChip(filter == category, { filter = category; selectedId = null; group = null; selecting = false; checked = emptySet() }, label = { Text(category.label) })
            }
            TextButton(menu.guide) { Text("Back to Guide") }
        }
        FlowRow {
            if (group != null) TextButton({ group = null }) { Text("Back to titles") }
            if (filter == RecordingFilter.COMPLETE) {
                TextButton({ selecting = !selecting; checked = emptySet() }) { Text(if (selecting) "Done selecting" else "Select") }
                if (selecting) {
                    if (group != null) TextButton({ checked = toggleRecordings(checked, displayed.map { it.id }) }) { Text("Select all in group") }
                    TextButton({ confirmation = visibleRecordings.filter { it.id in checked }.map { it.id }.toList() },
                        enabled = checked.isNotEmpty() && !c.dvrActionPending) { Text("Delete selected (${checked.size})") }
                }
            }
        }
        DvrActionError(c)
        PhoneNotice(c.toast)
        if (seriesPage) {
            TextButton(onClick = { c.clearDvrActionError(); createSeries = true }, enabled = !c.dvrActionPending) {
                Text("Create series")
            }
        }
        LazyColumn(state = scroll, contentPadding = PaddingValues(bottom = 12.dp)) {
            if (seriesPage) {
                items(library?.series.orEmpty().sortedBy { it.title }, key = { it.id }) { rule ->
                    ListItem(headlineContent = { Text(rule.title.ifBlank { rule.kwText }) },
                        supportingContent = { Text("${if (rule.enabled) "Enabled" else "Paused"} · ${rule.upcoming} scheduled") },
                        modifier = Modifier.clickable { c.clearDvrActionError(); selectedId = rule.id })
                    HorizontalDivider()
                }
            } else {
                items(displayed, key = { it.id }) { item ->
                    val members = if (titleList) visibleRecordings.filter { recordingTitleKey(it.title) == item.id }.map { it.id } else listOf(item.id)
                    fun activate() {
                        when {
                            selecting -> checked = toggleRecordings(checked, members)
                            titleList -> group = item.id
                            else -> { c.clearDvrActionError(); highlightedId = item.id; selectedId = item.id }
                        }
                    }
                    ListItem(headlineContent = { Text(if (titleList || filter == RecordingFilter.ISSUES) item.title else item.sub.ifBlank { item.title }) },
                        leadingContent = if (selecting) { { Checkbox(members.all { it in checked }, { activate() }) } } else null,
                        trailingContent = if (titleList && selecting) { { TextButton({ group = item.id }) { Text("Open") } } } else null,
                        supportingContent = {
                        Column {
                            if (filter == RecordingFilter.ISSUES && item.sub.isNotBlank()) Text(item.sub)
                            if (!titleList && item.readiness().isNotBlank()) Text(item.readiness())
                            if (!titleList) Text(metadata(item))
                            if (!titleList && item.note.isNotBlank()) Text(item.note, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }, colors = ListItemDefaults.colors(containerColor = if (highlightedId == item.id)
                        MaterialTheme.colorScheme.surfaceVariant else MaterialTheme.colorScheme.surface),
                        modifier = Modifier.semantics { selected = if (selecting) members.all { it in checked } else highlightedId == item.id }.clickable { activate() })
                    HorizontalDivider()
                }
            }
            if ((if (seriesPage) library?.series.isNullOrEmpty() else visibleRecordings.isEmpty()) && c.dvrError.isBlank()) {
                item {
                    Text(if (c.dvrLoading) "Loading…" else if (seriesPage) "No series rules" else "No recordings",
                        Modifier.padding(16.dp))
                }
            }
        }
    }

    confirmation?.let { frozen ->
        PhoneDvrDialog("Delete ${frozen.size} recordings?", { confirmation = null }) {
            Text("These recordings and their files will be deleted.")
            TextButton({ confirmation = null }) { Text("Keep recordings") }
            Button({ confirmation = null; c.deleteCompletedRecordings(frozen) { checked = emptySet(); selecting = false } },
                enabled = !c.dvrActionPending) { Text("Delete") }
        }
    }
    if (createSeries) PhoneSchedule(c, seriesOnly = true, onClose = { createSeries = false })
    if (seriesPage) library?.series?.firstOrNull { it.id == selectedId }?.let { rule ->
        val episodes = library.items.filter { it.rule == rule.id && it.status == "scheduled" }.sortedBy { it.start }
        PhoneDvrDialog(rule.title.ifBlank { rule.kwText }, ::closeDetail) {
            Text("${if (rule.enabled) "Enabled" else "Paused"} · ${rule.upcoming} scheduled · ${rule.recorded} recorded")
            Text(listOf(if (rule.newOnly) "New episodes only" else "All airings",
                rule.guide.ifBlank { "Any channel" }, "${rule.post} min extra").joinToString(" · "))
            if (rule.title.isNotBlank() && rule.kwText.isNotBlank()) Text(rule.kwText)
            if (episodes.isNotEmpty()) {
                Text("Scheduled episodes", style = MaterialTheme.typography.titleSmall)
                episodes.forEach { episode -> Text("${episode.title} · ${metadata(episode)}") }
            }
            DvrActionError(c)
            if (confirmSeriesDelete) {
                Text("Delete this series rule? Existing recordings will remain.")
                TextButton({ confirmSeriesDelete = false }) { Text("Keep series") }
                Button({
                    confirmSeriesDelete = false
                    c.changeUnifiedSeries(rule.id, rule.enabled, delete = true)
                }, enabled = !c.dvrActionPending) { Text("Delete series") }
            } else {
                TextButton({ c.changeUnifiedSeries(rule.id, rule.enabled) }, enabled = !c.dvrActionPending) {
                    Text(if (rule.enabled) "Pause series" else "Enable series")
                }
                TextButton({ confirmSeriesDelete = true }, enabled = !c.dvrActionPending) { Text("Delete series…") }
                TextButton(::closeDetail) { Text("Close") }
            }
        }
    } else library?.items?.firstOrNull { it.id == selectedId }?.let { item ->
        val action = recordingAction(item.status)
        fun play(resume: Boolean = false, live: Boolean = false) {
            closeDetail()
            onPlay(item, resume, live)
        }
        PhoneDvrDialog(item.title, ::closeDetail) {
            Text(metadata(item))
            if (item.sub.isNotBlank()) Text(item.sub)
            if (item.desc.isNotBlank()) Text(item.desc)
            if (item.note.isNotBlank()) Text(item.note)
            if (item.status == "done") { Text(item.exportStatus()); Text(item.commercialStatus()) }
            PhoneNotice(c.toast)
            DvrActionError(c)
            val expected = confirmStatus
            if (expected != null) {
                Text(recordingQuestion(expected))
                TextButton({ confirmStatus = null }) { Text("Keep recording") }
                Button({
                    confirmStatus = null
                    c.changeUnifiedRecording(item.id, expected, ::closeDetail)
                }, enabled = !c.dvrActionPending) { Text(recordingAction(expected)) }
            } else {
                if (item.status == "done" && item.url.isNotBlank()) {
                    if (hasResume(item)) Button({ play(resume = true) }, enabled = !c.dvrActionPending) { Text("Resume") }
                    Button({ play() }, enabled = !c.dvrActionPending) {
                        Text(if (hasResume(item)) "Play From Beginning" else "Play")
                    }
                }
                if (item.status == "recording" && item.url.isNotBlank() && item.bytes > 0) {
                    Button({ play() }, enabled = !c.dvrActionPending) { Text("Watch From Start") }
                    TextButton({ play(live = true) }, enabled = !c.dvrActionPending) { Text("Watch Live") }
                }
                if (item.status == "done") TextButton({ closeDetail(); c.exportDialog(item) }) {
                    Text(if (item.export?.state == "ready") "Download…" else if (item.export?.state in listOf("queued", "running")) "Export progress…" else "Export to MP4…")
                }
                if (!item.cancelRequested && (filter == RecordingFilter.COMPLETE || filter == RecordingFilter.ISSUES || item.status in listOf("done", "recording", "scheduled"))) TextButton({ confirmStatus = item.status }, enabled = !c.dvrActionPending) { Text("$action…") }
                TextButton(::closeDetail) { Text("Close") }
            }
        }
    }
}

internal fun recordingAction(status: String): String = when (status) {
    "recording" -> "Stop Recording"
    "scheduled" -> "Cancel Scheduled Recording"
    else -> "Delete Recording"
}

internal fun recordingQuestion(status: String): String = when (status) {
    "recording" -> "Stop the recording now? The server will finalize available media."
    "scheduled" -> "Cancel this scheduled recording?"
    else -> "Delete this recording and its media?"
}

@Composable
internal fun PhoneNotice(message: String) {
    if (message.isNotBlank()) Text(message, Modifier.semantics { liveRegion = LiveRegionMode.Polite })
}

@Composable
internal fun DvrActionError(c: Controller) {
    if (c.dvrActionError.isNotBlank()) Text(c.dvrActionError, color = MaterialTheme.colorScheme.error)
}

@Composable
internal fun PhoneDvrDialog(
    title: String, onClose: () -> Unit, keyboardAware: Boolean = false, body: @Composable ColumnScope.() -> Unit,
) {
    Dialog(onDismissRequest = onClose, properties = DialogProperties(decorFitsSystemWindows = !keyboardAware)) {
        val viewport = if (keyboardAware) Modifier.safeDrawingPadding().imePadding() else Modifier
        Box(viewport) {
            Surface(shape = MaterialTheme.shapes.large) {
                Column(Modifier.fillMaxWidth().heightIn(max = 620.dp).verticalScroll(rememberScrollState()).padding(18.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(title, style = MaterialTheme.typography.titleLarge)
                    body()
                }
            }
        }
    }
}
