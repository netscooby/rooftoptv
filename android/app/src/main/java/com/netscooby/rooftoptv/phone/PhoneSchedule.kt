package com.netscooby.rooftoptv.phone

import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.unit.dp
import com.netscooby.rooftoptv.Channel
import com.netscooby.rooftoptv.Controller
import com.netscooby.rooftoptv.POST_LABELS
import com.netscooby.rooftoptv.POST_MINUTES
import com.netscooby.rooftoptv.Program

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun PhoneSchedule(
    c: Controller, channel: Channel? = null, program: Program? = null,
    seriesOnly: Boolean = false, onClose: () -> Unit,
) {
    var series by rememberSaveable { mutableStateOf(seriesOnly) }
    var title by rememberSaveable { mutableStateOf(program?.title.orEmpty()) }
    var keywordsOnly by rememberSaveable { mutableStateOf(false) }
    var keywords by rememberSaveable { mutableStateOf("") }
    var newOnly by rememberSaveable { mutableStateOf(program?.n == 1) }
    var onlyChannel by rememberSaveable { mutableStateOf(false) }
    var customChannel by rememberSaveable { mutableStateOf("") }
    var padding by rememberSaveable { mutableIntStateOf(0) }
    var submitted by rememberSaveable { mutableStateOf(false) }
    val existing = if (channel != null && program != null) c.recFor(channel.guide, program) else null
    val ended = program != null && program.end <= System.currentTimeMillis() / 1000
    val selectedChannel = if (channel != null) channel.guide.takeIf { onlyChannel }.orEmpty() else customChannel.trim()
    val channelValid = selectedChannel.isBlank() || c.channels.any { it.guide == selectedChannel }
    val matchValid = if (keywordsOnly) keywords.isNotBlank() else title.isNotBlank()

    LaunchedEffect(c.dvrActionPending, submitted) {
        if (submitted && !c.dvrActionPending) {
            submitted = false
            if (c.dvrActionError.isBlank()) onClose()
        }
    }
    PhoneDvrDialog(program?.title ?: "Create series", onClose, keyboardAware = series) {
        if (channel != null && program != null) {
            Text("${channel.guide} ${channel.name} · ${dayAndTime(program.start)}")
        }
        DvrActionError(c)
        if (existing != null) {
            val cancelFocus = remember { FocusRequester() }
            val action = if (existing.status == "recording") "Stop Recording" else "Cancel Scheduled Recording"
            Text(when {
                existing.cancelRequested -> "Stopping"
                existing.status == "recording" -> "Recording now"
                else -> "Scheduled to record"
            })
            if (!existing.cancelRequested) {
                Text(recordingQuestion(existing.status))
                // Keep one stable action: replacing TextButton with Button moved
                // TV remote focus to Close before the second confirmation.
                Button({
                    c.changeUnifiedRecording(existing.id, existing.status, onClose)
                }, modifier = Modifier.focusRequester(cancelFocus), enabled = !c.dvrActionPending) { Text(action) }
                LaunchedEffect(existing.id, c.dvrActionPending) {
                    if (!c.dvrActionPending) cancelFocus.requestFocus()
                }
            }
            if (c.dvrActionPending) Text("Updating recording…")
        } else if (ended) {
            Text("This program has ended")
        } else {
            if (!seriesOnly) FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FilterChip(!series, { series = false; c.clearDvrActionError() }, label = { Text("This program") })
                FilterChip(series, { series = true; c.clearDvrActionError() }, label = { Text("Series") })
            }

            if (series) {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    FilterChip(!keywordsOnly, { keywordsOnly = false }, label = { Text("Match title") })
                    FilterChip(keywordsOnly, { keywordsOnly = true }, label = { Text("Keywords only") })
                }
                if (seriesOnly && !keywordsOnly) {
                    OutlinedTextField(title, { title = it }, Modifier.fillMaxWidth(), singleLine = true,
                        label = { Text("Program title") })
                }
                OutlinedTextField(keywords, { keywords = it }, Modifier.fillMaxWidth(), singleLine = true,
                    label = { Text(if (keywordsOnly) "Keywords" else "Keywords (optional)") })
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    FilterChip(!newOnly, { newOnly = false }, label = { Text("All airings") })
                    FilterChip(newOnly, { newOnly = true }, label = { Text("New episodes only") })
                    if (channel != null) {
                        FilterChip(onlyChannel, { onlyChannel = !onlyChannel }, label = { Text("Only ${channel.guide}") })
                    }
                }
                if (channel == null) OutlinedTextField(
                    customChannel, { customChannel = it }, Modifier.fillMaxWidth(), singleLine = true,
                    isError = !channelValid, label = { Text("Channel number (optional)") },
                )
            }

            Text("Extra time at end", style = MaterialTheme.typography.labelLarge)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                POST_LABELS.forEachIndexed { index, label ->
                    FilterChip(index == padding, { padding = index }, label = { Text(label) })
                }
            }
            Button({
                submitted = true
                if (series) c.createUnifiedSeries(title.trim().takeUnless { keywordsOnly }.orEmpty(), newOnly,
                    selectedChannel, POST_MINUTES[padding], keywords)
                else if (channel != null && program != null) c.scheduleUnifiedProgram(channel, program, POST_MINUTES[padding])
            }, enabled = !c.dvrActionPending && (!series || matchValid && channelValid)) {
                Text(if (series) "Record Series" else "Record This Program")
            }
        }
        TextButton(onClose) { Text("Close") }
    }
}
