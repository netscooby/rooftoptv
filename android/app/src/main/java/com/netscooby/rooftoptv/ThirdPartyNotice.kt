package com.netscooby.rooftoptv

/** Read the bundled inventory without dropping any upstream license/NOTICE text. */
internal data class ThirdPartyNotice(val coordinate: String, val detail: String) {
    val label get() = coordinate.substringAfter(':').replace(':', ' ')
}

internal fun thirdPartyNotices(text: String): List<ThirdPartyNotice> {
    val sections = text.replace("\r\n", "\n").split(Regex("(?m)^={50}\\n"))
    val texts = sections.drop(1).associate { section ->
        section.substringBefore('\n').trim() to section.substringAfter('\n').trim()
    }
    val coordinate = Regex("(?m)^([^\\s:]+:[^\\s:]+:[^\\s:]+)$")
    val header = sections.first()
    val entries = coordinate.findAll(header).toList()
    return entries.mapIndexed { index, match ->
        val metadata = header.substring(match.range.last + 1,
            entries.getOrNull(index + 1)?.range?.first ?: header.length).trim()
        val references = Regex("(?m)^Text (\\d+) ").findAll(metadata)
            .map { "Text ${it.groupValues[1]}" }.toSet()
        // Artifacts such as AndroidX declare Apache-2.0 in their POM but do not
        // bundle a separate license. Include the shared texts for those entries.
        val applicable = if (references.isEmpty()) texts.values else references.map { key ->
            requireNotNull(texts[key]) { "Missing bundled notice $key" }
        }
        ThirdPartyNotice(match.value, (listOf(metadata) + applicable).joinToString("\n\n"))
    }.groupBy { it.coordinate }.map { (name, entries) ->
        // Multiple runtime artifacts can share a Maven coordinate. Keep their
        // combined attribution material under a single component row.
        ThirdPartyNotice(name, entries.map { it.detail }.distinct().joinToString("\n\n"))
    }.also { require(it.isNotEmpty()) { "No bundled component notices" } }
}
