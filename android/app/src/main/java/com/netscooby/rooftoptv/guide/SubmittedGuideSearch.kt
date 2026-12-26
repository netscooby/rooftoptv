package com.netscooby.rooftoptv.guide

import com.netscooby.rooftoptv.Channel
import com.netscooby.rooftoptv.Program

// Called only by explicit submission, never by draft edits or guide refresh.
internal fun searchSubmittedGuide(schedule: GuideSchedule, channels: List<Channel>, query: String, now: Long): List<Pair<Channel, Program>> {
    val terms = query.trim().split(Regex("\\s+")).filter(String::isNotEmpty)
    if (terms.isEmpty()) return emptyList()
    return channels.asSequence().flatMap { channel ->
        schedule.programs(channel.guide).asSequence().filter { program ->
            program.end > now && terms.all { term ->
                (program.title + " " + program.sub + " " + program.desc).contains(term, ignoreCase = true)
            }
        }.map { channel to it }
    }.sortedWith(compareBy<Pair<Channel, Program>> { it.second.start }.thenBy { it.first.guide }).take(60).toList()
}
