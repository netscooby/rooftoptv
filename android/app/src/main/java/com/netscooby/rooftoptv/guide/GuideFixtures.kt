package com.netscooby.rooftoptv.guide

import com.netscooby.rooftoptv.Channel
import com.netscooby.rooftoptv.GuideData
import com.netscooby.rooftoptv.Program

internal fun guideFixtures(now: Long, stress: Boolean = false): GuideSchedule {
    val names = listOf("WTVR", "WTVR 2", "WPTN", "KLMN", "KQED", "WREN", "WETA", "WSPT",
        "WHME", "WCLT", "WKRN", "WMTN", "WRCV", "WPLY", "KQTV", "WCTV", "WVBH", "WTWN")
    val titles = listOf("Morning Edition", "City Kitchen", "Coast to Coast", "Live from Studio A",
        "Earth in Focus", "The Newsroom", "The Makers", "Classic Matchday", "Daybreak",
        "Around the World", "Market Watch", "The Open Road", "Studio Sessions")
    val descriptions = listOf("Local headlines, a look at the morning commute, and the stories shaping the day ahead.",
        "A closer look at the people, places, and ideas behind today's stories.",
        "Interviews, reports, and highlights from across the region.")
    val channels = names.mapIndexed { index, name ->
        Channel(if (index == 1) "5.2" else (if (index == 0) 5 else index + 5).toString() + ".1",
            name, hd = index != 1, fav = index % 3 == 0)
    } + if (stress) (24..149).map { Channel("$it.1", "Stress Channel $it", hd = true, fav = false) } else emptyList()
    val origin = halfHour(now)
    val guide = channels.dropLast(1).mapIndexed { row, channel ->
        var time = origin - 2 * 86400 - 900L * (row % 3)
        var slot = 0
        channel.guide to buildList {
            while (time < origin + 7 * 86400) {
                val duration = HALF_HOUR * (if ((slot + row) % 4 == 0) 2 else 1)
                val current = now in time until time + duration
                add(Program(time, time + duration, titles[if (current) row % titles.size else (slot + row) % titles.size],
                    "", descriptions[(row + if (current) 0 else slot) % descriptions.size]))
                time += duration
                slot++
            }
        }
    }.toMap()
    val recording = guide.getValue("7.1").first { now in it.start until it.end }
    val scheduled = guide.getValue("8.1").first { it.start > now }
    return GuideSchedule(channels, GuideData(now, guide), playing = "5.1", recordings = mapOf(
        GuideSelection("7.1", recording.key) to RecordingStatus.RECORDING,
        GuideSelection("8.1", scheduled.key) to RecordingStatus.SCHEDULED,
    ))
}
