package com.netscooby.rooftoptv.guide

import com.netscooby.rooftoptv.Channel
import com.netscooby.rooftoptv.GuideData
import com.netscooby.rooftoptv.Program
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId

internal const val HALF_HOUR = 1800L
internal fun halfHour(time: Long) = Math.floorDiv(time, HALF_HOUR) * HALF_HOUR

internal data class ProgramKey(val start: Long, val end: Long, val title: String)
internal val Program.key get() = ProgramKey(start, end, title)
internal data class GuideSelection(val channel: String, val program: ProgramKey? = null)
internal data class ProgramBlock(val program: Program, val offset: Float, val width: Float)
internal enum class RecordingStatus(val label: String) { SCHEDULED("Scheduled"), RECORDING("Recording") }
internal enum class GuideFilter(val label: String) {
    ALL("All Channels"), FAVORITES("Favorites"), HD("HD Only");

    companion object {
        fun saved(value: String?) = entries.firstOrNull { it.name == value } ?: ALL
    }

    fun channels(lineup: List<Channel>): List<Channel> = when (this) {
        ALL -> lineup
        FAVORITES -> lineup.filter { it.fav }
        HD -> lineup.filter { it.hd }
    }
}

internal class GuideSchedule private constructor(
    val channels: List<Channel>,
    private val schedules: Map<String, ChannelSchedule>,
    val playing: String?,
    val recordings: Map<GuideSelection, RecordingStatus>,
) {
    constructor(channels: List<Channel>, guide: GuideData, playing: String? = null,
                recordings: Map<GuideSelection, RecordingStatus> = emptyMap()) :
        this(channels, guide.channels.mapValues { (_, programs) -> ChannelSchedule(programs) }, playing, recordings)

    fun withPlayback(playing: String?, recordings: Map<GuideSelection, RecordingStatus>) =
        GuideSchedule(channels, schedules, playing, recordings)
    val latestEnd: Long = schedules.values.maxOfOrNull { it.latest } ?: 0L

    fun programs(channel: String): List<Program> = schedules[channel]?.programs.orEmpty()

    fun blocks(channel: String, start: Long, span: Long): List<ProgramBlock> =
        window(channel, start, span).map { program ->
            val clippedStart = maxOf(start, program.start)
            val clippedEnd = minOf(start + span, program.end)
            ProgramBlock(program, (clippedStart - start).toFloat() / span, (clippedEnd - clippedStart).toFloat() / span)
        }

    fun window(channel: String, start: Long, span: Long): List<Program> =
        schedules[channel]?.window(start, start + span).orEmpty()

    fun jump(rows: List<Channel>, current: Long, seconds: Long, span: Long): Long {
        val available = rows.mapNotNull { schedules[it.guide]?.takeIf { schedule -> schedule.programs.isNotEmpty() } }
        val first = available.minOfOrNull { it.programs.first().start } ?: return current
        val last = available.maxOf { it.latest }
        val target = halfHour(current + seconds).coerceIn(halfHour(first), halfHour(last - 1))
        if (available.any { it.window(target, target + span).isNotEmpty() }) return target

        val later = available.mapNotNull { it.nextStart(target) }.minOrNull()
        val earlier = available.mapNotNull { it.previousEnd(target) }.maxOrNull()
        return when {
            seconds > 0 && later != null -> halfHour(later)
            earlier != null -> halfHour(earlier - 1)
            later != null -> halfHour(later)
            else -> current
        }
    }

    fun dates(rows: List<Channel>, zone: ZoneId, earliest: Long = Long.MIN_VALUE): List<LocalDate> =
        rows.asSequence().flatMap { programs(it.guide).asSequence() }.flatMap {
            if (it.end <= earliest) return@flatMap emptySequence()
            val first = Instant.ofEpochSecond(maxOf(it.start, earliest)).atZone(zone).toLocalDate()
            val last = Instant.ofEpochSecond(it.end - 1).atZone(zone).toLocalDate()
            generateSequence(first) { date -> date.plusDays(1).takeIf { next -> next <= last } }
        }.toSortedSet().toList()

    fun dateOrigin(rows: List<Channel>, date: LocalDate, zone: ZoneId, earliest: Long): Long? {
        val start = maxOf(date.atStartOfDay(zone).toEpochSecond(), earliest)
        val end = date.plusDays(1).atStartOfDay(zone).toEpochSecond()
        if (end <= start) return null
        return rows.asSequence().mapNotNull { schedules[it.guide]?.window(start, end)?.firstOrNull() }
            .minOfOrNull { maxOf(earliest, halfHour(maxOf(start, it.start))) }
    }
}

// A prefix maximum skips expired history even when a long listing overlaps a shorter one.
private class ChannelSchedule(source: List<Program>) {
    val programs = source.filter { it.end > it.start }.distinctBy { it.key }.sortedBy { it.start }
    private val ends = LongArray(programs.size)
    init {
        var end = Long.MIN_VALUE
        programs.forEachIndexed { i, program ->
            end = maxOf(end, program.end)
            ends[i] = end
        }
    }
    val latest get() = ends.lastOrNull() ?: Long.MIN_VALUE

    fun window(start: Long, end: Long): List<Program> {
        val first = firstIndex { ends[it] > start }
        val after = firstIndex { programs[it].start >= end }
        return if (first >= after) emptyList() else programs.subList(first, after).filter { it.end > start }
    }

    fun nextStart(time: Long): Long? = programs.getOrNull(firstIndex { programs[it].start >= time })?.start
    fun previousEnd(time: Long): Long? = ends.getOrNull(firstIndex { programs[it].start >= time } - 1)

    private inline fun firstIndex(predicate: (Int) -> Boolean): Int {
        var left = 0
        var right = programs.size
        while (left < right) {
            val middle = left + (right - left) / 2
            if (predicate(middle)) right = middle else left = middle + 1
        }
        return left
    }
}

internal data class GuideLayout(val preview: Int, val label: Int, val row: Int, val span: Long) {
    companion object {
        fun forSize(width: Int, height: Int): GuideLayout = GuideLayout(
            preview = (width * 23 / 100).coerceIn(144, 344).coerceAtMost(height * 41 / 100),
            label = (width / 8).coerceIn(90, 172),
            row = if (height >= 800) 48 else 38,
            span = (if (width >= 1400) 8 else if (width >= 1000) 7 else 5) * HALF_HOUR,
        )
    }
}
