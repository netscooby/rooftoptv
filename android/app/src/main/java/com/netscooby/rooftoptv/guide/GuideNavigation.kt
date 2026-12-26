package com.netscooby.rooftoptv.guide

import com.netscooby.rooftoptv.Channel
import com.netscooby.rooftoptv.Program
import java.time.LocalDate
import java.time.ZoneId

internal enum class Direction { UP, DOWN, LEFT, RIGHT }
internal enum class Region { MENU, ACTIONS, TIMELINE, GRID }
internal enum class GuideAction(val label: String) { WATCH("Watch Live"), RECORD("Record"), MANAGE("Manage Recording"), CANCEL("Cancel Recording") }
internal enum class GuideViewing { SINGLE, MULTIVIEW, ASSIGN_TILE }
internal enum class GuideOverlay { MENU, FILTER, TYPE, PROGRAM, DATE, SEARCH, RECORDINGS, SETTINGS, UNAVAILABLE, LEGACY }

internal data class GuideOverlays(private val stack: List<Pair<GuideOverlay, Int?>> = emptyList()) {
    val current get() = stack.lastOrNull()?.first
    val focusedIndex get() = stack.lastOrNull()?.second
    fun open(overlay: GuideOverlay) = GuideOverlays(stack + (overlay to null))
    fun close() = GuideOverlays(stack.dropLast(1))
    fun rememberFocus(overlay: GuideOverlay, index: Int): GuideOverlays =
        if (current != overlay || focusedIndex == index) this else GuideOverlays(stack.dropLast(1) + (overlay to index))
}
internal sealed interface GuideFocus {
    data object Menu : GuideFocus
    data class Action(val index: Int) : GuideFocus
    data class Timeline(val index: Int) : GuideFocus
    data class Grid(val selection: GuideSelection?) : GuideFocus
}

internal data class GuideNavigation(
    val schedule: GuideSchedule,
    val now: Long,
    val origin: Long = halfHour(now),
    val span: Long = 5 * HALF_HOUR,
    val filter: GuideFilter = GuideFilter.ALL,
    val type: String? = null,
    val typeChannels: Set<String> = emptySet(),
    val selection: GuideSelection? = null,
    val anchor: Long = now,
    val region: Region = Region.GRID,
    val action: Int = 0,
    val timeline: Int = 2,
    val viewing: GuideViewing = GuideViewing.SINGLE,
) {
    val historyStart get() = Math.floorDiv(now - 3600, 60) * 60
    val atHistoryBoundary get() = region == Region.GRID && origin == historyStart && move(Direction.LEFT) == this
    // Do not enter past listings when leaving the current program. Explicit
    // timeline/date controls still allow browsing history.
    val leftOpensMenu get() = region == Region.GRID &&
        (program?.let { now in it.start until it.end } ?: (anchor <= now && origin <= now)) || atHistoryBoundary
    val rows: List<Channel> = filter.channels(schedule.channels).filter { type == null || it.guide in typeChannels }
    val selectedChannel get() = rows.find { it.guide == selection?.channel }
    val program get() = selection?.let { selected ->
        schedule.window(selected.channel, origin, span).find { it.key == selected.program }
    }
    val recording get() = schedule.recordings[selection]
    val actions: List<GuideAction> get() {
        if (viewing == GuideViewing.ASSIGN_TILE) return if (selectedChannel != null) listOf(GuideAction.WATCH) else emptyList()
        val selected = program
        return buildList {
            if (viewing == GuideViewing.SINGLE && selectedChannel != null &&
                (selected == null || now in selected.start until selected.end)) add(GuideAction.WATCH)
            if (recording != null) add(GuideAction.MANAGE)
            else if (selected != null && selected.end > now) add(GuideAction.RECORD)
        }
    }

    fun actionLabel(action: GuideAction) =
        if (viewing == GuideViewing.ASSIGN_TILE && action == GuideAction.WATCH) "Assign Channel" else action.label
    val focus: GuideFocus get() = when (region) {
        Region.MENU -> GuideFocus.Menu
        Region.ACTIONS -> GuideFocus.Action(action.coerceAtMost(actions.lastIndex.coerceAtLeast(0)))
        Region.TIMELINE -> GuideFocus.Timeline(timeline)
        Region.GRID -> GuideFocus.Grid(selection)
    }

    fun resolve(preserve: Boolean = true): GuideNavigation {
        if (origin < historyStart) return copy(origin = historyStart, anchor = maxOf(anchor, historyStart)).resolve(preserve)
        val channel = selectedChannel ?: rows.firstOrNull()
        val valid = channel?.let {
            val items = schedule.window(it.guide, origin, span)
            val prior = selection?.takeIf { saved -> preserve && saved.channel == it.guide }?.program
            val p = items.firstOrNull { it.key == prior }
                ?: items.firstOrNull { anchor in it.start until it.end }
                ?: items.firstOrNull { it.start >= anchor }
                ?: items.lastOrNull()
            GuideSelection(it.guide, p?.key)
        }
        val result = copy(selection = valid)
        return if (result.region == Region.ACTIONS && result.actions.isEmpty()) result.copy(region = Region.TIMELINE) else result
    }

    fun replace(data: GuideSchedule) = copy(schedule = data).resolve()
    fun typeBy(code: String?) = copy(type = code, typeChannels = if (code == null) emptySet() else
        schedule.channels.filter { channel -> schedule.window(channel.guide, origin, span).any { it.c == code } }
            .map { it.guide }.toSet()).resolve()
    fun filterBy(next: GuideFilter) = copy(filter = next).resolve()
    fun toNow(time: Long) = copy(now = time, origin = halfHour(time), anchor = time).resolve(false)
    fun enterAtNow(time: Long, viewingChannel: String? = null): GuideNavigation {
        val channel = schedule.channels.firstOrNull { it.guide == viewingChannel }
        return copy(
            filter = if (rows.isEmpty() || channel != null && channel !in rows) GuideFilter.ALL else filter,
            selection = channel?.let { GuideSelection(it.guide) } ?: selection,
            region = Region.GRID,
            timeline = 2,
            action = 0,
        ).toNow(time)
    }
    fun jump(seconds: Long): GuideNavigation {
        if (seconds < 0 && origin + seconds <= historyStart) {
            return copy(origin = historyStart, anchor = historyStart).resolve(false)
        }
        val next = schedule.jump(rows, origin, seconds, span)
        return if (next == origin) this else copy(origin = next, anchor = next).resolve(false)
    }
    fun goToDate(date: LocalDate, zone: ZoneId): GuideNavigation {
        val next = schedule.dateOrigin(rows, date, zone, historyStart) ?: return this
        return copy(origin = next, anchor = maxOf(next, date.atStartOfDay(zone).toEpochSecond())).resolve(false)
    }
    fun select(channel: String, program: Program): GuideNavigation {
        if (program.end <= historyStart) return this
        val next = if (program.end <= origin || program.start >= origin + span)
            maxOf(historyStart, halfHour(program.start)) else origin
        return copy(origin = next, anchor = maxOf(next, program.start),
            selection = GuideSelection(channel, program.key), region = Region.GRID).resolve()
    }

    fun pageChannels(direction: Int, pageRows: Int): GuideNavigation {
        if (rows.isEmpty() || direction == 0) return this
        val row = rows.indexOfFirst { it.guide == selection?.channel }.coerceAtLeast(0)
        val next = (row + (if (direction < 0) -1 else 1) * pageRows.coerceAtLeast(1)).coerceIn(rows.indices)
        return copy(selection = GuideSelection(rows[next].guide), region = Region.GRID).resolve(false)
    }

    fun move(direction: Direction): GuideNavigation {
        val row = rows.indexOfFirst { it.guide == selection?.channel }
        if (direction == Direction.UP || direction == Direction.DOWN) {
            val step = if (direction == Direction.UP) -1 else 1
            if (region == Region.GRID && row + step in rows.indices) {
                return copy(selection = GuideSelection(rows[row + step].guide)).resolve(false)
            }
            var index = region.ordinal + step
            if (index == Region.ACTIONS.ordinal && actions.isEmpty()) index += step
            val next = Region.entries.getOrNull(index) ?: return this
            return copy(region = next)
        }
        val step = if (direction == Direction.LEFT) -1 else 1
        return when (region) {
            Region.MENU -> this
            Region.ACTIONS -> copy(action = (action + step).coerceIn(0, actions.lastIndex.coerceAtLeast(0)))
            Region.TIMELINE -> copy(timeline = (timeline + step).coerceIn(0, 5))
            Region.GRID -> {
                val channel = selectedChannel ?: return if (step < 0) toHistoryStart() else this
                val programs = schedule.programs(channel.guide)
                val selected = selection?.program
                val index = programs.binarySearchBy(selected?.start ?: anchor) { it.start }
                val next = if (index < 0) {
                    -index - if (step > 0) 1 else 2
                } else {
                    var start = index
                    while (start > 0 && programs[start - 1].start == programs[index].start) start--
                    while (start < programs.size && programs[start].start == programs[index].start &&
                        programs[start].key != selected) start++
                    if (selected == null) index + if (step > 0) 0 else -1 else start + step
                }
                val candidate = programs.getOrNull(next)?.takeIf { it.end > historyStart }
                if (candidate != null) select(channel.guide, candidate)
                else if (step < 0) toHistoryStart() else this
            }
        }
    }

    private fun toHistoryStart() = if (origin == historyStart) this
        else copy(origin = historyStart, anchor = historyStart).resolve()
}

// Select is consumed from its first down through key-up. Directional keys may repeat.
internal fun activatesSelect(down: Boolean, repeats: Int) = down && repeats == 0

internal fun guidePageSize(viewport: Int, row: Int): Int =
    if (row <= 0) 1 else (viewport / row).coerceAtLeast(1)

internal fun startupChannel(autoplay: Boolean, saved: String?, lineup: List<Channel>): String? =
    saved?.takeIf { autoplay && lineup.any { channel -> channel.guide == it } }
