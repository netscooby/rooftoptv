package com.netscooby.rooftoptv

fun multiviewLayoutTests() {
    check(MultiviewLayout.fromKey(null) == MultiviewLayout.BALANCED)
    check(MultiviewLayout.fromKey("invalid") == MultiviewLayout.BALANCED)
    MultiviewLayout.entries.forEach { check(MultiviewLayout.fromKey(it.key) == it) }
    for (layout in listOf(MultiviewLayout.BOTTOM, MultiviewLayout.RIGHT)) {
        check(focusedMultiviewRects(layout, 0, 0).isEmpty())
        check(focusedMultiviewRects(layout, 1, 0).single() == MultiviewRect(0f, 0f, 1f, 1f))
        for (count in 2..4) for (primary in 0 until count) {
            val rects = focusedMultiviewRects(layout, count, primary)
            val small = rects.filterIndexed { index, _ -> index != primary }
            small.forEach { check(kotlin.math.abs(it.width - 1f / 3) < .001f && it.height == it.width) }
            check(rects.all { it.x >= 0 && it.y >= 0 && it.x + it.width <= 1.001f && it.y + it.height <= 1.001f })
            val first = small.first(); val last = small.last()
            if (layout == MultiviewLayout.BOTTOM) {
                check(kotlin.math.abs(first.x - (1 - last.x - last.width)) < .001f)
                check(focusedMultiviewNeighbor(rects, primary, 0, 1) != primary)
                for (i in rects.indices.filter { it != primary }) check(focusedMultiviewNeighbor(rects, i, 0, -1) == primary)
            } else {
                check(kotlin.math.abs(first.y - (1 - last.y - last.height)) < .001f)
                check(focusedMultiviewNeighbor(rects, primary, 1, 0) != primary)
                for (i in rects.indices.filter { it != primary }) check(focusedMultiviewNeighbor(rects, i, -1, 0) == primary)
            }
        }
    }
    println("PASS Multiview layout preferences, proportions, centering and spatial navigation")
}
