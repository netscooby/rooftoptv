package com.netscooby.rooftoptv

fun main() {
    var history = emptyList<String>()
    for (channel in listOf("5.1", "7.1", "5.1")) history = rememberSuccessfulChannel(history, channel)
    check(previousChannels(history, "5.1") == listOf("7.1"))
    history = rememberSuccessfulChannel(history, "5.1")
    check(history == listOf("5.1", "7.1"))
    for (channel in listOf("9.1", "11.1", "13.1", "15.1", "17.1")) history = rememberSuccessfulChannel(history, channel)
    check(history.size == 6)
    check(previousChannels(history, "17.1") == listOf("15.1", "13.1", "11.1", "9.1", "5.1"))
    check(previousChannels(history, "unknown").size == 5)
    check(rememberSuccessfulChannel(history, "") == history)
    println("PASS successful Recent Channels: A/B/A, deduplication, omitted current and five previous")
}
