package com.netscooby.rooftoptv.guide

import com.netscooby.rooftoptv.Channel
import com.netscooby.rooftoptv.GuideData
import com.netscooby.rooftoptv.Program
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId

fun main(args: Array<String>) {
    com.netscooby.rooftoptv.multiviewLayoutTests()
    com.netscooby.rooftoptv.sourcePreferencesTests()
    // SharedPreferences is an Android interface; a JVM proxy lets the production
    // preference adapter run without an emulator. Recreate it after each write.
    val savedPreferences = mutableMapOf<String, String>()
    val editor = java.lang.reflect.Proxy.newProxyInstance(
        android.content.SharedPreferences.Editor::class.java.classLoader,
        arrayOf(android.content.SharedPreferences.Editor::class.java)
    ) { proxy, method, values ->
        when (method.name) {
            "putString" -> { savedPreferences[values[0] as String] = values[1] as String; proxy }
            "apply" -> null
            else -> error("Unexpected editor method: ${method.name}")
        }
    } as android.content.SharedPreferences.Editor
    val prefs = java.lang.reflect.Proxy.newProxyInstance(
        android.content.SharedPreferences::class.java.classLoader,
        arrayOf(android.content.SharedPreferences::class.java)
    ) { _, method, values ->
        when (method.name) {
            "getString" -> savedPreferences[values[0]] ?: values[1]
            "edit" -> editor
            else -> error("Unexpected preference method: ${method.name}")
        }
    } as android.content.SharedPreferences
    check(GuideFilterPreferences(prefs).read() == GuideFilter.ALL)
    GuideFilter.entries.forEach { choice ->
        GuideFilterPreferences(prefs).save(choice)
        check(GuideFilterPreferences(prefs).read() == choice)
    }
    savedPreferences["guideFilter"] = "unknown-future-filter"
    check(GuideFilterPreferences(prefs).read() == GuideFilter.ALL)
    println("PASS guide filter preference round trips across instances; absent/unknown defaults to All")
    val notices = com.netscooby.rooftoptv.thirdPartyNotices(java.io.File(args.single()).readText())
    check(notices.size == 73 && notices.map { it.coordinate }.distinct().size == notices.size) {
        "Unexpected inventory: ${notices.size} entries, ${notices.map { it.coordinate }.distinct().size} distinct"
    }
    check(notices.all { it.detail.contains("TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION") })
    val sample = "example:library:1.0\nMIT\nText 2 (NOTICE)\n\n" + "=".repeat(50) +
        "\nText 1\nLicense one\n" + "=".repeat(50) + "\nText 2\nAttribution two"
    check(com.netscooby.rooftoptv.thirdPartyNotices(sample).single().detail.let {
        it.contains("Attribution two") && !it.contains("License one")
    })
    println("PASS bundled component inventory, complete shared license text and notice references")
    val midnight = Instant.parse("2026-11-13T00:00:00Z").epochSecond
    val now = midnight + 300
    val cross = Program(midnight - 900, midnight + 900, "Crosses midnight", "", "")
    val old = Program(midnight - 7200, midnight - 3600, "Old", "", "")
    val next = Program(midnight + 900, midnight + 10_800, "Next", "", "")
    val late = Program(midnight + 72 * 3600, midnight + 72 * 3600 + 900, "Late", "", "")
    val second = Program(midnight - 3600, midnight + 1800, "Second", "", "")
    val channels = listOf(Channel("5.1", "First", true, true), Channel("7.1", "Second", true, false),
        Channel("8.1", "Empty", false, false))
    val listings = mapOf("5.1" to listOf(next, late, cross, old), "7.1" to listOf(second))
    val schedule = GuideSchedule(channels, GuideData(now, listings))
    val start = GuideNavigation(schedule, now, span = 2 * HALF_HOUR).resolve()
    GuideFilter.entries.forEach { choice ->
        GuideFilterPreferences(prefs).save(choice)
        val restored = GuideFilterPreferences(prefs).read()
        // Match TV entry: position at Now, then restore the selected filter.
        val loading = GuideNavigation(GuideSchedule(emptyList(), GuideData(now, emptyMap())), now)
            .enterAtNow(now).filterBy(restored)
        val loaded = loading.replace(schedule)
        check(loaded.filter == choice && loaded.rows == choice.channels(channels))
        val reopened = loaded.enterAtNow(now, "7.1").filterBy(restored)
        check(reopened.filter == choice && reopened.rows == choice.channels(channels))
    }
    println("PASS restored filters survive empty startup lineup, asynchronous loading and guide reentry")
    val pieces = schedule.blocks("5.1", midnight, start.span)
    check(start.origin == midnight && start.program == cross)
    check(pieces.size == 2 && pieces[0].offset == 0f && pieces[0].width == .25f)
    check(pieces[1].offset == .25f && pieces[1].width == .75f)
    check(schedule.window("5.1", cross.end, 1) == listOf(next))
    println("PASS half-hour anchoring, midnight and clipping on both boundaries")

    val down = start.move(Direction.DOWN)
    val empty = down.move(Direction.DOWN)
    check(down.program == second && empty.program == null && empty.selectedChannel?.guide == "8.1")
    check(listOf(down, empty, empty.move(Direction.UP)).all { it.origin == start.origin && it.anchor == start.anchor })
    check(start.move(Direction.RIGHT).program == next)
    check(start.leftOpensMenu && down.leftOpensMenu && empty.leftOpensMenu)
    check(!start.move(Direction.RIGHT).leftOpensMenu)
    check(start.move(Direction.RIGHT).move(Direction.LEFT).leftOpensMenu)
    check(!start.copy(region = Region.TIMELINE).leftOpensMenu)
    check(!start.copy(region = Region.ACTIONS).leftOpensMenu)
    check(!empty.copy(origin = midnight + 3600, anchor = midnight + 3600).leftOpensMenu)
    println("PASS Left opens menu at current program/empty slot, future listings still navigate")
    check(start.move(Direction.RIGHT).move(Direction.RIGHT).let { it.program == late && it.origin == late.start })
    val history = start.move(Direction.LEFT)
    check(history.origin == now - 3600 && history.program == cross && history.atHistoryBoundary)
    check(!start.atHistoryBoundary && !history.copy(region = Region.TIMELINE).atHistoryBoundary)
    check(history.move(Direction.LEFT) == history)
    check(history.copy(now = now + 60).resolve().origin == now - 3540)
    check(schedule.programs("5.1").contains(old) && history.select("5.1", old) == history)
    println("PASS vertical anchor, empty row and horizontal pan")

    val timeline = start.move(Direction.UP)
    val timelineRight = timeline.move(Direction.RIGHT)
    val actions = timelineRight.move(Direction.UP)
    val menu = actions.move(Direction.UP)
    check(timeline.focus == GuideFocus.Timeline(2))
    check(timelineRight.focus == GuideFocus.Timeline(3))
    check(actions.move(Direction.RIGHT).focus == GuideFocus.Action(1))
    check(menu.focus == GuideFocus.Menu)
    check(menu.move(Direction.DOWN).move(Direction.DOWN).move(Direction.DOWN).focus == start.focus)
    check(!activatesSelect(true, 1) && !activatesSelect(false, 0) && activatesSelect(true, 0))
    println("PASS four regions, remembered control/guide targets and Select repeat policy")
    val overlays = GuideOverlays().open(GuideOverlay.MENU).rememberFocus(GuideOverlay.MENU, 2)
        .open(GuideOverlay.FILTER).rememberFocus(GuideOverlay.FILTER, 1)
    check(overlays.current == GuideOverlay.FILTER && overlays.focusedIndex == 1)
    check(overlays.close().let { it.current == GuideOverlay.MENU && it.focusedIndex == 2 })
    check(overlays.close().close().current == null && menu.focus == GuideFocus.Menu)
    println("PASS nested menu focus restoration")

    check(start.jump(12 * 3600L).program == late)
    check(start.jump(24 * 3600L).jump(24 * 3600L).program == late)
    check(start.jump(24 * 3600L).jump(-12 * 3600L).program == next)
    check(start.jump(-24 * 3600L).origin == now - 3600)
    check(start.jump(24 * 3600L).toNow(now).program == cross)
    val zone = ZoneId.of("UTC")
    check(schedule.dates(channels, zone) == listOf(LocalDate.parse("2026-11-12"),
        LocalDate.parse("2026-11-13"), LocalDate.parse("2026-11-16")))
    check(start.goToDate(LocalDate.parse("2026-11-12"), zone).origin == now - 3600)
    check(start.goToDate(LocalDate.parse("2026-11-14"), zone) == start)
    check(start.goToDate(LocalDate.parse("2026-11-16"), zone).program == late)
    println("PASS timeline offsets, clamping, gaps, Now and local date selection")

    val updated = cross.copy(desc = "Updated description")
    val refresh = GuideSchedule(channels.reversed(), GuideData(now + 30, listings + ("5.1" to listOf(updated, next))))
    check(start.replace(refresh).let { it.program == updated && it.selection == start.selection })
    val revisedTime = updated.copy(end = updated.end + 60)
    val revised = GuideSchedule(channels, GuideData(now + 35, listings + ("5.1" to listOf(revisedTime, next))))
    check(start.replace(revised).program == revisedTime)
    check(down.filterBy(GuideFilter.FAVORITES).selectedChannel?.guide == "5.1")
    check(start.replace(GuideSchedule(emptyList(), GuideData(now, emptyMap()))).let {
        it.selection == null && it.move(Direction.UP).focus == GuideFocus.Timeline(2)
    })
    check(guideFixtures(now).programs("5.1").size > 200)
    println("PASS refresh identity, filter fallback and long/empty schedules")
    val browsed = start.select("5.1", late).filterBy(GuideFilter.FAVORITES).copy(region = Region.MENU)
    val entry = browsed.enterAtNow(now, "7.1")
    check(entry.origin == midnight && entry.filter == GuideFilter.ALL && entry.program == second)
    check(entry.focus == GuideFocus.Grid(GuideSelection("7.1", second.key)))
    check(entry.enterAtNow(now) == entry)
    check(entry.copy(viewing = GuideViewing.MULTIVIEW).actions.none { it == GuideAction.WATCH })
    val assignment = entry.copy(viewing = GuideViewing.ASSIGN_TILE).enterAtNow(now + HALF_HOUR)
    check(assignment.actions == listOf(GuideAction.WATCH))
    check(assignment.actionLabel(GuideAction.WATCH) == "Assign Channel")
    val later = entry.enterAtNow(now + HALF_HOUR)
    check(later.origin == midnight + HALF_HOUR && later.focus == GuideFocus.Grid(GuideSelection("7.1")))
    val missing = later.replace(GuideSchedule(listOf(channels.last()), GuideData(now, emptyMap())))
    check(missing.enterAtNow(now).focus == GuideFocus.Grid(GuideSelection("8.1")))
    check(browsed.enterAtNow(now).replace(refresh).program == updated)
    check(browsed.replace(GuideSchedule(emptyList(), GuideData(now, emptyMap()))).enterAtNow(now)
        .replace(schedule).program == cross)
    println("PASS guide entry at Now, active channel outside filter, expired EPG and lineup fallback")
    check(startupChannel(false, "5.1", channels) == null)
    check(startupChannel(true, "5.1", channels) == "5.1")
    check(startupChannel(true, "99.1", channels) == null)
    check(startupChannel(true, null, channels) == null)
    println("PASS startup preference and lineup validation")

    val typed = GuideSchedule(channels, GuideData(now, mapOf(
        "5.1" to listOf(cross.copy(c = "sports")),
        "7.1" to listOf(second.copy(c = "news")),
    )))
    val sports = GuideNavigation(typed, now).resolve().typeBy("sports")
    check(sports.rows.map { it.guide } == listOf("5.1"))
    check(sports.jump(12 * 3600).rows == sports.rows)
    check(sports.filterBy(GuideFilter.FAVORITES).rows == sports.rows)
    check(sports.typeBy(null).rows == channels)
    check(sports.typeBy("movie").rows.isEmpty())
    println("PASS program Type membership stays fixed while browsing and clears independently")

    val pageChannels = (0 until 30).map { Channel("${it + 1}.1", "Channel $it", true, it % 3 == 0) }
    val pageSchedule = GuideSchedule(pageChannels, GuideData(now,
        pageChannels.associate { it.guide to listOf(cross, next) }))
    val pageStart = GuideNavigation(pageSchedule, now).resolve()
    val pageDown = pageStart.pageChannels(1, 8)
    check(pageDown.selectedChannel == pageChannels[8])
    check(pageDown.anchor == pageStart.anchor && pageDown.origin == pageStart.origin && pageDown.program == cross)
    check(pageDown.move(Direction.DOWN).selectedChannel == pageChannels[9])
    check(pageDown.move(Direction.UP).selectedChannel == pageChannels[7])
    check(pageDown.pageChannels(-1, 8).selection == pageStart.selection)
    check(pageStart.pageChannels(-1, 8).selectedChannel == pageChannels.first())
    check(pageStart.pageChannels(1, 100).pageChannels(1, 8).selectedChannel == pageChannels.last())
    check(pageStart.copy(region = Region.TIMELINE).pageChannels(1, 8).region == Region.GRID)
    val favorites = pageStart.filterBy(GuideFilter.FAVORITES)
    check(favorites.pageChannels(1, 4).selectedChannel == favorites.rows[4])
    val noRows = pageStart.replace(GuideSchedule(emptyList(), GuideData(now, emptyMap())))
    check(noRows.pageChannels(1, 8) == noRows)
    check(guidePageSize(520, 52) == 10 && guidePageSize(545, 52) == 10)
    check(guidePageSize(20, 52) == 1 && guidePageSize(0, 0) == 1)
    println("PASS channel pages follow viewport rows, preserve time, clamp boundaries and respect filters; D-pad remains one row")

    for ((width, height) in listOf(960 to 540, 1280 to 720, 1920 to 1080, 3840 to 2160)) {
        val layout = GuideLayout.forSize(width - 48, height - 24)
        val remaining = height - 24 - 44 - layout.preview * 9 / 16 - 34 - 27 - 24
        check(remaining / layout.row >= 6 && layout.span >= 5 * HALF_HOUR)
        check(layout.label >= 90 && width - layout.label - 48 > 600)
    }
    println("PASS logical viewport budgets for 1080p and 4K layouts")
}
