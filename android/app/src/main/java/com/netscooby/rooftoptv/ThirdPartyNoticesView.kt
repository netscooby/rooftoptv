package com.netscooby.rooftoptv

import android.view.KeyEvent
import androidx.compose.foundation.background
import androidx.compose.foundation.focusable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.netscooby.rooftoptv.guide.Choice
import com.netscooby.rooftoptv.guide.DialogChoices
import com.netscooby.rooftoptv.guide.GuideButton
import kotlinx.coroutines.launch

/** A separate dialog window lets touch and remote focus use the same scrollable UI. */
@Composable
internal fun ThirdPartyNoticesView(onClose: () -> Unit) {
    val context = LocalContext.current
    val notices = remember {
        val projectLicense = context.assets.open("project-license.txt").bufferedReader().use { it.readText() }
        listOf(ThirdPartyNotice("Rooftop TV — AGPLv3",
            "Copyright (c) 2026 netscooby and Rooftop TV contributors\n" +
            "Licensed under AGPL-3.0-only; no warranty.\nCorresponding source:\n" +
            "Matching source is supplied alongside this APK as " +
            "rooftoptv-source-${context.packageManager.getPackageInfo(context.packageName, 0).versionName}.tar.gz.\n\n" +
            projectLicense)) + thirdPartyNotices(context.assets.open("third-party-notices.txt")
            .bufferedReader().use { it.readText() })
    }
    var selected by remember { mutableStateOf<Int?>(null) }
    var listIndex by remember { mutableStateOf(0) }
    val componentsState = rememberLazyListState()
    fun back() { if (selected != null) selected = null else onClose() }
    MaterialTheme(colorScheme = darkColorScheme()) {
        Dialog(onDismissRequest = ::back, properties = DialogProperties(usePlatformDefaultWidth = false)) {
            Column(Modifier.widthIn(max = 860.dp).fillMaxWidth(.94f).fillMaxHeight(.88f)
                .background(MaterialTheme.colorScheme.surface).padding(20.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text(selected?.let { notices[it].coordinate } ?: "Licenses and notices",
                    color = MaterialTheme.colorScheme.onSurface, fontSize = 21.sp)
                GuideButton(if (selected == null) "Close" else "Back to components", onClick = ::back)
                key(selected) {
                    if (selected == null) {
                        Box(Modifier.weight(1f)) {
                            DialogChoices(notices.mapIndexed { index, notice ->
                                Choice(notice.label) {
                                    listIndex = index
                                    selected = index
                                }
                            }, listIndex, compact = true, listState = componentsState) { listIndex = it }
                        }
                    } else {
                        val scroll = rememberScrollState()
                        val focus = remember { FocusRequester() }
                        val scope = rememberCoroutineScope()
                        val step = with(LocalDensity.current) { 80.dp.toPx() }
                        Text(notices[selected!!].detail, color = MaterialTheme.colorScheme.onSurface,
                            fontSize = 16.sp, modifier = Modifier.weight(1f).fillMaxWidth()
                                .focusRequester(focus).onPreviewKeyEvent { event ->
                                    val key = event.nativeKeyEvent
                                    val delta = when (key.keyCode) {
                                        KeyEvent.KEYCODE_DPAD_UP -> -step
                                        KeyEvent.KEYCODE_DPAD_DOWN -> step
                                        KeyEvent.KEYCODE_PAGE_UP -> -scroll.viewportSize * .8f
                                        KeyEvent.KEYCODE_PAGE_DOWN -> scroll.viewportSize * .8f
                                        else -> null
                                    }
                                    if (delta == null) false else {
                                        if (key.action == KeyEvent.ACTION_DOWN)
                                            scope.launch { scroll.scrollTo((scroll.value + delta.toInt()).coerceAtLeast(0)) }
                                        true
                                    }
                                }.verticalScroll(scroll).focusable())
                        LaunchedEffect(focus) { focus.requestFocus() }
                    }
                }
            }
        }
    }
}
