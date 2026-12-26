package com.netscooby.rooftoptv

import android.content.SharedPreferences
import java.net.URI
import java.util.UUID

internal data class SavedSource(val address: String, val name: String, val id: String = address) {
    val label: String get() = name.ifBlank { address }
}

/** Stable IDs allow editing an active address without reconnecting until Connect is chosen. */
internal class SourcePreferences(private val prefs: SharedPreferences) {
    fun activeId(): String? = prefs.getString("activeSource", null) ?: prefs.getString("server", null)
    fun active(): SavedSource? = read().firstOrNull { it.id == activeId() }

    fun read(): List<SavedSource> {
        val ids = prefs.getString("sources", "").orEmpty().lines().filter(String::isNotBlank).toMutableList()
        prefs.getString("server", null)?.let { if (activeId() !in ids && it !in ids) ids.add(0, it) }
        return ids.distinct().map { SavedSource(prefs.getString("sourceAddress:$it", it) ?: it,
            prefs.getString("sourceName:$it", "").orEmpty(), it) }
    }

    fun save(source: SavedSource, original: String? = null, activate: Boolean = false) {
        val previous = read()
        val index = previous.indexOfFirst { if (original != null) it.id == original else it.address == source.address }
        val id = previous.getOrNull(index)?.id ?: if (previous.any { it.id == source.id }) UUID.randomUUID().toString() else source.id
        val saved = source.copy(id = id)
        require(previous.none { it.id != saved.id && it.address == saved.address }) { "That server address is already saved." }
        val sources = previous.toMutableList()
        if (index < 0) sources.add(saved) else sources[index] = saved
        val editor = prefs.edit().putString("sources", sources.joinToString("\n") { it.id })
            .putString("sourceName:${saved.id}", saved.name.trim())
            .putString("sourceAddress:${saved.id}", saved.address)
        activeId()?.let { editor.putString("activeSource", it) }
        if (activate) editor.putString("server", saved.address).putString("activeSource", saved.id)
        editor.apply()
    }

    fun remove(id: String) {
        require(id != activeId()) { "Switch sources before deleting the active source." }
        prefs.edit().putString("sources", read().filterNot { it.id == id }.joinToString("\n") { it.id })
            .remove("sourceName:$id").remove("sourceAddress:$id").apply()
    }

    companion object {
        fun address(text: String): String {
            val input = text.trim()
            val uri = try { URI(if ("://" in input) input else "http://$input") }
                catch (_: Exception) { throw IllegalArgumentException("Enter a valid server address.") }
            require(uri.scheme?.lowercase() in listOf("http", "https") && !uri.host.isNullOrBlank() &&
                uri.rawUserInfo == null && uri.rawQuery == null && uri.rawFragment == null &&
                (uri.port == -1 || uri.port in 1..65535)) {
                "Use an HTTP or HTTPS server address without credentials, a query, or a fragment."
            }
            return uri.toString().trimEnd('/')
        }
    }
}
