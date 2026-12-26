package com.netscooby.rooftoptv.guide

import com.netscooby.rooftoptv.DvrItem

internal fun DvrItem.hasDvrIssue(): Boolean = when (status) {
    "failed", "missed" -> true
    "done" -> {
        val reason = note.trim()
        reason.startsWith("stopped early:", ignoreCase = true) ||
            reason.equals("could not reach the tuner", ignoreCase = true) ||
            reason.equals("could not confirm FFmpeg exit", ignoreCase = true) ||
            reason.startsWith("ffmpeg kept failing", ignoreCase = true) ||
            reason.startsWith("recording error:", ignoreCase = true)
    }
    else -> false
}
