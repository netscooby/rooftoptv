package com.netscooby.rooftoptv

/** Saved per installation; quality preferences remain available in Normal mode. */
enum class PlaybackMode(val label: String) {
    NORMAL("Normal"), COMPATIBILITY("Compatibility");
    companion object {
        fun saved(value: String?, television: Boolean): PlaybackMode =
            entries.firstOrNull { it.name == value } ?: if (television) COMPATIBILITY else NORMAL
    }
}
