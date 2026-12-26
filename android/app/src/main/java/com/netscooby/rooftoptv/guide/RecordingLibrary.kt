package com.netscooby.rooftoptv.guide

import com.netscooby.rooftoptv.DvrItem
import java.util.Locale
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.runtime.saveable.listSaver

// Save every visited title/tab, including while the phone player replaces the library.
internal val recordingScrollSaver = listSaver<MutableMap<String, LazyListState>, Any>(
    save = { states -> states.flatMap { (key, state) -> listOf(key, state.firstVisibleItemIndex, state.firstVisibleItemScrollOffset) } },
    restore = { values -> values.chunked(3).associate { (it[0] as String) to LazyListState(it[1] as Int, it[2] as Int) }.toMutableMap() },
)

internal fun recordingTitleKey(title: String) = title.trim().replace(Regex("\\s+"), " ").lowercase(Locale.ROOT)
internal fun DvrItem.libraryTime() = if (status == "scheduled") start else started.takeIf { it > 0 } ?: start
internal fun recordingEntries(items: List<DvrItem>, filter: RecordingFilter) =
    items.filter(filter::includes).sortedWith(compareByDescending<DvrItem> { it.libraryTime() }.thenBy { it.id })
internal fun recordingGroups(items: List<DvrItem>): List<DvrItem> = items.groupBy { recordingTitleKey(it.title) }
    .map { (key, entries) -> entries.first().copy(id = key, title = "${entries.first().title.trim()} · ${entries.size}", sub = "") }
internal fun RecordingFilter.isGrouped() = this in listOf(RecordingFilter.ALL, RecordingFilter.ACTIVE, RecordingFilter.SCHEDULED, RecordingFilter.COMPLETE)
internal fun toggleRecordings(selected: Set<String>, ids: List<String>): Set<String> =
    if (ids.all { it in selected }) selected - ids.toSet() else selected + ids
