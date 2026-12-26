package com.netscooby.rooftoptv

import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

class HttpError(val code: Int, message: String, val reason: String = "") : Exception(message)
data class WatchHealth(val alive: Boolean, val reason: String)

data class TunerStream(
    val guide: String, val name: String, val generation: String, val multiview: Boolean,
    val alive: Boolean, val starting: Boolean, val recordingActive: Boolean, val viewerCount: Int,
) {
    val canRelease: Boolean get() = alive && !starting && !recordingActive && guide.isNotBlank() && generation.isNotBlank()
}

data class Channel(val guide: String, val name: String, val hd: Boolean, val fav: Boolean, val icon: String = "")
/** n: 1 = new episode, 2 = repeat, 0 = unknown (from the guide) */
data class Program(val start: Long, val end: Long, val title: String, val sub: String, val desc: String, val n: Int = 0, val c: String = "")
/** The guide as downloaded; [updated] is the server's version stamp (used to skip re-downloading an unchanged guide). */
class GuideData(val updated: Long, val channels: Map<String, List<Program>>, val icons: Map<String, String> = emptyMap())

/** state: queued, running, failed or ready (null on the item = never exported). url / bytes / name are set when ready. */
data class ExportInfo(val state: String, val pct: Int, val url: String, val bytes: Long, val name: String, val note: String)
data class CommercialInfo(val state: String, val count: Int = 0, val analysisState: String = "")
data class CommercialMarker(val id: String, val start: Double, val end: Double)

data class DvrItem(
    val id: String, val guide: String, val name: String, val title: String, val sub: String, val desc: String,
    val status: String, val note: String, val start: Long, val end: Long, val started: Long, val pos: Double,
    val bytes: Long, val url: String, val ps: Double, val rule: String = "", val export: ExportInfo? = null,
    val durationSeconds: Long = 0, val cancelRequested: Boolean = false,
    val commercial: CommercialInfo? = null,
)
/** A series recording rule (kwText = the "must also contain" keywords, set on the web UI). */
data class Series(val id: String, val title: String, val newOnly: Boolean, val guide: String, val kwText: String, val post: Int,
                  val enabled: Boolean, val upcoming: Int, val recorded: Int)
data class Dvr(val items: List<DvrItem>, val freeBytes: Long, val totalBytes: Long, val problem: String, val series: List<Series> = emptyList())

fun DvrItem.exportStatus(): String = "Export: " + when (export?.state) {
    "ready" -> "Ready to download"
    "queued" -> "Queued"
    "running" -> "Processing ${export.pct}%"
    "failed" -> "Failed · ${export.note}"
    else -> "Not exported"
}

fun DvrItem.commercialStatus(): String {
    val info = commercial ?: return "Commercial analysis: Unavailable"
    val labels = mapOf("queued" to "Queued", "running" to "Processing", "paused" to "Paused", "failed" to "Failed", "cancelled" to "Canceled", "not_analyzed" to "Not analyzed")
    val text = if (info.state == "ready") "Complete · ${info.count} commercial blocks" else labels[info.state] ?: "Unavailable"
    val retained = if (info.state == "ready" && info.analysisState.isNotBlank() && info.analysisState != "ready")
        " · Reanalysis: ${labels[info.analysisState] ?: info.analysisState}" else ""
    return "Commercial analysis: $text$retained"
}

fun DvrItem.readiness(): String = listOfNotNull(
    "⬇ Download ready".takeIf { export?.state == "ready" },
    "✓ Commercials analyzed".takeIf { commercial?.state == "ready" },
).joinToString(" · ")

/** Thin client for the rooftoptv server API (see server/server.py). All calls block: run them on Dispatchers.IO. */
class Api(base: String, val sid: String, @Volatile var playbackMode: PlaybackMode = PlaybackMode.NORMAL) {
    val base: String = base.trim().trimEnd('/')
    private var boot = ""
    private var generation = ""
    private var attachment = ""
    private var source = ""
    @Volatile var pendingQuality: String? = null
        private set
    private var fullPlaylist = ""
    private var tilePlaylist = ""
    private var fullManifest = ""
    private var tileManifest = ""
    private var qualityReady = false
    @Volatile var watchCalls: Int = 0
        private set
    val sessionIdentityHash: Int get() = listOf(boot, generation, attachment).hashCode()
    val brokered: Boolean get() = source.isNotEmpty()
    val recordingBacked: Boolean get() = source == "recording"
    fun playbackOwner(recover: Boolean = false): Api =
          Api(base, java.util.UUID.randomUUID().toString().replace("-", "").take(16), playbackMode).also {
            if (recover) it.generation = generation
        }

    fun captureIdentity(): String? = if (boot.isNotEmpty() && generation.isNotEmpty()) "$boot/$source/$generation" else null
    fun diagnosticIdentity(): String = "viewer=$sid boot=$boot generation=$generation lease=$attachment source=$source"
    fun url(path: String): String = base + path

    private fun call(method: String, path: String, body: String? = null, timeoutMs: Int = 70000, releaseAction: Boolean = false): String {
        val c = URL(base + path).openConnection() as HttpURLConnection
        try {
            c.requestMethod = method
            if (releaseAction) c.setRequestProperty("X-RooftopTV-Action", "release")
            c.connectTimeout = 8000
            c.readTimeout = timeoutMs
            if (body != null) {
                c.doOutput = true
                c.setRequestProperty("Content-Type", "application/json")
                c.outputStream.use { it.write(body.toByteArray()) }
            }
            val code = c.responseCode
            val stream = if (code in 200..299) c.inputStream else c.errorStream
            val text = stream?.bufferedReader()?.use { it.readText() } ?: ""
            if (code !in 200..299) {
                val error = runCatching { JSONObject(text) }.getOrNull()
                throw HttpError(code, error?.optString("error", text) ?: text.ifBlank { "HTTP $code" },
                    error?.optString("reason", "").orEmpty())
            }
            return text
        } finally {
            c.disconnect()
        }
    }

    fun info(): JSONObject = JSONObject(call("GET", "/api/info", timeoutMs = 8000))

    fun status(): JSONObject = JSONObject(call("GET", "/api/status", timeoutMs = 8000))

    fun tunerDiagnostics(guide: String): JSONObject? =
        JSONObject(call("GET", "/api/diagnostics", timeoutMs = 4000)).optJSONObject("channels")?.optJSONObject(guide)

    fun releaseTuner(stream: TunerStream): Int {
        check(stream.canRelease)
        val guide = java.net.URLEncoder.encode(stream.guide, "UTF-8")
        val generation = java.net.URLEncoder.encode(stream.generation, "UTF-8")
        val mv = if (stream.multiview) 1 else 0
        val result = JSONObject(call("POST", "/api/release-tuner?guide=$guide&generation=$generation&mv=$mv",
            timeoutMs = 15000, releaseAction = true))
        check(result.optBoolean("ok")) { result.optString("error", "Release Tuner failed") }
        return result.optInt("viewers")
    }

    fun lineup(): List<Channel> {
        val a = JSONArray(call("GET", "/api/lineup", timeoutMs = 15000))
        val out = ArrayList<Channel>()
        for (i in 0 until a.length()) {
            val o = a.getJSONObject(i)
            out.add(Channel(o.getString("guide"), o.optString("name"), o.optBoolean("hd"), o.optBoolean("fav")))
        }
        out.sortBy { it.guide.toDoubleOrNull() ?: 9999.0 }
        return out
    }

    /** Downloads the guide, or returns null when the server still has the version [since] (a tiny reply instead of several MB). */
    fun guide(since: Long = 0): GuideData? {
        val root = JSONObject(call("GET", "/api/guide" + (if (since > 0) "?since=$since" else ""), timeoutMs = 30000))
        if (root.optBoolean("unchanged", false)) return null
        val ch = root.optJSONObject("channels") ?: return GuideData(root.optLong("updated", 0), emptyMap())
        val out = HashMap<String, List<Program>>()
        val keys = ch.keys()
        while (keys.hasNext()) {
            val k = keys.next()
            val a = ch.getJSONArray(k)
            val l = ArrayList<Program>()
            for (i in 0 until a.length()) {
                val o = a.getJSONObject(i)
                l.add(Program(o.getLong("s"), o.getLong("e"), o.optString("t"), o.optString("st"), o.optString("d"), o.optInt("n", 0), o.optString("c")))
            }
            out[k] = l
        }
        val stations = root.optJSONObject("stations")
        val icons = mutableMapOf<String, String>()
        stations?.keys()?.forEach { number -> stations.optJSONObject(number)?.optString("icon")?.takeIf { it.isNotBlank() }?.let { icons[number] = it } }
        return GuideData(root.optLong("updated", 0), out, icons)
    }

    private fun playbackPath(action: String, guide: String, mv: Boolean, prompt: Boolean = false,
                             requestId: String = "", includeAttachment: Boolean = true): String =
        "/api/$action/$guide?sid=$sid&broker=1" + (if (mv) "&mv=1" else "") +
            (if (action == "ping") "&lease=1" else "") +
            (if (includeAttachment && generation.isNotEmpty()) "&generation=$generation" else "") +
            (if (includeAttachment && attachment.isNotEmpty()) "&attachment=$attachment" else "") +
            (if (requestId.isNotEmpty()) "&request=$requestId" else "") +
            (if (prompt) "&prompt=1" else "")

    /** Starts or joins a live or recording-backed channel session. */
    fun watch(guide: String, mv: Boolean, requestId: String): String {
        watchCalls++
        val r = JSONObject(call("POST", playbackPath("watch", guide, mv, requestId = requestId)))
        boot = r.optString("boot_id", "")
        generation = r.optString("generation", "")
        attachment = r.optString("lease_id", "")
        source = r.optString("source", "")
        fullPlaylist = r.optString("full_playlist", "")
        tilePlaylist = r.optString("multiview_playlist", "")
        val compatibility = playbackMode == PlaybackMode.COMPATIBILITY
        fullManifest = r.optString(if (compatibility) "full_compatibility_playlist" else "full_quality_manifest", "")
        tileManifest = r.optString(if (compatibility) "multiview_compatibility_playlist" else "multiview_quality_manifest", "")
        val limited = if (mv) tileManifest else fullManifest
        val multivariant = if (compatibility) limited.takeIf { r.optBoolean("compatibility_ready", false) }.orEmpty()
                           else r.optString("multivariant", "")
        qualityReady = multivariant.isNotBlank()
        // Compatibility may discover a one-video caption master, never the ABR ladder.
        pendingQuality = (if (compatibility) limited else r.optString("quality_manifest", ""))
            .takeIf { it.isNotBlank() && multivariant.isBlank() }
        return multivariant.ifBlank { r.getString("playlist") } + "?boot=" + boot + "&generation=" + generation + "&fresh=" + System.nanoTime()
    }

    /** A late master is a media capability update, never another Watch or tuner request. */
    fun discoverQuality(): String? {
        val path = pendingQuality ?: return null
        if (!path.startsWith("/hls/") && !path.startsWith("/rec/")) return null
        val body = call("GET", path, timeoutMs = 2000)
        if (!body.startsWith("#EXTM3U") || !body.contains("#EXT-X-STREAM-INF:")) return null
        if (pendingQuality != path) return null // a layout change superseded this in-flight probe
        pendingQuality = null
        qualityReady = true
        return path
    }

    /** Same capture/lease/timeline; layouts expose different subsets of its ladder. */
    fun layoutPath(multiview: Boolean, current: String): String {
        val manifest = if (multiview) tileManifest else fullManifest
        if (manifest.isBlank()) return current
        pendingQuality = manifest.takeUnless { qualityReady }
        val path = if (qualityReady) manifest else if (multiview) tilePlaylist else fullPlaylist
        return url(path) + "?boot=" + boot + "&generation=" + generation + "&fresh=" + System.nanoTime()
    }

    fun ping(guide: String, mv: Boolean = false): WatchHealth {
        val r = JSONObject(call("POST", playbackPath("ping", guide, mv), timeoutMs = 8000))
        val alive = r.optBoolean("alive", true) && (boot.isEmpty() || r.optString("boot_id", boot) == boot) &&
            (generation.isEmpty() || r.optString("generation", generation) == generation)
        return WatchHealth(alive, r.optString("reason", ""))
    }

    fun stop(guide: String, mv: Boolean = false, prompt: Boolean = false, requestId: String = "") {
        call("POST", playbackPath("stop", guide, mv, prompt, requestId), timeoutMs = 8000)
    }

    fun cancelWatch(guide: String, mv: Boolean, requestId: String) {
        call("POST", playbackPath("stop", guide, mv, prompt = true, requestId = requestId,
            includeAttachment = false), timeoutMs = 8000)
    }

    fun dvr(): Dvr {
        val o = JSONObject(call("GET", "/api/dvr", timeoutMs = 15000))
        val a = o.optJSONArray("items") ?: JSONArray()
        val l = ArrayList<DvrItem>()
        for (i in 0 until a.length()) {
            val x = a.getJSONObject(i)
            val ex = x.optJSONObject("export")
            l.add(DvrItem(
                x.getString("id"), x.optString("guide"), x.optString("name"), x.optString("title"), x.optString("sub"),
                x.optString("desc"), x.optString("status"), x.optString("note"),
                x.optDouble("start", 0.0).toLong(), x.optDouble("end", 0.0).toLong(), x.optDouble("started", 0.0).toLong(),
                x.optDouble("pos", 0.0), x.optLong("bytes", 0), x.optString("url"), x.optDouble("ps", 0.0), x.optString("rule"),
                if (ex == null) null else ExportInfo(ex.optString("state"), ex.optInt("pct", 0), ex.optString("url"), ex.optLong("bytes", 0), ex.optString("name"), ex.optString("note")),
                x.optLong("dur", 0), x.optBoolean("cancel_requested", false),
                x.optJSONObject("commercial")?.let { CommercialInfo(it.optString("state"), it.optInt("marker_count"), it.optString("analysis_state")) },
            ))
        }
        val d = o.optJSONObject("disk")
        val prob = if (o.isNull("problem")) "" else o.optString("problem")
        val sl = ArrayList<Series>()
        val sa = o.optJSONArray("series") ?: JSONArray()
        for (i in 0 until sa.length()) {
            val x = sa.getJSONObject(i)
            sl.add(Series(x.getString("id"), x.optString("title"), x.optBoolean("new_only"), x.optString("guide"), x.optString("kwtext"),
                x.optInt("post", 0), x.optBoolean("enabled", true), x.optInt("upcoming", 0), x.optInt("recorded", 0)))
        }
        return Dvr(l, d?.optLong("free", 0) ?: 0, d?.optLong("total", 0) ?: 0, prob, sl)
    }

    /** Records a program. When [now] is true recording starts immediately (program already on air). */
    fun record(guide: String, p: Program, postMin: Int, now: Boolean): String {
        val r = requestRecording(guide, p, postMin, now)
        return if (r.optBoolean("existing")) "Already scheduled" else if (now) "Recording started" else "Recording scheduled"
    }

    fun scheduleGuideProgram(guide: String, program: Program, postMin: Int): String {
        val response = requestRecording(guide, program, postMin, now = false)
        val item = response.optJSONObject("item")
        return when {
            item?.optString("status") == "recording" -> "Recording · ${program.title}"
            response.optBoolean("existing") -> "Already scheduled · ${program.title}"
            else -> "Scheduled · ${program.title}"
        }
    }

    private fun requestRecording(guide: String, p: Program, postMin: Int, now: Boolean): JSONObject {
        val b = JSONObject()
        b.put("guide", guide); b.put("ps", p.start); b.put("pe", p.end)
        b.put("t", p.title); b.put("st", p.sub); b.put("d", p.desc)
        b.put("post", postMin); b.put("now", now)
        return JSONObject(call("POST", "/api/dvr/record", b.toString(), 15000))
    }

    /** Adds a series rule using the server matcher. Returns a short message for a toast. */
    fun seriesAdd(title: String, newOnly: Boolean, guide: String, postMin: Int, keywords: String = ""): String {
        val b = JSONObject()
        b.put("title", title); b.put("new_only", newOnly); b.put("guide", guide); b.put("post", postMin)
        if (keywords.isNotBlank()) b.put("kw", keywords.trim())
        val r = JSONObject(call("POST", "/api/series/add", b.toString(), 30000))
        val n = r.optJSONObject("scan")?.optInt("added", 0) ?: 0
        return "Series added: " + title.ifBlank { keywords.trim() } + " · " + (if (n > 0) "$n scheduled" else "nothing upcoming yet")
    }
    fun seriesDelete(id: String) { call("POST", "/api/series/delete/$id", timeoutMs = 15000) }
    fun setSeriesEnabled(id: String, enabled: Boolean): String {
        val rule = dvr().series.firstOrNull { it.id == id } ?: error("Series no longer exists")
        if (rule.enabled == enabled) return if (enabled) "Series already enabled" else "Series already paused"
        val response = JSONObject(call("POST", "/api/series/toggle/$id", timeoutMs = 30000)).getJSONObject("series")
        return if (response.optBoolean("enabled", true)) "Series enabled" else "Series paused"
    }

    fun extendRec(id: String, minutes: Int) { call("POST", "/api/dvr/extend/$id?min=$minutes", timeoutMs = 15000) }
    fun cancelRec(id: String) { call("POST", "/api/dvr/cancel/$id", timeoutMs = 15000) }
    fun deleteRec(id: String) { call("POST", "/api/dvr/delete/$id", timeoutMs = 15000) }
    fun commercialMarkers(id: String): List<CommercialMarker> {
        val data = JSONObject(call("GET", "/api/dvr/commercials/$id", timeoutMs = 15000))
        val markers = data.optJSONArray("markers") ?: return emptyList()
        return (0 until markers.length()).mapNotNull { i ->
            val b = markers.optJSONObject(i) ?: return@mapNotNull null
            val start = b.optDouble("start", Double.NaN)
            val end = b.optDouble("end", Double.NaN)
            val key = b.optString("id")
            if (key.isBlank() || !start.isFinite() || !end.isFinite() || start < 0 || end <= start) null
            else CommercialMarker(key, start, end)
        }
    }

    fun exportStart(id: String) { call("POST", "/api/dvr/export/$id", timeoutMs = 15000) }
    fun exportRemove(id: String) { call("POST", "/api/dvr/export-remove/$id", timeoutMs = 15000) }
    fun rping(id: String, posSec: Double) { call("POST", "/api/rping/$id?sid=$sid&pos=$posSec", timeoutMs = 8000) }
    fun rstop(id: String) { call("POST", "/api/rstop/$id?sid=$sid", timeoutMs = 8000) }
}
