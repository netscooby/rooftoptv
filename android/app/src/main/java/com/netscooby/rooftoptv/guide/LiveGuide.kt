package com.netscooby.rooftoptv.guide

import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import com.netscooby.rooftoptv.Controller
import com.netscooby.rooftoptv.GuideData

@Composable
internal fun rememberLiveGuide(c: Controller): GuideSchedule {
    val guide = c.guide
    val channels = c.channels.toList()
    val schedule = remember(channels, guide) { GuideSchedule(channels, GuideData(0, guide)) }
    val dvr = c.dvr
    return remember(schedule, dvr) {
        val recordings = dvr?.items.orEmpty().mapNotNull { item ->
            val status = when (item.status) {
                "recording" -> RecordingStatus.RECORDING
                "scheduled" -> RecordingStatus.SCHEDULED
                else -> return@mapNotNull null
            }
            val program = schedule.programs(item.guide).firstOrNull { it.start == item.ps.toLong() }
                ?: return@mapNotNull null
            GuideSelection(item.guide, program.key) to status
        }.toMap()
        schedule.withPlayback(null, recordings)
    }
}
