package com.netscooby.rooftoptv.guide

import android.view.KeyEvent
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.Alignment
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusProperties
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.netscooby.rooftoptv.Program
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle

internal data class Choice(val label: String, val select: () -> Unit)

@Composable
internal fun GuideDialog(
    overlay: GuideOverlay, state: GuideNavigation, zone: ZoneId, unavailable: String,
    onClose: () -> Unit, onOpen: (GuideOverlay) -> Unit, onAction: (GuideAction) -> Unit,
    onLegacy: () -> Unit, onFilter: (GuideFilter) -> Unit, onType: (String?) -> Unit, onDate: (LocalDate) -> Unit,
    live: GuidePlaybackActions?,
    restoredIndex: Int?, onFocusIndex: (Int) -> Unit,
    onSearch: (String, Program) -> Unit,
) {
    val dateFormat = remember { DateTimeFormatter.ofLocalizedDate(FormatStyle.FULL) }
    val dates = remember(overlay, state.schedule, state.filter, zone, state.historyStart) {
        if (overlay == GuideOverlay.DATE) state.schedule.dates(state.rows, zone, state.historyStart) else emptyList()
    }
    val choices = when (overlay) {
        GuideOverlay.MENU ->
            (live?.menuActions.orEmpty().map { (label, run) -> Choice(label) { onClose(); run() } }) + listOf(
            Choice("Search") { onOpen(GuideOverlay.SEARCH) },
            Choice("Guide Filter") { onOpen(GuideOverlay.FILTER) },
            Choice("Recordings") {
                if (live == null) onOpen(GuideOverlay.RECORDINGS)
                else { onClose(); live.openRecordings() }
            },
            Choice("Status") { onClose(); live?.openStatus?.invoke() },
        ) + listOfNotNull(live?.let { Choice("Exit Rooftop TV", it.exit) })
        GuideOverlay.FILTER -> GuideFilter.entries.map { filter ->
            Choice(filter.label + if (state.filter == filter) "  ✓" else "") { onFilter(filter) }
        } + Choice("Type") { onOpen(GuideOverlay.TYPE) }
        GuideOverlay.TYPE -> listOf(Choice("All Types") { onType(null) }) +
            com.netscooby.rooftoptv.GUIDE_TYPES.map { (code, label) -> Choice(label) { onType(code) } }
        GuideOverlay.PROGRAM -> state.actions.map { action -> Choice(state.actionLabel(action)) { onAction(action) } }
        GuideOverlay.DATE -> dates.map { date -> Choice(dateFormat.format(date)) { onDate(date) } }
        GuideOverlay.LEGACY -> listOf(Choice("Show Old UI", onLegacy))
        GuideOverlay.SETTINGS -> if (live == null) emptyList() else listOf(
            Choice("Show Guide" + if (!live.autoplay) "  ✓" else "") { live.setAutoplay(false) },
            Choice("Play Last Channel" + if (live.autoplay) "  ✓" else "") { live.setAutoplay(true) },
            Choice("Sources") { onClose(); onClose(); live.changeServer() },
        )
        else -> emptyList()
    }
    val title = when (overlay) {
        GuideOverlay.MENU -> "Menu"
        GuideOverlay.FILTER -> "Guide Filter"
        GuideOverlay.TYPE -> "Type"
        GuideOverlay.PROGRAM -> state.program?.title ?: state.selectedChannel?.name.orEmpty()
        GuideOverlay.DATE -> "Go to date"
        GuideOverlay.SEARCH -> "Search"
        GuideOverlay.RECORDINGS -> "Recordings"
        GuideOverlay.SETTINGS -> "Settings"
        GuideOverlay.UNAVAILABLE -> unavailable
        GuideOverlay.LEGACY -> "Show Old UI?"
    }
    val description = when (overlay) {
        GuideOverlay.PROGRAM -> state.program?.desc
        GuideOverlay.DATE -> if (dates.isEmpty()) "No dates are available for this filter." else null
        GuideOverlay.RECORDINGS -> "This destination is a placeholder in the fixture guide."
        GuideOverlay.SETTINGS -> if (live == null) "This destination is a placeholder in the fixture guide." else "On startup"
        GuideOverlay.UNAVAILABLE -> "This action is unavailable in the fixture guide."
        GuideOverlay.LEGACY -> if (live == null)
            "The existing UI connects to your saved server. Relaunch to return to the fixture guide."
        else "Open the existing interface for recording schedules, series rules and exports. Relaunch to return to the unified guide."
        else -> null
    }
    val activeDate = Instant.ofEpochSecond(state.origin).atZone(zone).toLocalDate()
    val start = if (dates.isEmpty()) 0 else dates.indexOfFirst { it >= activeDate }.let { if (it < 0) dates.lastIndex else it }
    val side = overlay == GuideOverlay.MENU
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = !side)) {
        val content: @Composable () -> Unit = {
            Column((if (side) Modifier.width(300.dp).fillMaxHeight() else Modifier.width(470.dp).heightIn(max = 410.dp))
                .background(MaterialTheme.colorScheme.surface, RoundedCornerShape(10.dp)).padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(9.dp)) {
                Text(title, color = MaterialTheme.colorScheme.onSurface, fontWeight = FontWeight.Bold, fontSize = 22.sp)
                description?.takeIf { it.isNotBlank() }?.let {
                    Text(it, color = MaterialTheme.colorScheme.onSurface, fontSize = 14.sp, maxLines = 4)
                }
                key(overlay) {
                    if (overlay == GuideOverlay.SEARCH) GuideSearch(state, onSearch, onClose)
                    else DialogChoices(if (side) choices else choices + Choice("Close", onClose), restoredIndex ?: start, onFocusIndex = onFocusIndex)
                }
            }
        }
        if (side) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.CenterStart) {
                Box(Modifier.matchParentSize().focusProperties { canFocus = false }.clickable(
                    interactionSource = remember { MutableInteractionSource() }, indication = null,
                    onClickLabel = "Close menu", onClick = onClose))
                content()
            }
        } else content()
    }
}

@Composable
internal fun DialogChoices(choices: List<Choice>, restore: Int, compact: Boolean = false,
    listState: LazyListState? = null, onFocusIndex: (Int) -> Unit) {
    val initial = remember { restore.coerceIn(0, choices.lastIndex) }
    val focus = remember { FocusRequester() }
    val list = rememberLazyListState(initialFirstVisibleItemIndex = initial)
    LazyColumn(state = listState ?: list, verticalArrangement = Arrangement.spacedBy(5.dp)) {
        itemsIndexed(choices) { index, choice ->
            GuideButton(choice.label, Modifier.fillMaxWidth().then(
                if (index == initial) Modifier.focusRequester(focus) else Modifier),
                compact = compact, onFocused = { onFocusIndex(index) }, onClick = choice.select)
        }
    }
    LaunchedEffect(focus) { focus.requestFocus() }
}

@Composable
private fun GuideSearch(state: GuideNavigation, onSearch: (String, Program) -> Unit, onClose: () -> Unit) {
    val focus = remember { FocusRequester() }
    val keyboard = LocalSoftwareKeyboardController.current
    var query by remember { mutableStateOf("") }
    val searchFocus = remember { FocusRequester() }
    var submitted by remember { mutableStateOf<String?>(null) }
    var results by remember { mutableStateOf<List<Pair<com.netscooby.rooftoptv.Channel, Program>>>(emptyList()) }
    fun submit() {
        val fullQuery = query
        results = searchSubmittedGuide(state.schedule, state.rows, fullQuery, state.now)
        submitted = fullQuery
        keyboard?.hide()
        searchFocus.requestFocus()
    }
    OutlinedTextField(value = query, onValueChange = { query = it }, label = { Text("Find a program") },
        modifier = Modifier.fillMaxWidth().focusRequester(focus).focusProperties { down = searchFocus }
            .onPreviewKeyEvent { event ->
                if (event.nativeKeyEvent.keyCode != KeyEvent.KEYCODE_DPAD_DOWN) false
                else {
                    if (event.nativeKeyEvent.action == KeyEvent.ACTION_DOWN) { keyboard?.hide(); searchFocus.requestFocus() }
                    true
                }
            }, singleLine = true,
        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search), keyboardActions = KeyboardActions(onSearch = { submit() }))
    GuideButton("Search", Modifier.focusRequester(searchFocus).focusProperties { up = focus }, onClick = ::submit)
    submitted?.takeIf(String::isNotBlank)?.let { Text("Results for \"$it\"", fontSize = 14.sp) }
    if (submitted != null && results.isEmpty()) {
        Text("No matching listings", color = MaterialTheme.colorScheme.onSurface, fontSize = 14.sp)
    }
    LazyColumn(modifier = Modifier.heightIn(max = 230.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        itemsIndexed(results) { _, (channel, program) ->
            GuideButton("${channel.guide} · ${program.title}", Modifier.fillMaxWidth()) {
                keyboard?.hide()
                onSearch(channel.guide, program)
            }
        }
    }
    GuideButton("Close", onClick = onClose)
    LaunchedEffect(focus) { focus.requestFocus() }
}
