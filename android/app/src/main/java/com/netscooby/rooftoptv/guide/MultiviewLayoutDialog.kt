package com.netscooby.rooftoptv.guide

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.*
import androidx.compose.material3.Button
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import com.netscooby.rooftoptv.MultiviewLayout
import com.netscooby.rooftoptv.MultiviewRect
import com.netscooby.rooftoptv.focusedMultiviewRects

@Composable
internal fun MultiviewLayoutDialog(current: MultiviewLayout, onSelect: (MultiviewLayout) -> Unit, onClose: () -> Unit) {
    val focus = remember { FocusRequester() }
    Dialog(onDismissRequest = onClose) {
        Surface {
            Column(Modifier.widthIn(max = 360.dp).padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Layout")
                MultiviewLayout.entries.forEach { layout ->
                    var focused by remember { mutableStateOf(false) }
                    Button(onClick = { onSelect(layout) }, modifier = Modifier.fillMaxWidth()
                        .then(if (layout == current) Modifier.focusRequester(focus) else Modifier)
                        .onFocusChanged { focused = it.isFocused }
                        .border(2.dp, if (focused) Color.White else Color.Transparent)
                        .semantics { selected = layout == current }) {
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                            Canvas(Modifier.size(64.dp, 36.dp)) {
                                val rects = if (layout == MultiviewLayout.BALANCED)
                                    List(4) { MultiviewRect((it % 2) / 2f, (it / 2) / 2f, .5f, .5f) }
                                else focusedMultiviewRects(layout, 4, 0)
                                rects.forEach { r ->
                                    drawRect(Color(0xff81c1ff), Offset(r.x * size.width + 1, r.y * size.height + 1),
                                        Size(r.width * size.width - 2, r.height * size.height - 2))
                                }
                            }
                            Text(layout.label, Modifier.weight(1f))
                            if (layout == current) Text("✓")
                        }
                    }
                }
                GuideButton("Cancel", Modifier.fillMaxWidth(), onClick = onClose)
            }
        }
    }
    LaunchedEffect(Unit) { focus.requestFocus() }
}
