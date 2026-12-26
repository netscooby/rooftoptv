package com.netscooby.rooftoptv

import android.os.Bundle
import android.content.res.Configuration
import android.content.pm.ApplicationInfo
import android.content.pm.ActivityInfo
import android.content.pm.PackageManager
import android.view.KeyEvent
import android.view.WindowManager
import android.view.ViewGroup
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.viewModels
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.runtime.key
import androidx.compose.runtime.remember
import androidx.compose.runtime.snapshotFlow
import kotlinx.coroutines.flow.collect
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.zIndex
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.media3.ui.PlayerView
import java.text.DateFormat
import java.util.Date
import com.netscooby.rooftoptv.guide.UnifiedGuide
import com.netscooby.rooftoptv.guide.UnifiedPlayback
import com.netscooby.rooftoptv.guide.guideFixtures
import com.netscooby.rooftoptv.guide.GuideButton
import com.netscooby.rooftoptv.phone.PhoneConnect
import com.netscooby.rooftoptv.phone.PhonePlayback
import com.netscooby.rooftoptv.phone.PhoneStartup

private val BG = Color(0xFF0F1115)
private val PANEL = Color(0xFF181B22)
private val LINE = Color(0xFF262A33)
private val FG = Color(0xFFE8EAED)
private val DIM = Color(0xFF8B92A0)
private val ACCENT = Color(0xFF4DA3FF)
internal const val STARTUP_SPLASH_MS = 3_000L

class MainActivity : ComponentActivity() {
    private val session by viewModels<PlaybackSession> { viewModelFactory { initializer { PlaybackSession(applicationContext) } } }
    private var legacy by androidx.compose.runtime.mutableStateOf(false)
    private var fixture = false
    private var phone = false

    override fun onCreate(savedInstanceState: Bundle?) {
        setTheme(R.style.Theme_RooftopTV)
        super.onCreate(savedInstanceState)
        val debug = applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE != 0
        val tv = resources.configuration.uiMode and Configuration.UI_MODE_TYPE_MASK == Configuration.UI_MODE_TYPE_TELEVISION
        fixture = debug && intent.getBooleanExtra("fixtureGuide", false)
        val stressFixture = fixture && intent.getBooleanExtra("stressGuide", false)
        val remoteUi = tv || (debug && intent.getBooleanExtra("unifiedGuide", false))
        phone = !remoteUi && !fixture && packageManager.hasSystemFeature(PackageManager.FEATURE_TOUCHSCREEN)
        legacy = savedInstanceState?.getBoolean("legacyUi") ?: (!remoteUi && !phone && !fixture)
        if (!phone || legacy) requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        if (!fixture || legacy) session.start(!legacy, allowStartupAutoplay = !phone)
        setContent {
            val ctl = session.controller
            if (debug && intent.getBooleanExtra("uiAcceptanceProbe", false) && ctl != null) UiAcceptanceProbe(ctl, filesDir)
            val openLegacy = {
                legacy = true
                if (phone) requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
                session.start(false, allowStartupAutoplay = !phone)
            }
            val immersive = immersiveBars()
            LaunchedEffect(immersive) { updateSystemBars(immersive) }
            LaunchedEffect(ctl?.keepAwake) {
                if (ctl?.keepAwake == true) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            }
            Box(Modifier.fillMaxSize().background(BG)) {
                when {
                    fixture && !legacy -> {
                        val data = remember(stressFixture) {
                            if (stressFixture) guideFixtures(System.currentTimeMillis() / 1000, stress = true) else null
                        }
                        UnifiedGuide(onOpenLegacy = openLegacy, data = data)
                    }
                    !legacy && phone && ctl?.screen == Screen.LOADING -> PhoneStartup()
                    !legacy && phone && ctl?.screen == Screen.LOAD_FAILED -> PhoneStartup(
                        error = ctl.connectError, onRetry = ctl::connect, onSettings = { ctl.screen = Screen.CONNECT })
                    !legacy && phone && ctl?.screen == Screen.CONNECT -> PhoneConnect(ctl)
                    !legacy && phone && ctl?.screen == Screen.MAIN -> PhonePlayback(ctl, openLegacy, onExit = { ctl.stopFromGuide(); finish() })
                    !legacy && ctl?.screen == Screen.LOADING -> GuideStartupScreen()
                    !legacy && ctl?.screen == Screen.LOAD_FAILED -> GuideStartupScreen(
                        error = ctl.connectError, onRetry = ctl::connect, onSettings = { ctl.screen = Screen.CONNECT })
                    ctl?.screen == Screen.CONNECT -> ConnectScreen(ctl)
                    ctl?.screen == Screen.MAIN && legacy -> MainScreen(ctl)
                    ctl?.screen == Screen.MAIN -> UnifiedPlayback(ctl, openLegacy, onExit = {
                        if (ctl.layer == Layer.MULTI) ctl.stopUnifiedMultiview() else ctl.stopFromGuide()
                        finish()
                    })
                    else -> LoadingScreen()
                }
            }
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putBoolean("legacyUi", legacy)
        super.onSaveInstanceState(outState)
    }

    // All remote keys go through the state machine first; Compose focus traversal is not used on the main screen.
    // Activity 1.9.2 inherits this public Activity callback from Core 1.13.1's
    // class-level restricted shim. Retain super dispatch for AndroidX/view key
    // handling; replacing that fallback would change remote and Compose behavior.
    @android.annotation.SuppressLint("RestrictedApi")
    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        val controller = session.controller
        if (controller?.layer == Layer.MULTI && when (event.keyCode) {
                KeyEvent.KEYCODE_MEDIA_REWIND, KeyEvent.KEYCODE_MEDIA_FAST_FORWARD,
                KeyEvent.KEYCODE_MEDIA_SKIP_BACKWARD, KeyEvent.KEYCODE_MEDIA_SKIP_FORWARD,
                KeyEvent.KEYCODE_MEDIA_STEP_BACKWARD, KeyEvent.KEYCODE_MEDIA_STEP_FORWARD,
                KeyEvent.KEYCODE_MEDIA_PAUSE, KeyEvent.KEYCODE_MEDIA_PLAY, KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE -> true
                else -> false
            }) {
            if (controller.mvFullId != null && event.action == KeyEvent.ACTION_DOWN && event.repeatCount == 0) controller.zoomMediaKey(event.keyCode)
            return true
        }
        if (legacy && session.controller?.onKey(event) == true) return true
        // Guide dialogs have their own window. Route Back from the activity window
        // before Compose can consume it to clear a focused program cell.
        if (!legacy && event.keyCode == KeyEvent.KEYCODE_BACK && session.controller?.screen == Screen.MAIN) {
            if (event.action == KeyEvent.ACTION_UP && !event.isCanceled) onBackPressedDispatcher.onBackPressed()
            return true
        }
        if (!legacy && controller?.dlg != null && !controller.fullscreen && controller.unifiedDialogKey(event)) {
            return true
        }
        if (!legacy && event.keyCode == KeyEvent.KEYCODE_MEDIA_STOP && session.controller?.screen == Screen.MAIN) {
            if (event.action == KeyEvent.ACTION_DOWN && event.repeatCount == 0) session.controller?.stopUnifiedViewing()
            return true
        }
        return super.dispatchKeyEvent(event)
    }

    override fun onStart() {
        super.onStart()
        session.controller?.onForeground()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus && !legacy && !fixture) updateSystemBars(immersiveBars())
    }

    private fun immersiveBars(): Boolean =
        !legacy && !fixture && if (phone) session.controller?.let { it.fullscreen || it.layer == Layer.MULTI && it.mvFullId != null } == true
        else session.controller?.screen != Screen.CONNECT

    private fun updateSystemBars(immersive: Boolean) {
        WindowCompat.getInsetsController(window, window.decorView).apply {
            if (immersive) {
                systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                hide(WindowInsetsCompat.Type.systemBars())
            } else show(WindowInsetsCompat.Type.systemBars())
        }
    }

    override fun onStop() {
        super.onStop()
        if (!isChangingConfigurations) session.controller?.onBackground()
    }
}

// The factory passes applicationContext, intentionally retained across Activity
// recreation. This is not an Activity/view context; keep that factory contract.
private class PlaybackSession(private val context: android.content.Context) : ViewModel() {
    var controller by androidx.compose.runtime.mutableStateOf<Controller?>(null)
        private set

    fun start(unified: Boolean, allowStartupAutoplay: Boolean) {
        val existing = controller
        if (existing != null) { existing.unifiedUi = unified; return }
        controller = Controller(context, allowStartupAutoplay).also {
            it.unifiedUi = unified
            it.onForeground()
            it.start()
        }
    }

    override fun onCleared() { controller?.release() }
}

@Composable
fun LoadingScreen() {
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { Text("Connecting…", color = DIM, fontSize = 20.sp) }
}

@Composable
private fun GuideStartupScreen(error: String = "", onRetry: () -> Unit = {}, onSettings: () -> Unit = {}) {
    val retry = remember { FocusRequester() }
    val windowFocused = LocalWindowInfo.current.isWindowFocused
    Column(Modifier.fillMaxSize().background(Color(0xff0e1521)).padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(18.dp, Alignment.CenterVertically),
        horizontalAlignment = Alignment.CenterHorizontally) {
        Image(painterResource(R.drawable.startup_logo), contentDescription = "Rooftop TV",
            modifier = Modifier.width(560.dp).height(295.dp).clip(RoundedCornerShape(10.dp)))
        if (error.isBlank()) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                CircularProgressIndicator(Modifier.size(20.dp), color = ACCENT, strokeWidth = 2.dp)
                Text("Loading Guide Data...", color = FG, fontSize = 18.sp)
            }
        } else {
            Text("Guide initialization failed", color = FG, fontSize = 22.sp)
            Text(error, color = FG, fontSize = 16.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                GuideButton("Retry", Modifier.focusRequester(retry), onClick = onRetry)
                GuideButton("Settings", onClick = onSettings)
            }
            LaunchedEffect(windowFocused) { if (windowFocused) retry.requestFocus() }
        }
    }
}

@Composable
fun ConnectScreen(c: Controller) {
    androidx.compose.material3.MaterialTheme(colorScheme = androidx.compose.material3.darkColorScheme()) {
        SourceSettings(c)
    }
}

@Composable
fun MainScreen(c: Controller) {
    Box(Modifier.fillMaxSize()) {
        PersistentVideo(c)
        MainContent(c)
        if (c.toast.isNotEmpty()) {
            Box(Modifier.align(Alignment.TopCenter).padding(top = 24.dp).clip(RoundedCornerShape(8.dp)).background(Color(0xE6000000)).padding(horizontal = 20.dp, vertical = 10.dp)) {
                Text(c.toast, color = FG, fontSize = 18.sp)
            }
        }
        if (c.searchOpen) SearchView(c)
        if (c.picker != null) PickerView(c)
        val d = c.dlg
        if (d != null) DialogView(c, d)
    }
}

@Composable
fun DialogView(c: Controller, d: Dialog) {
    if (d.notices) {
        ThirdPartyNoticesView { c.tapDlg(0) }
        return
    }
    Box(Modifier.fillMaxSize().background(Color(0x99000000)).clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) { c.dismissDlg() }, contentAlignment = Alignment.Center) {
        Column(Modifier.width(460.dp).clip(RoundedCornerShape(12.dp)).clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) { }.background(PANEL).border(BorderStroke(1.dp, LINE), RoundedCornerShape(12.dp)).padding(24.dp)) {
            Text(d.title, color = FG, fontSize = 22.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (d.body.isNotEmpty()) { Spacer(Modifier.height(6.dp)); Text(d.body, color = DIM, fontSize = 16.sp) }
            Spacer(Modifier.height(16.dp))
            d.options.forEachIndexed { i, o ->
                Box(
                    Modifier.fillMaxWidth().padding(vertical = 3.dp)
                        .clickable { c.tapDlg(i) }
                        .border(BorderStroke(2.dp, if (c.dlgSel == i) ACCENT else Color.Transparent), RoundedCornerShape(6.dp))
                        .background(Color(0xFF20242D), RoundedCornerShape(6.dp))
                        .padding(horizontal = 14.dp, vertical = 10.dp)
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        val sw = d.swatches.getOrNull(i) ?: 0L
                        if (sw != 0L) Box(Modifier.padding(end = 12.dp).width(18.dp).height(18.dp).background(Color(sw), RoundedCornerShape(3.dp)))
                        Text(o, color = FG, fontSize = 18.sp)
                    }
                }
            }
        }
    }
}

private const val DP_PER_MIN = 5f
private val GUIDE_WHITE = Color(0xFFFFFFFF)
private val GUIDE_AIR = Color(0xFFB9BFCA)       // light gray fill for what is on now
private val GUIDE_DARK = Color(0xFF232833)

/** Guide cell colors by program type (field c from the server); white text stays readable on all of them. */
private fun guideTypeColor(code: String): Color = GUIDE_TYPE_COLOR[code]?.let { Color(it) } ?: GUIDE_DARK

@Composable
fun GuideScreen(c: Controller) {
    val tf = DateFormat.getTimeInstance(DateFormat.SHORT)
    val state = rememberLazyListState()
    LaunchedEffect(state, c) {
        snapshotFlow {
            val info = state.layoutInfo
            com.netscooby.rooftoptv.guide.guidePageSize(
                info.viewportEndOffset - info.viewportStartOffset, info.visibleItemsInfo.firstOrNull()?.size ?: 0)
        }.collect { c.guidePageRows = it }
    }
    LaunchedEffect(c.gRow, c.visible.size) {
        if (c.visible.isNotEmpty()) {
            val first = state.firstVisibleItemIndex
            val last = state.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: first
            if (c.gRow < first || c.gRow > last - 1) state.scrollToItem(maxOf(0, c.gRow - 3))
        }
    }
    Column(Modifier.fillMaxSize().background(BG).padding(16.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.weight(1f)) { GuideHeader(c) }
            Text(DateFormat.getDateInstance(DateFormat.MEDIUM).format(Date(c.gStart * 1000)), color = DIM, fontSize = 15.sp, maxLines = 1, softWrap = false,
                modifier = Modifier.padding(start = 12.dp))
        }
        Spacer(Modifier.height(8.dp))
        val sel = c.guidePrograms(c.gRow).getOrNull(c.gProg)
        val selCh = c.visible.getOrNull(c.gRow)
        // fixed-height header so the grid below never shifts: 1 title line, 1 info line, 2 description lines
        Text(if (sel != null) sel.title + (if (sel.sub.isNotEmpty()) " — " + sel.sub else "") else "Guide", color = FG, fontSize = 20.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Text(
            if (sel != null && selCh != null) selCh.guide + " " + selCh.name + "  ·  " + tf.format(Date(sel.start * 1000)) + " – " + tf.format(Date(sel.end * 1000)) else " ",
            color = DIM, fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis
        )
        Text(
            if (sel != null && sel.desc.isNotEmpty()) sel.desc else " ",
            color = DIM, fontSize = 14.sp, minLines = 2, maxLines = 2, overflow = TextOverflow.Ellipsis
        )
        Spacer(Modifier.height(8.dp))
        // time header
        Row {
            Spacer(Modifier.width(110.dp))
            Box(Modifier.width((GUIDE_SPAN_MIN * DP_PER_MIN).dp).height(24.dp)) {
                var m = 0
                while (m < GUIDE_SPAN_MIN) {
                    Text(tf.format(Date((c.gStart + m * 60L) * 1000)), color = DIM, fontSize = 14.sp, modifier = Modifier.offset(x = (m * DP_PER_MIN).dp))
                    m += 30
                }
            }
        }
        LazyColumn(state = state, modifier = Modifier.fillMaxSize()) {
            itemsIndexed(c.visible) { row, ch ->
                val progs = c.guidePrograms(row)
                Row(Modifier.padding(vertical = 2.dp)) {
                    Box(Modifier.width(110.dp).height(48.dp).then(if (c.mvGuide) Modifier.clickable { c.tapGuideChannel(row) } else Modifier), contentAlignment = Alignment.CenterStart) {
                        Text(ch.guide + " " + ch.name, color = if (row == c.gRow) FG else DIM, fontSize = 14.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    }
                    Box(Modifier.width((GUIDE_SPAN_MIN * DP_PER_MIN).dp).height(48.dp).clip(RoundedCornerShape(4.dp))) {
                        if (progs.isEmpty()) Text("No guide data", color = DIM, fontSize = 13.sp, modifier = Modifier.padding(8.dp))
                        val winEnd = c.gStart + GUIDE_SPAN_MIN * 60L
                        progs.forEachIndexed { pi, p ->
                            if (p.end > c.gStart && p.start < winEnd) {
                                val s0 = maxOf(p.start, c.gStart)
                                val e0 = minOf(p.end, winEnd)
                                val x = ((s0 - c.gStart) / 60f * DP_PER_MIN).dp
                                val w = (((e0 - s0) / 60f * DP_PER_MIN) - 2f).coerceAtLeast(4f).dp
                                val air = c.airing(p)
                                val playing = air && c.guideOwn(ch.guide)
                                // fill = program type; what is on now is light gray (white = the one you are watching) with the type color as a stripe on the left
                                val dimmed = c.gType.isNotEmpty() && p.c != c.gType
                                val typeCol = guideTypeColor(p.c)
                                val bg = (if (playing) GUIDE_WHITE else if (air) GUIDE_AIR else typeCol).let { if (dimmed) it.copy(alpha = 0.3f) else it }
                                val fg = if (air) Color(0xFF111111).let { if (dimmed) it.copy(alpha = 0.5f) else it } else if (dimmed) FG.copy(alpha = 0.5f) else FG
                                val here = row == c.gRow && pi == c.gProg
                                val rec = c.recFor(ch.guide, p) != null
                                Box(
                                    Modifier.offset(x = x).width(w).fillMaxHeight()
                                        .clickable { c.tapGuide(row, pi) }
                                        .background(bg, RoundedCornerShape(4.dp))
                                        .drawBehind { if (air) drawRect(typeCol, size = androidx.compose.ui.geometry.Size(6.dp.toPx(), size.height)) }
                                        .border(BorderStroke(2.dp, if (here) ACCENT else Color.Transparent), RoundedCornerShape(4.dp))
                                        .padding(start = if (air) 10.dp else 6.dp, end = 6.dp, top = 3.dp, bottom = 3.dp)
                                ) {
                                    Text((if (rec) "● " else "") + p.title, color = if (rec) (if (air) Color(0xFFD32F2F) else Color(0xFFFF8A80)) else fg, fontSize = 14.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

/** The guide's fixed button bar: time jumps, channel filter, program search, close (scrolls sideways on a phone). */
@Composable
fun GuideHeader(c: Controller) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        GuideHeadLine(c, 0, GUIDE_LINE2)
        GuideHeadLine(c, GUIDE_LINE2, GUIDE_HEAD.size)
    }
}

/** One line of the guide button bar: GUIDE_HEAD[from until to]. Filter chips (All/Favorites/HD) and Type light up when active. */
@Composable
fun GuideHeadLine(c: Controller, from: Int, to: Int) {
    val state = rememberLazyListState()
    LaunchedEffect(c.gHeadSel, c.gHead) {
        val local = c.gHeadSel - from
        if (!c.gHead || local < 0 || local >= to - from) return@LaunchedEffect
        val info = state.layoutInfo
        val vis = info.visibleItemsInfo.firstOrNull { x -> x.index == local }
        if (vis == null || vis.offset < 0 || vis.offset + vis.size > info.viewportEndOffset) state.scrollToItem(maxOf(0, local - 2))
    }
    LazyRow(state = state, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        itemsIndexed(GUIDE_HEAD.subList(from, to)) { k, name ->
            val i = from + k
            val typeName = if (i == 10 && c.gType.isNotEmpty()) GUIDE_TYPES.firstOrNull { it.first == c.gType }?.second else null
            Chip(if (typeName != null) "Type: " + typeName else name,
                active = (i in 7..9 && c.gType.isEmpty() && c.filter == i - 7) || (i == 10 && c.gType.isNotEmpty()),
                cursor = c.gHead && c.gHeadSel == i, onClick = { c.tapGuideHead(i) })
        }
    }
}

/** Full-screen program search: type words, pick a result to jump the guide to it. */
@OptIn(androidx.compose.ui.ExperimentalComposeUiApi::class)
@Composable
fun SearchView(c: Controller) {
    val focus = remember { FocusRequester() }
    val fm = LocalFocusManager.current
    val kb = LocalSoftwareKeyboardController.current
    LaunchedEffect(c.searchZone) {
        if (c.searchZone == 0) {
            try { focus.requestFocus() } catch (_: Exception) {}
            kb?.show()
        } else {
            fm.clearFocus()
            kb?.hide()
        }
    }
    val tf = DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT)
    val state = rememberLazyListState()
    LaunchedEffect(c.searchSel, c.searchHits.size) {
        if (c.searchHits.isNotEmpty()) {
            val first = state.firstVisibleItemIndex
            val last = state.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: first
            if (c.searchSel < first || c.searchSel > last - 1) state.scrollToItem(maxOf(0, c.searchSel - 2))
        }
    }
    Column(
        Modifier.fillMaxSize().background(BG).padding(16.dp)
            .clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) { }
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Find a program", color = FG, fontSize = 24.sp, modifier = Modifier.weight(1f))
            Chip("✕", active = false, cursor = false, onClick = { c.closeSearch() })
        }
        Spacer(Modifier.height(10.dp))
        OutlinedTextField(
            value = c.searchText,
            onValueChange = { c.onSearchText(it) },
            singleLine = true,
            modifier = Modifier.fillMaxWidth().focusRequester(focus),
            textStyle = androidx.compose.ui.text.TextStyle(color = FG, fontSize = 20.sp),
            placeholder = { Text("Title, episode or description", color = DIM) },
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
            keyboardActions = KeyboardActions(onSearch = { c.submitSearch() }),
            colors = androidx.compose.material3.OutlinedTextFieldDefaults.colors(
                focusedTextColor = FG, unfocusedTextColor = FG,
                focusedContainerColor = Color(0xFF20242D), unfocusedContainerColor = Color(0xFF20242D),
                focusedBorderColor = ACCENT, unfocusedBorderColor = DIM,
                cursorColor = ACCENT
            )
        )
        Spacer(Modifier.height(6.dp))
        TextButton(onClick = { c.submitSearch() }) { Text("Search") }
        val words = c.searchText.trim()
        Text(
            when {
                words.isEmpty() -> "Type to search the upcoming programs on every channel."
                c.searchTotal == 0 -> "No upcoming programs match."
                else -> c.searchTotal.toString() + " upcoming program" + (if (c.searchTotal == 1) "" else "s") +
                    (if (c.searchTotal > c.searchHits.size) " (showing the first " + c.searchHits.size + ")" else "")
            },
            color = DIM, fontSize = 14.sp, maxLines = 1
        )
        Spacer(Modifier.height(6.dp))
        LazyColumn(state = state, modifier = Modifier.fillMaxSize()) {
            itemsIndexed(c.searchHits) { i, h ->
                val here = c.searchZone == 1 && c.searchSel == i
                val rec = c.recFor(h.ch.guide, h.p) != null
                Column(
                    Modifier.fillMaxWidth().padding(vertical = 3.dp)
                        .clickable { c.tapSearchHit(i) }
                        .border(BorderStroke(2.dp, if (here) ACCENT else Color.Transparent), RoundedCornerShape(6.dp))
                        .background(PANEL, RoundedCornerShape(6.dp))
                        .padding(horizontal = 14.dp, vertical = 8.dp)
                ) {
                    Text((if (rec) "● " else "") + h.p.title + (if (h.p.sub.isNotEmpty()) " — " + h.p.sub else ""),
                        color = if (rec) Color(0xFFFF6B6B) else FG, fontSize = 18.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(h.ch.guide + " " + h.ch.name + "  ·  " + tf.format(Date(h.p.start * 1000)) + " – " + DateFormat.getTimeInstance(DateFormat.SHORT).format(Date(h.p.end * 1000)) +
                        (if (c.airing(h.p)) "  ·  on now" else ""),
                        color = DIM, fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
    }
}

@Composable
fun RecsScreen(c: Controller) {
    val rows = c.recRows
    val tf = DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT)
    Column(Modifier.fillMaxSize().background(BG).padding(24.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Recordings", color = FG, fontSize = 28.sp, modifier = Modifier.weight(1f))
            val d = c.dvr
            if (d != null && d.totalBytes > 0) Text("%.0f GB free".format(d.freeBytes / 1e9), color = DIM, fontSize = 16.sp)
        }
        val prob = c.dvr?.problem ?: ""
        if (prob.isNotEmpty()) Text("Recording problem: $prob", color = Color(0xFFFFCF8B), fontSize = 15.sp)
        Spacer(Modifier.height(10.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Chip("Recorded", active = c.recTab == 0, cursor = c.recInTabs && c.recTab == 0, onClick = { c.tapRecTab(0) })
            Chip("Scheduled", active = c.recTab == 1, cursor = c.recInTabs && c.recTab == 1, onClick = { c.tapRecTab(1) })
        }
        Spacer(Modifier.height(10.dp))
        if (rows.isEmpty()) {
            Text(if (c.dvr == null) "Loading…" else if (c.recTab == 0) "Nothing recorded yet." else "Nothing scheduled.", color = DIM, fontSize = 18.sp)
        }
        val state = rememberLazyListState()
        LaunchedEffect(c.recCursor, rows.size) {
            if (rows.isNotEmpty()) {
                val first = state.firstVisibleItemIndex
                val last = state.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: first
                if (c.recCursor < first || c.recCursor > last - 1) state.scrollToItem(maxOf(0, c.recCursor - 2))
            }
        }
        LazyColumn(state = state, modifier = Modifier.fillMaxSize()) {
            itemsIndexed(rows) { i, it ->
                val here = !c.recInTabs && c.recCursor == i
                Column(
                    Modifier.fillMaxWidth().padding(vertical = 3.dp)
                        .clickable { c.tapRec(i) }
                        .border(BorderStroke(2.dp, if (here) ACCENT else Color.Transparent), RoundedCornerShape(6.dp))
                        .background(PANEL, RoundedCornerShape(6.dp))
                        .padding(horizontal = 14.dp, vertical = 8.dp)
                ) {
                    val exportText = when (it.export?.state) {
                        "ready" -> "MP4 ready"
                        "running" -> "Exporting " + (it.export?.pct ?: 0) + "%"
                        "queued" -> "Export queued"
                        "failed" -> "Export failed"
                        else -> ""
                    }
                    val status = when (it.status) {
                        "recording" -> "● RECORDING"
                        "scheduled" -> if (it.rule.isNotEmpty()) "Scheduled · Series" else "Scheduled"
                        "failed" -> "Failed"
                        "missed" -> "Missed"
                        else -> listOf(if (it.pos >= 30) "Partly watched" else "", exportText).filter { s -> s.isNotEmpty() }.joinToString(" · ")
                    }
                    Row {
                        Text(it.title, color = FG, fontSize = 19.sp, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                        if (status.isNotEmpty()) Text(status, color = if (it.status == "recording") Color(0xFFFF4D4F) else DIM, fontSize = 14.sp)
                        Text(if (it.status == "done") "⋮" else "✕", color = DIM, fontSize = 18.sp, modifier = Modifier.clickable { c.tapRecDelete(i) }.padding(start = 16.dp, end = 4.dp))
                    }
                    Text(
                        it.guide + " " + it.name + "  ·  " + tf.format(Date((if (it.started > 0) it.started else it.start) * 1000)) +
                            (if (it.sub.isNotEmpty()) "  ·  " + it.sub else "") + (if (it.note.isNotEmpty()) "  ·  " + it.note else ""),
                        color = DIM, fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis
                    )
                }
            }
        }
    }
}

@Composable
fun MainContent(c: Controller) {
    if (c.layer == Layer.MULTI) {
        MultiScreen(c)                        // stays composed under the guide so the tiles keep playing
        if (c.mvGuide) GuideScreen(c)
        return
    }
    if (c.layer == Layer.RECS && !c.fullscreen) { RecsScreen(c); return }
    if (c.layer == Layer.GUIDE && !c.fullscreen) { GuideScreen(c); return }
    if (c.fullscreen) {
        Box(Modifier.fillMaxSize().clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) { c.tapFullscreen() }) {
            MainPlaybackOverlay(c)
            if (c.barVisible) {
                Column(Modifier.align(Alignment.BottomCenter).fillMaxWidth().background(Color(0xCC000000)).padding(24.dp)) {
                    NowTitle(c)
                    Spacer(Modifier.height(12.dp))
                    ControlBar(c, true)
                }
            }
        }
        return
    }
    Row(Modifier.fillMaxSize()) {
        Column(Modifier.width(360.dp).fillMaxHeight().background(PANEL)) {
            Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 12.dp, top = 12.dp, bottom = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                Text("Rooftop TV", color = FG, fontSize = 18.sp, modifier = Modifier.weight(1f))
                Chip("Guide", active = false, cursor = c.section == Section.TOP && c.topSel == TOP_GUIDE, onClick = { c.tapTop(TOP_GUIDE) })
                Spacer(Modifier.width(6.dp))
                Chip("Recordings", active = false, cursor = c.section == Section.TOP && c.topSel == TOP_RECS, onClick = { c.tapTop(TOP_RECS) })
                Spacer(Modifier.width(6.dp))
                Chip("⚙", active = false, cursor = c.section == Section.TOP && c.topSel == TOP_SET, onClick = { c.tapTop(TOP_SET) })
            }
            Row(Modifier.fillMaxWidth().padding(horizontal = 10.dp).padding(bottom = 10.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                FILTER_NAMES.forEachIndexed { i, name ->
                    Box(Modifier.weight(1f), contentAlignment = Alignment.Center) {
                        Chip(name, active = c.filter == i, cursor = c.section == Section.TOP && c.topSel == TOP_FILTER0 + i, onClick = { c.tapTop(TOP_FILTER0 + i) })
                    }
                }
            }
            Box(Modifier.fillMaxWidth().height(1.dp).background(LINE))
            ChannelList(c)
        }
        Column(Modifier.weight(1f).fillMaxHeight().padding(16.dp)) {
            Box(Modifier.fillMaxWidth().weight(1f).onGloballyPositioned { c.videoRect = it.boundsInRoot() }
                .clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) { c.tapVideo() }) {
                MainPlaybackOverlay(c)
            }
            Spacer(Modifier.height(10.dp))
            NowTitle(c)
            Spacer(Modifier.height(10.dp))
            ControlBar(c, c.section == Section.BAR)
        }
    }
}

@Composable
private fun MainPlaybackOverlay(c: Controller) {
    val state = c.liveRecovery
    when {
        state != null -> RecoveryPanel(state, c.liveRecoveryTitle, c.liveRecoveryError, "Back to Guide",
            if (c.fullscreen || c.section == Section.BAR) c.recoverySel else -1,
            { c.retryRecovery() }, { c.backToGuide() })
        c.liveLoading -> Banner("Starting ${c.current.orEmpty()}…")
        c.message.isNotEmpty() -> Banner(c.message)
        c.current == null && c.playMode == PlayMode.LIVE && !c.fullscreen -> Banner("Press OK on a channel to start")
    }
}

@Composable
private fun RecoveryPanel(state: RecoveryState, title: String, error: String, leaveLabel: String, selected: Int,
                          retry: () -> Unit, leave: () -> Unit) {
    val failed = state == RecoveryState.FAILED
    Box(Modifier.fillMaxSize().background(Color(0xFF080B10)), contentAlignment = Alignment.Center) {
        Column(Modifier.padding(12.dp), horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(title, color = FG, fontSize = 17.sp)
            Text(if (failed) error.ifBlank { "The stream did not resume." }
                 else "Connection lost. Attempting to reconnect…", color = DIM, fontSize = 14.sp)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (failed) Chip("Retry", active = false, cursor = selected == 0, onClick = retry)
                Chip(leaveLabel, active = false, cursor = selected == (if (failed) 1 else 0), onClick = leave)
            }
        }
    }
}

/**
 * One PlayerView for the whole app, drawn behind the UI. It is never recreated: fullscreen/windowed only changes its
 * size and position (the windowed rect is reported by a placeholder in the layout), so the video surface stays valid.
 */
@Composable
fun PersistentVideo(c: Controller, unified: Boolean = false, modifier: Modifier = Modifier) {
    val density = LocalDensity.current
    val r = c.videoRect
    val full = c.fullscreen
    val windowed = !full && c.layer == Layer.MAIN && r != null
    val mod = if (windowed && r != null) {
        Modifier.offset { IntOffset(r.left.toInt(), r.top.toInt()) }
            .size(with(density) { r.width.toDp() }, with(density) { r.height.toDp() })
    } else Modifier.fillMaxSize()
    // hidden (not removed) while the guide / recordings screens are showing
    val visible = if (unified) (full || windowed) && c.firstFrame && c.liveRecovery == null &&
        (c.current != null || full && c.playMode == PlayMode.REC)
        else full || windowed
    Box(modifier.then(mod).alpha(if (visible) 1f else 0f)) {
        AndroidView(
            modifier = Modifier.fillMaxSize(),
            factory = { ctx ->
                // Compose supplies the parent and dimensions after creation; no XML parent is attached here.
                (android.view.LayoutInflater.from(ctx).inflate(R.layout.player_view, null, false) as PlayerView).apply {
                    player = c.player
                    isFocusable = false
                    isFocusableInTouchMode = false
                }
            },
            onRelease = { it.player = null },
            update = { v -> if (v.player !== c.player) v.player = c.player }
        )
        DiagnosticsOverlay(c.diagnosticsOverlay && c.foreground && visible, c.player, c.liveDiagnosticsApi, c.current)
    }
}

@Composable
fun Banner(text: String) {
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        Text(text, color = DIM, fontSize = 20.sp)
    }
}

@Composable
fun Chip(text: String, active: Boolean, cursor: Boolean, onClick: (() -> Unit)? = null, danger: Boolean = false) {
    Box(
        Modifier.clip(RoundedCornerShape(16.dp))
            .then(if (onClick != null) Modifier.clickable { onClick() } else Modifier)
            .background(if (active) Color(0xFF2A3A55) else Color(0xFF20242D))
            .border(BorderStroke(2.dp, if (cursor) ACCENT else Color.Transparent), RoundedCornerShape(16.dp))
            .padding(horizontal = 14.dp, vertical = 6.dp)
    ) { Text(text, color = if (danger) Color(0xFFFF6B6B) else FG,
        fontWeight = if (danger) FontWeight.Bold else null, fontSize = 15.sp, maxLines = 1, softWrap = false) }
}

@Composable
fun ChannelList(c: Controller) {
    val state = rememberLazyListState()
    LaunchedEffect(c.cursor, c.visible.size) {
        if (c.visible.isNotEmpty()) {
            val first = state.firstVisibleItemIndex
            val last = state.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: first
            if (c.cursor < first || c.cursor > last - 1) state.scrollToItem(maxOf(0, c.cursor - 3))
        }
    }
    LazyColumn(state = state, modifier = Modifier.fillMaxSize()) {
        itemsIndexed(c.visible) { i, ch ->
            val here = c.section == Section.LIST && c.cursor == i
            val playing = c.current == ch.guide
            val np = c.now(ch.guide)
            Column(Modifier.fillMaxWidth().clickable { c.tapChannel(i) }) {
                Row(
                    Modifier.fillMaxWidth()
                        .background(if (playing) Color(0xFF1D2B40) else Color.Transparent)
                        .border(BorderStroke(2.dp, if (here) ACCENT else Color.Transparent), RoundedCornerShape(4.dp))
                        .padding(horizontal = 14.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Box(Modifier.width(3.dp).height(36.dp).background(if (playing) ACCENT else Color.Transparent))
                    Spacer(Modifier.width(8.dp))
                    Text(ch.guide, color = DIM, fontSize = 16.sp, modifier = Modifier.width(54.dp), maxLines = 1)
                    Column(Modifier.weight(1f)) {
                        Text(ch.name, color = FG, fontSize = 17.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(np?.title ?: " ", color = DIM, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                    if (ch.hd) {
                        Spacer(Modifier.width(6.dp))
                        Box(Modifier.border(BorderStroke(1.dp, LINE), RoundedCornerShape(3.dp)).padding(horizontal = 4.dp)) {
                            Text("HD", color = DIM, fontSize = 11.sp)
                        }
                    }
                }
                Box(Modifier.fillMaxWidth().height(1.dp).background(LINE))
            }
        }
    }
}

@Composable
fun NowTitle(c: Controller) {
    val ri = c.recItem
    if (c.playMode == PlayMode.REC && ri != null) {
        Column {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(ri.title, color = FG, fontSize = 18.sp, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                if (c.timeText.isNotEmpty()) Text(c.timeText, color = DIM, fontSize = 16.sp)
            }
            Text(ri.guide + " " + ri.name + (if (ri.sub.isNotEmpty()) "  ·  " + ri.sub else ""), color = DIM, fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        return
    }
    val g = c.current
    if (g == null) { Text(" ", fontSize = 16.sp); return }
    val ch = c.channels.firstOrNull { it.guide == g }
    val np = c.now(g)
    val tf = DateFormat.getTimeInstance(DateFormat.SHORT)
    Column {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(g + (if (ch != null && ch.name.isNotEmpty()) " " + ch.name else ""), color = FG, fontSize = 18.sp, modifier = Modifier.weight(1f))
            if (c.timeText.isNotEmpty()) Text(c.timeText, color = if (c.timeLive) Color(0xFF4CD964) else DIM, fontSize = 16.sp)
        }
        if (np != null) {
            Text(
                np.title + (if (np.sub.isNotEmpty()) " — " + np.sub else "") + "   " +
                    tf.format(Date(np.start * 1000)) + " – " + tf.format(Date(np.end * 1000)),
                color = DIM, fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis
            )
        }
    }
}

@Composable
fun ControlBar(c: Controller, focused: Boolean) {
    // scrollable (drag with a finger; the d-pad cursor scrolls it automatically) because the tray has more buttons than a phone is wide
    val state = rememberLazyListState()
    LaunchedEffect(c.barSel, focused, c.barButtons.size) {
        val info = state.layoutInfo
        val it = info.visibleItemsInfo.firstOrNull { x -> x.index == c.barSel }
        if (it == null || it.offset < 0 || it.offset + it.size > info.viewportEndOffset) state.scrollToItem(maxOf(0, c.barSel - 2))
    }
    val recording = c.recordingCurrent != null
    LazyRow(state = state, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        itemsIndexed(c.barButtons) { i, name ->
            val label = when (name) {
                "Play/Pause" -> if (c.playing) "Pause" else "Play"
                "Record" -> if (recording) "● REC" else "● Rec"
                "Multiview" -> "Multi"
                "Fullscreen" -> "Full"
                else -> name
            }
            Chip(label, active = name == "CC" && c.ccOn, cursor = focused && c.barSel == i, onClick = { c.tapBar(i) }, danger = name == "Record" && recording)
        }
    }
}


@Composable
fun MultiScreen(c: Controller) {
    Box(Modifier.fillMaxSize().background(Color.Black)) {
        val zoomed = c.mvFullId != null
        BoxWithConstraints(Modifier.fillMaxSize().padding(if (zoomed) 0.dp else 4.dp)) {
            val n = c.mvWins.size
            val gap = 6.dp
            val cols = if (n >= 2) 2 else 1
            val rowsN = if (n >= 3) 2 else 1
            val cw = (maxWidth - gap * (cols - 1)) / cols
            val chh = (maxHeight - gap * (rowsN - 1)) / rowsN
            c.mvWins.forEachIndexed { i, w ->
                key(w.id) {
                    val r = i / cols
                    val col = i % cols
                    val span = n == 3 && i == 2
                    val x = if (span) 0.dp else (cw + gap) * col
                    val wd = if (span) maxWidth else cw
                    val y = (chh + gap) * r
                    val sel = i == c.mvSel
                    val full = c.mvFullId == w.id
                    // full screen: the same tile (and player) grows over the others, which keep playing behind it
                    Box(
                        (if (full) Modifier.zIndex(1f).fillMaxSize().background(Color.Black)
                        else Modifier.offset(x = x, y = y).size(wd, chh).border(BorderStroke(3.dp, if (sel) ACCENT else Color(0xFF262A33))))
                    ) {
                        AndroidView(
                            modifier = Modifier.fillMaxSize(),
                            factory = { ctx ->
                                // Compose owns this tile's parent/dimensions, as in the single player.
                                (android.view.LayoutInflater.from(ctx).inflate(R.layout.player_view, null, false) as PlayerView).apply {
                                    player = w.player
                                    isFocusable = false
                                    isFocusableInTouchMode = false
                                }
                            },
                            update = { v -> if (v.player !== w.player) v.player = w.player }
                        )
                        DiagnosticsOverlay(c.diagnosticsOverlay && c.foreground && w.owner != null, w.player, w.owner?.api, w.owner?.guide)
                        Box(Modifier.fillMaxSize().clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) { c.tapTile(i) })
                        val recovery = w.owner?.notice
                        if (recovery != null) RecoveryPanel(recovery, w.owner?.recoveryTitle.orEmpty(), w.owner?.error.orEmpty(), "Remove", -1,
                            { c.retryRecovery(w) }, { c.leaveRecovery(w) })
                        else if (w.loading) Banner("Starting " + w.guide + "…")
                        else if (w.owner == null) Banner("Stopped")
                        if (sel) {
                            Box(Modifier.align(Alignment.BottomEnd).padding(8.dp)) {
                                Chip(if (w.owner == null) "Start" else "Stop", active = false, cursor = false,
                                    onClick = { c.toggleTilePlayback(w) })
                            }
                        }
                        Row(
                            Modifier.align(Alignment.TopStart).padding(8.dp).clip(RoundedCornerShape(6.dp)).background(Color(0xAA000000)).padding(horizontal = 8.dp, vertical = 3.dp)
                        ) {
                            Text(w.guide + " " + c.chName(w.guide), color = FG, fontSize = 14.sp, maxLines = 1)
                            if (sel) Text("  ♪", color = ACCENT, fontSize = 14.sp)
                            if (w.cc) Text("  CC", color = ACCENT, fontSize = 14.sp)
                        }
                    }
                }
            }
        }
    }
}

@Composable
fun PickerView(c: Controller) {
    val items = c.pickItems
    val state = rememberLazyListState()
    LaunchedEffect(c.pickCursor, items.size) {
        if (items.isNotEmpty()) {
            val first = state.firstVisibleItemIndex
            val last = state.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: first
            if (c.pickCursor < first || c.pickCursor > last - 1) state.scrollToItem(maxOf(0, c.pickCursor - 3))
        }
    }
    Box(Modifier.fillMaxSize().background(Color(0xCC000000)).clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) { c.dismissPicker() }, contentAlignment = Alignment.Center) {
        Column(Modifier.width(460.dp).fillMaxHeight(0.85f).clip(RoundedCornerShape(12.dp)).clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) { }.background(PANEL).border(BorderStroke(1.dp, LINE), RoundedCornerShape(12.dp)).padding(16.dp)) {
            Text(if ((c.picker ?: -1) < 0) "Add a channel" else "Change channel", color = FG, fontSize = 20.sp)
            Spacer(Modifier.height(8.dp))
            LazyColumn(state = state, modifier = Modifier.fillMaxSize()) {
                itemsIndexed(items) { i, ch ->
                    val np = c.now(ch.guide)
                    Column(
                        Modifier.fillMaxWidth()
                            .clickable { c.tapPick(i) }
                            .border(BorderStroke(2.dp, if (i == c.pickCursor) ACCENT else Color.Transparent), RoundedCornerShape(4.dp))
                            .padding(horizontal = 10.dp, vertical = 6.dp)
                    ) {
                        Row {
                            Text(ch.guide, color = DIM, fontSize = 16.sp, modifier = Modifier.width(54.dp))
                            Text(ch.name, color = FG, fontSize = 17.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                        Text(np?.title ?: " ", color = DIM, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                }
            }
        }
    }
}
