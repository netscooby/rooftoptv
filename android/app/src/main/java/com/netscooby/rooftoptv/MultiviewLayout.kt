package com.netscooby.rooftoptv

internal enum class MultiviewLayout(val key: String, val label: String) {
    BALANCED("balanced", "Balanced"),
    BOTTOM("focused-bottom", "Focused Bottom"),
    RIGHT("focused-right", "Focused Right");

    companion object {
        fun fromKey(key: String?) = entries.firstOrNull { it.key == key } ?: BALANCED
    }
}

internal data class MultiviewRect(val x: Float, val y: Float, val width: Float, val height: Float)

/** Normalized pane bounds. Unused secondary space stays empty for two or three tiles. */
internal fun focusedMultiviewRects(layout: MultiviewLayout, count: Int, primary: Int): List<MultiviewRect> {
    if (count <= 0) return emptyList()
    if (count == 1) return listOf(MultiviewRect(0f, 0f, 1f, 1f))
    require(layout != MultiviewLayout.BALANCED)
    val main = primary.coerceIn(0, count - 1)
    var secondary = 0
    val start = (3 - (count - 1)) / 6f
    return List(count) { index ->
        if (index == main) {
            if (layout == MultiviewLayout.BOTTOM) MultiviewRect(0f, 0f, 1f, 2f / 3f)
            else MultiviewRect(0f, 0f, 2f / 3f, 1f)
        } else {
            val position = start + secondary++ / 3f
            if (layout == MultiviewLayout.BOTTOM) MultiviewRect(position, 2f / 3f, 1f / 3f, 1f / 3f)
            else MultiviewRect(2f / 3f, position, 1f / 3f, 1f / 3f)
        }
    }
}

/** Spatial navigation keeps the primary fixed while focus/audio moves between panes. */
internal fun focusedMultiviewNeighbor(rects: List<MultiviewRect>, selected: Int, dx: Int, dy: Int): Int {
    val current = rects.getOrNull(selected) ?: return selected
    fun centerX(r: MultiviewRect) = r.x + r.width / 2
    fun centerY(r: MultiviewRect) = r.y + r.height / 2
    return rects.indices.filter { it != selected }.mapNotNull { index ->
        val x = centerX(rects[index]) - centerX(current)
        val y = centerY(rects[index]) - centerY(current)
        if (x * dx + y * dy <= 0.001f) null
        else index to if (dx != 0) kotlin.math.abs(x) + 2 * kotlin.math.abs(y)
            else kotlin.math.abs(y) + 2 * kotlin.math.abs(x)
    }.minByOrNull { it.second }?.first ?: selected
}
