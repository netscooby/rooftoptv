package com.netscooby.rooftoptv.phone

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Image
import androidx.compose.ui.res.painterResource
import com.netscooby.rooftoptv.R
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.zIndex
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import com.netscooby.rooftoptv.Channel
import com.netscooby.rooftoptv.Controller
import com.netscooby.rooftoptv.Layer
import com.netscooby.rooftoptv.PlayMode
import com.netscooby.rooftoptv.PersistentVideo
import com.netscooby.rooftoptv.Program
import com.netscooby.rooftoptv.Screen
import com.netscooby.rooftoptv.guide.GuideFilter
import com.netscooby.rooftoptv.guide.GuideSchedule
import com.netscooby.rooftoptv.guide.GuideSelection
import com.netscooby.rooftoptv.guide.RecordingStatus
import com.netscooby.rooftoptv.guide.key
import com.netscooby.rooftoptv.guide.rememberLiveGuide
import com.netscooby.rooftoptv.guide.searchSubmittedGuide
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import kotlinx.coroutines.launch
import kotlinx.coroutines.Job

private val phoneColors = darkColorScheme(
    background = Color(0xff0e1521), surface = Color(0xff151f2e),
    surfaceVariant = Color(0xff233347), onSurface = Color(0xffeff5ff),
    onSurfaceVariant = Color(0xffbccbe1), primary = Color(0xff8ac4ff),
    onPrimary = Color(0xff083459), secondaryContainer = Color(0xff2a4864),
    onSecondaryContainer = Color(0xffe4f1ff), outline = Color(0xff71849c),
)

private enum class PhoneGuideIntent { LIVE, ADD_TILE, REPLACE_TILE }

@Composable
internal fun PhonePlayback(c: Controller, openLegacy: () -> Unit, onExit: () -> Unit) = MaterialTheme(colorScheme = phoneColors) {
    var menuOpen by remember { mutableStateOf(false) }
    var filtersOpen by remember { mutableStateOf(false) }
    var searchOpen by rememberSaveable { mutableStateOf(false) }
    var pickChannel by rememberSaveable { mutableStateOf(false) }
    var guideIntent by rememberSaveable { mutableStateOf(PhoneGuideIntent.LIVE) }
    var mvGuideTarget by rememberSaveable { mutableStateOf<Int?>(null) }
    var mvGuideZoom by rememberSaveable { mutableStateOf<Int?>(null) }
    var page by rememberSaveable { mutableStateOf<PhonePage?>(null) }
    var scheduleOpen by rememberSaveable { mutableStateOf(false) }
    val pageState = rememberSaveableStateHolder()
    val mvGuideOpen = guideIntent != PhoneGuideIntent.LIVE
    val recordingPlayback = c.playMode == PlayMode.REC
    var previewBounds by remember { mutableStateOf<Rect?>(null) }
    var mvInteraction by remember { mutableIntStateOf(0) }
    val multiview = c.layer == Layer.MULTI
    val mvVisible = multiview && !mvGuideOpen && page == null && c.foreground
    val scroll = rememberLazyListState()
    val timeline = rememberSaveable { mutableStateOf<Double?>(null) }
    val filter = GuideFilter.entries[c.filter]
    var type by rememberSaveable { mutableStateOf<String?>(null) }
    var typeStart by rememberSaveable { mutableLongStateOf(0L) }
    var typeEnd by rememberSaveable { mutableLongStateOf(0L) }
    var detailsOpen by rememberSaveable { mutableStateOf(false) }
    var detailChannel by rememberSaveable { mutableStateOf<String?>(null) }
    var detailStart by rememberSaveable { mutableStateOf<Long?>(null) }
    var detailEnd by rememberSaveable { mutableStateOf<Long?>(null) }
    var detailTitle by rememberSaveable { mutableStateOf<String?>(null) }
    LaunchedEffect(multiview, c.foreground) {
        if (!multiview || !c.foreground) {
            if (mvGuideOpen) {
                detailsOpen = false
                scheduleOpen = false
            }
            guideIntent = PhoneGuideIntent.LIVE
            mvGuideTarget = null
            mvGuideZoom = null
        }
    }
    val schedule = rememberLiveGuide(c)
    var now by remember { mutableLongStateOf(Instant.now().epochSecond) }
    LaunchedEffect(c.foreground) {
        if (!c.foreground) return@LaunchedEffect
        while (true) {
            now = Instant.now().epochSecond
            delay(15_000)
        }
    }
    val channels = remember(schedule, filter, type, typeStart, typeEnd) {
        val base = filter.channels(schedule.channels)
        val code = type
        if (code == null) base else base.filter { channel ->
            schedule.window(channel.guide, typeStart, typeEnd - typeStart).any { it.c == code }
        }
    }
    val channel = schedule.channels.firstOrNull { it.guide == detailChannel }
    val start = detailStart
    val end = detailEnd
    val detail = if (channel != null && start != null && end != null) {
        schedule.window(channel.guide, start, end - start).firstOrNull {
            it.start == start && it.end == end && it.title == detailTitle
        }
    } else null

    LaunchedEffect(scheduleOpen, detail) {
        if (scheduleOpen && detail == null) scheduleOpen = false
    }

    fun revealMultiview() { mvInteraction++ }

    fun closeDetail() {
        detailsOpen = false
        scheduleOpen = false
    }

    fun openPage(destination: PhonePage) {
        closeDetail()
        page = destination
        c.showUnifiedGuide()
        c.clearDvrActionError()
    }

    fun closePage() {
        page = null
        c.dismissDlg()
        if (multiview && !mvGuideOpen) revealMultiview()
    }

    fun openChannel(channel: Channel) {
        detailChannel = channel.guide
        detailStart = null
        detailEnd = null
        detailTitle = null
        detailsOpen = true
    }
    fun openProgram(channel: Channel, program: Program) {
        detailChannel = channel.guide
        detailStart = program.start
        detailEnd = program.end
        detailTitle = program.title
        detailsOpen = true
    }

    fun openMultiviewGuide(tileId: Int?) {
        if (mvGuideOpen) return
        if (tileId != null && c.mvWins.none { it.id == tileId }) return
        if (tileId == null && c.mvWins.size >= c.maxTiles) return
        guideIntent = if (tileId == null) PhoneGuideIntent.ADD_TILE else PhoneGuideIntent.REPLACE_TILE
        mvGuideTarget = tileId
        mvGuideZoom = c.mvFullId
        c.mvFullId = null
    }

    fun showMultiviewGuide(tileId: Int?) = openMultiviewGuide(tileId ?: c.mvWins.getOrNull(c.mvSel)?.id)

    fun returnToMultiview() {
        c.mvFullId = mvGuideZoom?.takeIf { id -> c.mvWins.any { it.id == id } }
        guideIntent = PhoneGuideIntent.LIVE
        mvGuideTarget = null
        mvGuideZoom = null
        revealMultiview()
    }

    fun showGuide() {
        closePage()
        if (multiview) showMultiviewGuide(null) else c.showUnifiedGuide()
    }

    fun assignFromGuide(channel: String) {
        val target = when (guideIntent) {
            PhoneGuideIntent.ADD_TILE -> null
            PhoneGuideIntent.REPLACE_TILE -> mvGuideTarget ?: return
            PhoneGuideIntent.LIVE -> return
        }
        if (!c.assignMultiviewChannel(target, channel)) return
        if (target != null) c.selectUnifiedTile(c.mvWins.indexOfFirst { it.id == target })
        closeDetail()
        returnToMultiview()
    }

    fun stopMultiviewIfOpen() {
        if (multiview) c.stopUnifiedMultiview()
    }

    fun watch(channel: String) {
        pickChannel = false
        closeDetail()
        if (mvGuideOpen) assignFromGuide(channel) else c.watchFromGuide(channel)
    }

    LaunchedEffect(page, c.fullscreen, c.current) {
        if (page != null || c.fullscreen || c.current == null) c.videoRect = null
    }

    val menu = PhoneMenuActions(
        expanded = menuOpen,
        setExpanded = { menuOpen = it; if (mvVisible) revealMultiview() },
        inPlayback = c.fullscreen,
        hasChannel = c.current != null || c.mvWins.any { it.owner != null } || recordingPlayback,
        resume = {
            closePage(); closeDetail()
            if (multiview) returnToMultiview() else c.showPhoneLive()
        },
        multiviewOpen = multiview,
        multiviewVisible = mvVisible,
        filter = { showGuide(); filtersOpen = true },
        guide = ::showGuide,
        live = { closePage(); if (c.current == null) pickChannel = true else c.showPhoneLive() },
        multiview = {
            closePage()
            c.enterUnifiedMultiview()
            if (mvGuideOpen) returnToMultiview() else revealMultiview()
        },
        exitMultiview = { closePage(); c.exitUnifiedMultiview() },
        search = { showGuide(); searchOpen = true },
        refresh = { showGuide(); c.refreshUnifiedGuide(); c.refreshDvr() },
        recordings = { openPage(PhonePage.RECORDINGS) },
        series = { openPage(PhonePage.SERIES) },
        status = { openPage(PhonePage.STATUS) },
        settings = { openPage(PhonePage.SETTINGS) },
        stop = c::stopFromGuide,
        legacy = { stopMultiviewIfOpen(); openLegacy() },
        exit = { stopMultiviewIfOpen(); onExit() },
    )

    BackHandler(enabled = multiview && mvGuideOpen && page == null && c.dlg == null, onBack = ::returnToMultiview)
    BackHandler(enabled = page != null && !recordingPlayback && c.dlg == null, onBack = ::closePage)
    BackHandler(enabled = c.fullscreen && c.dlg == null) {
        when {
            c.barVisible -> c.hideUnifiedControls()
            recordingPlayback -> c.stopFromGuide()
            else -> c.showUnifiedGuide()
        }
    }

    Surface(Modifier.fillMaxSize(), color = Color.Black, contentColor = phoneColors.onSurface) {
        Box(Modifier.fillMaxSize()) {
            // Keep the same surface and playback owner mounted when the guide covers the picture.
            if (multiview) {
                PhoneMultiview(c, menu, mvVisible, mvInteraction, ::revealMultiview, ::showMultiviewGuide,
                    onAddChannel = { openMultiviewGuide(null) }, previewBounds = previewBounds.takeIf { mvGuideOpen && page == null })
            } else PersistentVideo(c, unified = true, modifier = Modifier.zIndex(if (!c.fullscreen && c.videoRect != null && page == null) 1f else 0f)
                .semantics { if (!c.fullscreen && c.videoRect != null && page == null) contentDescription = "Playback preview" })
            val destination = page
            if (recordingPlayback) {
                PhoneRecordingPlayer(c, onBack = c::stopFromGuide)
            } else if (destination != null) {
                pageState.SaveableStateProvider(destination.name) {
                    when (destination) {
                        PhonePage.RECORDINGS, PhonePage.SERIES -> PhoneDvr(c, destination, menu) { item, resume, live ->
                            if (multiview && c.mvWins.isEmpty()) c.stopUnifiedMultiview()
                            c.playUnifiedRecording(item.id, resume, live)
                        }
                        PhonePage.STATUS -> PhoneStatus(c, menu)
                        PhonePage.SETTINGS -> PhoneSettings(c, menu)
                    }
                }
            } else if (c.fullscreen) {
                PhonePlayer(c, menu, onGuide = ::showGuide)
            } else if (!multiview || mvGuideOpen) {
                Column(Modifier.fillMaxSize().background(phoneColors.background)) {
                    Row(Modifier.fillMaxWidth().background(phoneColors.surface), verticalAlignment = Alignment.CenterVertically) {
                        PhoneMenu(menu)
                        PhoneWordmark()
                    }
                    if (c.current != null || c.mvWins.any { it.owner != null }) {
                        val previewHeight = minOf(180.dp, LocalConfiguration.current.screenHeightDp.dp * 0.25f)
                        Box(Modifier.fillMaxWidth().height(previewHeight), contentAlignment = Alignment.Center) {
                            Box(Modifier.fillMaxHeight().aspectRatio(16f / 9f).semantics {
                                contentDescription = "Playback preview"
                            }.onGloballyPositioned {
                                previewBounds = it.boundsInRoot()
                                if (!multiview) c.videoRect = it.boundsInRoot()
                            })
                        }
                    }
                    PhoneGuideGrid(schedule, channels, now, timeline, filter, type, { next, code, first, last ->
                        if (code != null && code != type) {
                            typeStart = first
                            typeEnd = last
                        }
                        c.setGuideChannelFilter(next)
                        type = code
                    }, c.guideStatus, if (mvGuideOpen) c.mvWins.firstOrNull { it.id == mvGuideTarget }?.guide else c.current,
                        channel?.let { GuideSelection(it.guide, detail?.key) }, scroll, c::refreshUnifiedGuide,
                        onChannel = { if (mvGuideOpen) assignFromGuide(it.guide) else openChannel(it) },
                        onProgram = ::openProgram, modifier = Modifier.weight(1f),
                        openFilters = filtersOpen, onFiltersDismissed = { filtersOpen = false })
                }
            }
            if (searchOpen) PhoneGuideSearch(schedule, now, { searchOpen = false }) { selected, program ->
                searchOpen = false
                openProgram(selected, program)
            }
            if (pickChannel) ChannelPicker(schedule.channels, c.current, { pickChannel = false }, ::watch)
            if (!mvVisible && c.toast.isNotBlank()) {
                Surface(Modifier.align(Alignment.BottomCenter).padding(12.dp), shape = MaterialTheme.shapes.medium) {
                    Text(c.toast, Modifier.padding(horizontal = 12.dp, vertical = 8.dp))
                }
            }
            if (detailsOpen && channel != null && page == null && !c.fullscreen && !mvVisible && !scheduleOpen) {
                val recording = detail?.let { schedule.recordings[GuideSelection(channel.guide, it.key)] }
                val record = detail?.takeIf { it.end > now || recording != null }?.let {
                    { c.clearDvrActionError(); scheduleOpen = true }
                }
                ProgramDetails(channel, detail, detailStart != null, now, recording, c.toast,
                    ::closeDetail, { watch(channel.guide) }, record)
            }
            if (scheduleOpen && page == null && channel != null && detail != null && !c.fullscreen && !mvVisible) {
                PhoneSchedule(c, channel, detail, onClose = { scheduleOpen = false })
            }
            c.dlg?.let { dialog ->
                if (dialog.notices) com.netscooby.rooftoptv.ThirdPartyNoticesView { c.tapDlg(0) }
                else Dialog(onDismissRequest = c::dismissDlg) {
                    Surface(shape = MaterialTheme.shapes.large) {
                        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp)) {
                            Text(dialog.title, style = MaterialTheme.typography.titleLarge)
                            if (dialog.body.isNotBlank()) Text(dialog.body)
                            dialog.options.forEachIndexed { index, label ->
                                DropdownMenuItem(text = { Text(label) }, onClick = { c.tapDlg(index) })
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun PhoneGuideSearch(schedule: GuideSchedule, now: Long, onClose: () -> Unit, onSelect: (Channel, Program) -> Unit) {
    var query by rememberSaveable { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    val keyboard = LocalSoftwareKeyboardController.current
    var searchJob by remember { mutableStateOf<Job?>(null) }
    var submitted by remember { mutableStateOf<String?>(null) }
    var results by remember { mutableStateOf<List<Pair<Channel, Program>>>(emptyList()) }
    fun submit() {
        val fullQuery = query
        searchJob?.cancel()
        keyboard?.hide()
        searchJob = scope.launch {
            results = withContext(Dispatchers.Default) { searchSubmittedGuide(schedule, schedule.channels, fullQuery, now) }
            submitted = fullQuery
        }
    }
    Dialog(onDismissRequest = onClose) {
        Surface(shape = MaterialTheme.shapes.large, color = phoneColors.surface) {
            Column(Modifier.fillMaxWidth().heightIn(max = 500.dp).padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Search guide", style = MaterialTheme.typography.titleLarge)
                OutlinedTextField(query, { query = it }, Modifier.fillMaxWidth(), singleLine = true,
                    label = { Text("Program, episode or description") },
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                    keyboardActions = KeyboardActions(onSearch = { submit() }))
                Button(onClick = ::submit) { Text("Search") }
                submitted?.takeIf(String::isNotBlank)?.let { Text("Results for \"$it\"", style = MaterialTheme.typography.labelMedium) }
                LazyColumn(Modifier.weight(1f, fill = false)) {
                    items(results, key = { (channel, program) -> "${channel.guide}|${program.start}|${program.end}|${program.title}" }) { (channel, program) ->
                        ListItem(headlineContent = { Text(program.title, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                            supportingContent = { Text("${channel.guide} · ${dayAndTime(program.start)}") },
                            modifier = Modifier.clickable { onSelect(channel, program) })
                    }
                }
                if (submitted != null && results.isEmpty()) Text("No matching programs")
                TextButton(onClose, Modifier.align(Alignment.End)) { Text("Close") }
            }
        }
    }
}

@Composable
private fun ProgramDetails(channel: Channel, program: Program?, wasListing: Boolean, now: Long,
                           recording: RecordingStatus?, notice: String, onClose: () -> Unit, onWatch: () -> Unit,
                           onRecord: (() -> Unit)?) {
    val canWatch = if (program != null) now in program.start until program.end else !wasListing
    Dialog(onDismissRequest = onClose) {
        Surface(shape = MaterialTheme.shapes.large, color = phoneColors.surface) {
            Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(20.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(program?.title ?: "${channel.guide}  ${channel.name}", style = MaterialTheme.typography.headlineSmall)
                if (program != null) {
                    Text("${channel.guide}  ${channel.name}", color = phoneColors.onSurfaceVariant)
                    Text("${dayAndTime(program.start)} – ${timeOf(program.end)}", color = phoneColors.onSurfaceVariant)
                    if (recording != null) Text(recording.label, color = Color(0xffffb3b3))
                    if (program.sub.isNotBlank()) Text(program.sub, style = MaterialTheme.typography.titleSmall)
                    if (program.desc.isNotBlank()) Text(program.desc)
                } else if (wasListing) Text("This listing has changed. Return to the guide for the updated schedule.")
                PhoneNotice(notice)
                if (onRecord != null) TextButton(onRecord, Modifier.align(Alignment.End)) {
                    Text(if (recording == null) "Record" else "Recording options")
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                    TextButton(onClose) { Text("Close") }
                    if (canWatch) Button(onWatch) { Text("Watch Live") }
                }
            }
        }
    }
}

@Composable
internal fun ChannelPicker(channels: List<Channel>, playing: String?, onClose: () -> Unit, onWatch: (String) -> Unit) {
    var query by rememberSaveable { mutableStateOf("") }
    val matching = remember(channels, query) {
        channels.filter { it.guide.contains(query.trim()) || it.name.contains(query.trim(), ignoreCase = true) }
    }
    Dialog(onDismissRequest = onClose) {
        Surface(shape = MaterialTheme.shapes.large, color = phoneColors.surface) {
            Column(Modifier.fillMaxWidth().heightIn(max = 500.dp).padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Choose channel", style = MaterialTheme.typography.titleLarge)
                OutlinedTextField(query, { query = it }, Modifier.fillMaxWidth(), singleLine = true,
                    label = { Text("Channel number or name") })
                LazyColumn(Modifier.weight(1f, fill = false)) {
                    items(matching, key = { it.guide }) { channel ->
                        ListItem(
                            headlineContent = { Text("${channel.guide}  ${channel.name}") },
                            supportingContent = if (channel.guide == playing) ({ Text("Selected for playback") }) else null,
                            modifier = Modifier.clickable { onWatch(channel.guide) },
                        )
                    }
                }
                if (matching.isEmpty()) Text("No matching channels")
                TextButton(onClose, Modifier.align(Alignment.End)) { Text("Close") }
            }
        }
    }
}

@Composable
internal fun PhoneStartup(error: String = "", onRetry: () -> Unit = {}, onSettings: () -> Unit = {}) =
    MaterialTheme(colorScheme = phoneColors) {
        Surface(Modifier.fillMaxSize(), color = phoneColors.background) {
            Column(Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(12.dp, Alignment.CenterVertically),
                horizontalAlignment = Alignment.CenterHorizontally) {
                Image(painterResource(R.drawable.roof_mark), contentDescription = null, modifier = Modifier.size(88.dp))
                Text("Rooftop TV", style = MaterialTheme.typography.headlineLarge)
                Text("Self-hosted live TV and DVR for HDHomeRun", style = MaterialTheme.typography.bodySmall)
                if (error.isBlank()) {
                    CircularProgressIndicator(Modifier.size(24.dp))
                    Text("Loading guide…")
                } else {
                    Text(error)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        TextButton(onSettings) { Text("Sources") }
                        Button(onRetry) { Text("Retry") }
                    }
                }
            }
        }
    }

@Composable
internal fun PhoneConnect(c: Controller) = MaterialTheme(colorScheme = phoneColors) {
    com.netscooby.rooftoptv.SourceSettings(c)
}

private val localTime = DateTimeFormatter.ofLocalizedTime(FormatStyle.SHORT).withZone(ZoneId.systemDefault())
private val localDay = DateTimeFormatter.ofPattern("EEE, MMM d").withZone(ZoneId.systemDefault())
internal fun timeOf(seconds: Long) = localTime.format(Instant.ofEpochSecond(seconds))
internal fun dayAndTime(seconds: Long) = "${localDay.format(Instant.ofEpochSecond(seconds))} · ${timeOf(seconds)}"
