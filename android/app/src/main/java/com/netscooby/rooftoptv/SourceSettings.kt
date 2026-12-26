package com.netscooby.rooftoptv

import android.view.KeyEvent
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.onPreInterceptKeyBeforeSoftKeyboard
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties

/** Source labels are text; only explicit actions participate in focus traversal. */
@Composable
internal fun SourceSettings(c: Controller) {
    var editorOpen by remember { mutableStateOf(false) }
    var adding by remember { mutableStateOf(false) }
    val firstAction = remember { FocusRequester() }
    fun edit(id: String?) {
        c.editSource(id)
        adding = id == null
        editorOpen = true
    }
    BackHandler { c.closeSources() }
    Surface(Modifier.fillMaxSize()) {
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.TopCenter) {
            LazyColumn(Modifier.widthIn(max = 640.dp).fillMaxSize().padding(24.dp),
                verticalArrangement = Arrangement.spacedBy(20.dp)) {
                item {
                    Text("Sources", style = MaterialTheme.typography.headlineMedium)
                    Text("Connect to a source to show its guide and recordings.")
                }
                itemsIndexed(c.sources, key = { _, source -> source.id }) { index, source ->
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text(source.label + if (c.isActiveSource(source.id)) " (active)" else "",
                            style = MaterialTheme.typography.titleMedium)
                        if (source.name.isNotBlank()) Text(source.address, style = MaterialTheme.typography.bodySmall)
                        if (c.isActiveSource(source.id) && c.api != null && c.api?.base != source.address)
                            Text("Connect to apply the changed address.", style = MaterialTheme.typography.bodySmall)
                        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                            SourceButton("Connect", onClick = { c.selectSource(source.id) }, enabled = !c.connecting,
                                modifier = if (index == 0) Modifier.focusRequester(firstAction) else Modifier)
                            SourceButton("Edit", onClick = { edit(source.id) }, enabled = !c.connecting)
                            SourceButton("Delete", onClick = { c.removeSource(source.id) },
                                enabled = !c.connecting && !c.isActiveSource(source.id))
                        }
                    }
                }
                item {
                    SourceButton("Add source", onClick = { edit(null) }, enabled = !c.connecting,
                        modifier = if (c.sources.isEmpty()) Modifier.focusRequester(firstAction) else Modifier)
                }
                if (!editorOpen && c.connectError.isNotBlank()) item { Text(c.connectError, color = MaterialTheme.colorScheme.error) }
                item { SourceButton("Back to guide", c::closeSources) }
            }
        }
    }
    if (editorOpen) SourceEditor(c, adding, onClose = { editorOpen = false; c.discardSourceEdit() })
    LaunchedEffect(editorOpen, c.sources.size) { if (!editorOpen) firstAction.requestFocus() }
}

@Composable
@OptIn(androidx.compose.ui.ExperimentalComposeUiApi::class)
private fun SourceEditor(c: Controller, adding: Boolean, onClose: () -> Unit) {
    val nameFocus = remember { FocusRequester() }
    val addressFocus = remember { FocusRequester() }
    val saveFocus = remember { FocusRequester() }
    val cancelFocus = remember { FocusRequester() }
    val keyboard = LocalSoftwareKeyboardController.current
    var nameEditing by remember { mutableStateOf(false) }
    var addressEditing by remember { mutableStateOf(false) }
    val nameInteraction = remember { MutableInteractionSource() }
    val addressInteraction = remember { MutableInteractionSource() }
    val namePressed by nameInteraction.collectIsPressedAsState()
    val addressPressed by addressInteraction.collectIsPressedAsState()
    fun close() { keyboard?.hide(); onClose() }
    Dialog(onDismissRequest = ::close, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(shape = MaterialTheme.shapes.large, modifier = Modifier.widthIn(max = 560.dp).fillMaxWidth(0.9f).imePadding()) {
            Column(Modifier.onPreInterceptKeyBeforeSoftKeyboard { event ->
                val key = event.nativeKeyEvent
                if (key.keyCode != KeyEvent.KEYCODE_BACK && key.keyCode != KeyEvent.KEYCODE_ESCAPE) false
                else {
                    if (key.action == KeyEvent.ACTION_UP && !key.isCanceled) close()
                    true
                }
            }.verticalScroll(rememberScrollState()).padding(24.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
                Text(if (adding) "Add source" else "Edit source", style = MaterialTheme.typography.headlineSmall)
                OutlinedTextField(c.sourceName, { c.sourceName = it },
                    Modifier.fillMaxWidth().focusRequester(nameFocus).onFocusChanged { if (!it.isFocused) nameEditing = false }.sourceInputKeys(
                        next = { addressFocus.requestFocus() }, previous = { cancelFocus.requestFocus() },
                        showKeyboard = { nameEditing = true }), singleLine = true,
                    readOnly = !nameEditing, interactionSource = nameInteraction,
                    label = { Text("Name (optional)") },
                    keyboardOptions = KeyboardOptions(showKeyboardOnFocus = false, imeAction = ImeAction.Next),
                    keyboardActions = KeyboardActions(onNext = {
                        keyboard?.hide(); addressFocus.requestFocus()
                    }))
                OutlinedTextField(c.serverText, { c.serverText = it },
                    Modifier.fillMaxWidth().focusRequester(addressFocus).onFocusChanged { if (!it.isFocused) addressEditing = false }.sourceInputKeys(
                        next = { saveFocus.requestFocus() }, previous = { nameFocus.requestFocus() },
                        showKeyboard = { addressEditing = true }), singleLine = true,
                    readOnly = !addressEditing, interactionSource = addressInteraction,
                    label = { Text("Server address") }, placeholder = { Text("http://192.168.1.50:8108") },
                    keyboardOptions = KeyboardOptions(showKeyboardOnFocus = false, keyboardType = KeyboardType.Uri, imeAction = ImeAction.Done),
                    keyboardActions = KeyboardActions(onDone = {
                        keyboard?.hide(); saveFocus.requestFocus()
                    }))
                if (c.connectError.isNotBlank()) Text(c.connectError, color = MaterialTheme.colorScheme.error)
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    SourceButton("Save", onClick = { if (c.saveSource()) close() }, modifier = Modifier.focusRequester(saveFocus))
                    SourceButton("Cancel", onClick = ::close, modifier = Modifier.focusRequester(cancelFocus))
                }
            }
        }
        LaunchedEffect(Unit) { nameFocus.requestFocus() }
        // The String-based text-field overload in Compose 1.7 does not honor
        // showKeyboardOnFocus consistently. Read-only focus supplies a reliable
        // remote-navigation state; Enter or an explicit touch enables editing.
        LaunchedEffect(namePressed) { if (namePressed) nameEditing = true }
        LaunchedEffect(addressPressed) { if (addressPressed) addressEditing = true }
        LaunchedEffect(nameEditing, addressEditing) {
            if (nameEditing || addressEditing) { withFrameNanos { }; keyboard?.show() }
        }
    }
}

/** Color follows remote/keyboard focus, independently of which source is active. */
@Composable
private fun SourceButton(label: String, onClick: () -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true) {
    val interaction = remember { MutableInteractionSource() }
    val focused by interaction.collectIsFocusedAsState()
    OutlinedButton(onClick = onClick, modifier = modifier, enabled = enabled, interactionSource = interaction,
        colors = ButtonDefaults.outlinedButtonColors(
            containerColor = if (focused && enabled) MaterialTheme.colorScheme.primary else Color.Transparent,
            contentColor = if (focused && enabled) MaterialTheme.colorScheme.onPrimary else MaterialTheme.colorScheme.primary
        )) { Text(label) }
}

/** Focus alone never opens the IME. Select/Enter explicitly starts editing. */
private fun Modifier.sourceInputKeys(next: () -> Unit, previous: () -> Unit, showKeyboard: () -> Unit): Modifier =
    onPreviewKeyEvent { event ->
        val native = event.nativeKeyEvent
        val action = when (native.keyCode) {
            KeyEvent.KEYCODE_DPAD_CENTER, KeyEvent.KEYCODE_ENTER, KeyEvent.KEYCODE_NUMPAD_ENTER -> showKeyboard
            KeyEvent.KEYCODE_DPAD_DOWN -> next
            KeyEvent.KEYCODE_DPAD_UP -> previous
            KeyEvent.KEYCODE_TAB -> if (native.isShiftPressed) previous else next
            else -> null
        }
        if (action == null) false else {
            if (native.action == KeyEvent.ACTION_DOWN && native.repeatCount == 0) action()
            true
        }
    }
