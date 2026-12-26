package com.netscooby.rooftoptv.phone

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

internal data class PhoneMenuActions(
    val expanded: Boolean,
    val setExpanded: (Boolean) -> Unit,
    val inPlayback: Boolean,
    val hasChannel: Boolean,
    val resume: () -> Unit,
    val multiviewOpen: Boolean,
    val multiviewVisible: Boolean,
    val filter: () -> Unit,
    val guide: () -> Unit,
    val live: () -> Unit,
    val multiview: () -> Unit,
    val exitMultiview: () -> Unit,
    val search: () -> Unit,
    val refresh: () -> Unit,
    val recordings: () -> Unit,
    val series: () -> Unit,
    val status: () -> Unit,
    val settings: () -> Unit,
    val stop: () -> Unit,
    val legacy: () -> Unit,
    val exit: () -> Unit,
)

@Composable
internal fun PhoneMenu(menu: PhoneMenuActions) {
    val ink = MaterialTheme.colorScheme.onSurface
    Box {
        IconButton(onClick = { menu.setExpanded(true) },
            modifier = Modifier.semantics { contentDescription = "Navigation menu" }) {
            Canvas(Modifier.size(24.dp)) {
                for (y in listOf(0.25f, 0.5f, 0.75f)) {
                    drawLine(ink, Offset(size.width / 6, size.height * y), Offset(size.width * 5 / 6, size.height * y),
                        strokeWidth = 2.dp.toPx(), cap = StrokeCap.Round)
                }
            }
        }
        DropdownMenu(expanded = menu.expanded, onDismissRequest = { menu.setExpanded(false) }) {
            MenuItem(if (!menu.multiviewOpen) "Start Multiview" else if (menu.multiviewVisible) "Exit Multiview" else "Resume Multiview",
                menu, if (menu.multiviewVisible) menu.exitMultiview else menu.multiview)
            if (menu.hasChannel) MenuItem("Resume Playback", menu, menu.resume)
            MenuItem("Stop Playback", menu, menu.stop)
            MenuItem("Search", menu, menu.search)
            MenuItem("Guide Filter", menu, menu.filter)
            MenuItem("Recordings", menu, menu.recordings)
            MenuItem("Status", menu, menu.status)
            MenuItem("Settings", menu, menu.settings)
            MenuItem("Exit Rooftop TV", menu, menu.exit)
        }
    }
}

@Composable
private fun MenuItem(label: String, menu: PhoneMenuActions, action: () -> Unit) {
    DropdownMenuItem(text = { Text(label) }, onClick = { menu.setExpanded(false); action() })
}

@Composable
internal fun PhoneWordmark() {
    Text(buildAnnotatedString {
        append("Rooftop ")
        withStyle(SpanStyle(color = Color(0xff81c1ff))) { append("TV") }
    }, Modifier.semantics { heading() }, color = Color(0xffeef4fc),
        fontSize = 21.sp, fontWeight = FontWeight.Bold, letterSpacing = (-0.84).sp, maxLines = 1)
}
