package com.netscooby.rooftoptv.phone

import android.net.Uri
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import com.netscooby.rooftoptv.Controller
import com.netscooby.rooftoptv.TunerStream
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject

private fun JSONObject.rows(name: String): List<JSONObject> {
    val array = optJSONArray(name) ?: return emptyList()
    return List(array.length(), array::getJSONObject)
}

@Composable
internal fun PhoneStatus(c: Controller, menu: PhoneMenuActions? = null, onBack: () -> Unit = {}) {
    val api = c.api ?: return
    var status by remember(api) { mutableStateOf<JSONObject?>(null) }
    var error by remember(api) { mutableStateOf("") }
    var result by remember(api) { mutableStateOf("") }
    var refresh by remember(api) { mutableIntStateOf(0) }
    var confirm by remember(api) { mutableStateOf<TunerStream?>(null) }
    var releasing by remember(api) { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    LaunchedEffect(api, refresh, c.foreground) {
        if (!c.foreground) return@LaunchedEffect
        while (true) {
            try {
                status = withContext(Dispatchers.IO) { api.status() }
                error = ""
            } catch (e: CancellationException) { throw e }
            catch (e: Exception) { error = e.message ?: "Server unavailable" }
            delay(5_000)
        }
    }

    val streams = status?.rows("sessions").orEmpty().map { row ->
        TunerStream(row.optString("guide"), row.optString("name"), row.optString("generation"),
            row.optBoolean("multiview"), row.optBoolean("alive"), row.optBoolean("starting"),
            row.optBoolean("recording_active", true), row.rows("viewers").size) to row.rows("viewers")
    }
    val releaseAllowed = status?.optBoolean("admin_ssh_only", true) == false ||
        Uri.parse(api.base).host in setOf("localhost", "127.0.0.1")
    val tuners = status?.optJSONObject("tuners")
    Column(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background)) {
        if (menu != null) PhonePageHeader(PhonePage.STATUS, menu) { refresh++ }
        else Row {
            Text("Status", Modifier.weight(1f), style = MaterialTheme.typography.titleLarge)
            TextButton(onBack) { Text("Back to Guide") }
        }
        LazyColumn(contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            item {
                if (tuners != null) Text("Tuners ${tuners.optInt("used")} / ${tuners.optInt("total")}",
                    style = MaterialTheme.typography.titleMedium)
                if (status == null && error.isBlank()) Text("Loading status…")
                if (error.isNotBlank()) Text("Status unavailable · $error", color = MaterialTheme.colorScheme.error)
                status?.takeUnless { it.isNull("problem") }?.optString("problem")?.takeIf(String::isNotBlank)?.let {
                    Text(it, color = MaterialTheme.colorScheme.error)
                }
                if (result.isNotBlank()) Text(result)
                if (status != null && !releaseAllowed) Text("Release Tuner is available through local access or an SSH tunnel.")
            }
            item { StatusHeading("Live streams") }
            if (streams.isEmpty()) item { Text("No live streams") }
            items(streams) { (stream, viewers) ->
                Column {
                    Text("${stream.guide} ${stream.name} · ${if (stream.multiview) "Multiview" else "Live"}")
                    val playbackState = when {
                        stream.recordingActive -> "Recording protected"
                        stream.starting -> "Starting"
                        !stream.alive -> "Stopped"
                        else -> "${stream.viewerCount} viewers"
                    }
                    Text(playbackState, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    viewers.forEach { viewer -> Text("${viewer.optString("ip")} · ${viewer.optInt("idle")}s ago") }
                    if (releaseAllowed && stream.canRelease) {
                        TextButton({ confirm = stream }, enabled = !releasing && error.isBlank()) { Text("Release Tuner") }
                    }
                }
                HorizontalDivider()
            }
            for ((key, heading) in listOf("playbacks" to "Recording viewers", "recordings" to "Recording activity", "upcoming" to "Scheduled recordings")) {
                item { StatusHeading(heading) }
                val rows = status?.rows(key).orEmpty()
                if (rows.isEmpty()) item { Text("None") }
                items(rows) { row ->
                    Text(listOf(row.optString("title"), row.optString("guide"), row.optString("name"),
                        row.optString("ip")).filter(String::isNotBlank).joinToString(" · "))
                    val stamp = row.optLong(if (key == "recordings") "ends" else "start")
                    if (stamp > 0) Text("${if (key == "recordings") "Ends" else "Starts"} ${dayAndTime(stamp)}")
                }
            }
        }
    }
    confirm?.let { requested ->
        val fresh = streams.firstOrNull { (stream, _) ->
            stream.generation == requested.generation && stream.guide == requested.guide && stream.multiview == requested.multiview
        }?.first
        PhoneDvrDialog("Release tuner reservation", { confirm = null }) {
            Text("Release ${requested.guide} ${requested.name}? ${fresh?.viewerCount ?: requested.viewerCount} viewer(s) may be interrupted.")
            if (fresh?.canRelease != true) Text("This stream is no longer available for release.")
            TextButton({ confirm = null }) { Text("Cancel") }
            Button({
                val target = fresh ?: return@Button
                confirm = null
                releasing = true
                scope.launch {
                    try {
                        val viewers = withContext(Dispatchers.IO) { api.releaseTuner(target) }
                        result = "Released ${target.guide} · $viewers viewer(s) affected"
                    } catch (e: CancellationException) { throw e }
                    catch (e: Exception) { result = "Could not release ${target.guide} · ${e.message ?: "Server unavailable"}" }
                    finally {
                        releasing = false
                        refresh++
                    }
                }
            }, enabled = fresh?.canRelease == true && releaseAllowed && error.isBlank() && !releasing) { Text("Release Tuner") }
        }
    }
}

@Composable
private fun StatusHeading(label: String) {
    Text(label, style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(top = 8.dp))
}

@Composable
internal fun PhoneSettings(c: Controller, menu: PhoneMenuActions) {
    val context = LocalContext.current
    val version = remember(context) {
        runCatching { context.packageManager.getPackageInfo(context.packageName, 0).versionName }.getOrNull() ?: "Unknown"
    }
    Column(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background)) {
        PhonePageHeader(PhonePage.SETTINGS, menu)
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(c.api?.base.orEmpty(), style = MaterialTheme.typography.titleMedium)
            Text("Rooftop TV app $version", style = MaterialTheme.typography.bodyMedium)
            TextButton(c::changeUnifiedServer) { Text("Sources") }
            TextButton(c::openPhoneSettings) { Text("App settings") }
        }
    }
}
