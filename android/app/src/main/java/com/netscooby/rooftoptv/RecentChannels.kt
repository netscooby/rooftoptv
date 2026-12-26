package com.netscooby.rooftoptv

// Includes the last successful channel plus at most five previous channels.
internal fun rememberSuccessfulChannel(history: List<String>, channel: String): List<String> =
    (listOf(channel) + history).filter(String::isNotBlank).distinct().take(6)
internal fun previousChannels(history: List<String>, current: String?): List<String> =
    history.filter { it != current }.distinct().take(5)
