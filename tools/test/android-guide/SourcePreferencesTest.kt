package com.netscooby.rooftoptv

import android.content.SharedPreferences
import java.lang.reflect.Proxy

fun sourcePreferencesTests() {
    val values = mutableMapOf<String, String>()
    var writes = 0
    val editor = Proxy.newProxyInstance(SharedPreferences.Editor::class.java.classLoader,
        arrayOf(SharedPreferences.Editor::class.java)) { proxy, method, args ->
        when (method.name) {
            "putString" -> { values[args[0] as String] = args[1] as String; proxy }
            "remove" -> { values.remove(args[0]); proxy }
            "apply" -> { writes++; null }
            else -> error(method.name)
        }
    } as SharedPreferences.Editor
    val prefs = Proxy.newProxyInstance(SharedPreferences::class.java.classLoader,
        arrayOf(SharedPreferences::class.java)) { _, method, args ->
        when (method.name) {
            "getString" -> values[args[0]] ?: args[1]
            "edit" -> editor
            else -> error(method.name)
        }
    } as SharedPreferences
    fun store() = SourcePreferences(prefs) // Reopen between operations, as after app restart.
    val primary = "http://192.0.2.10:8108"
    val test = "http://192.0.2.20:8108"
    val moved = "https://example.test:8443"
    check(store().read().isEmpty())
    values["server"] = primary
    check(store().read() == listOf(SavedSource(primary, "")))
    check(writes == 0) // Reading legacy configuration does not rewrite it.
    values["sources"] = "$primary\n$test"
    values["sourceName:$test"] = "Legacy test"
    check(store().read().map { it.name } == listOf("", "Legacy test"))
    check(store().active()?.id == primary && writes == 0)
    values.remove("sources"); values.remove("sourceName:$test")
    store().save(SavedSource(test, "Test"))
    check(values["server"] == primary && store().read().size == 2)
    store().save(SavedSource(test, "Test"), test, activate = true)
    check(values["server"] == test && store().read().size == 2)
    check(store().read().map { it.address } == listOf(primary, test))
    store().save(SavedSource(primary, "Production"), primary, activate = true)
    check(values["server"] == primary && store().read().any { it.name == "Test" })
    store().save(SavedSource(moved, "Renamed test"), test)
    check(store().read().map { it.address }.toSet() == setOf(primary, moved))
    check(store().read().last().id == test && values["sourceAddress:$test"] == moved)
    store().save(SavedSource(moved, "Test again"))
    check(store().read().size == 2 && store().read().last().name == "Test again")
    val before = values.toMap()
    check(runCatching { store().remove(primary) }.isFailure)
    check(values == before)
    store().remove(test)
    check(store().read() == listOf(SavedSource(primary, "Production")))
    check(values["server"] == primary)
    store().save(SavedSource(moved, "Production edited"), primary)
    check(store().read() == listOf(SavedSource(moved, "Production edited", primary)))
    check(store().active()?.address == moved && values["server"] == primary)
    check(store().activeId() == primary) // Save edits configuration without connecting.
    store().save(SavedSource(moved, "Production edited"), primary, activate = true)
    check(values["server"] == moved && store().activeId() == primary)
    check(store().read().size == 1) // The old address does not reappear after an edit.
    store().save(SavedSource(test, "Test"))
    val beforeDuplicate = values.toMap()
    check(runCatching { store().save(SavedSource(test, "Conflict"), primary) }.isFailure)
    check(values == beforeDuplicate)
    store().save(SavedSource(primary, "New entry at the original address"))
    check(store().read().map { it.id }.distinct().size == 3)
    check(store().active()?.address == moved) // Reusing an edited entry's old URL must not steal its ID.
    for (id in listOf(test, primary)) {
        val selected = store().read().first { it.id == id }
        store().save(selected, id, activate = true)
        check(store().active() == selected && values["server"] == selected.address)
        store().save(SavedSource("http://192.0.2.99:8108", "Saved but never connected"))
        check(store().active() == selected) // A later save must not become the startup source.
    }
    println("PASS launch selection restores the last successfully connected source in both directions, independent of later saves")
    check(SourcePreferences.address(" 192.0.2.10:8108/ ") == primary)
    check(SourcePreferences.address("https://example.test:8443/") == moved)
    listOf("", "http://", "ftp://example.test", "http://bad host", "http://example.test:0",
        "http://example.test:65536", "http://user:secret@example.test", "http://example.test/?token=x",
        "http://example.test/#fragment", "http://example.test\nhttp://other.test").forEach { invalid ->
        check(runCatching { SourcePreferences.address(invalid) }.isFailure) { invalid }
    }
    println("PASS old source-list migration, stable IDs, save without connecting, active address edits, switching, duplicate protection, deletion and URL validation")
}
