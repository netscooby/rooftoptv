package com.netscooby.rooftoptv

/** Capture identity plus HLS segment identity survives playlist-window movement. */
data class ResumeSegment(val uri: String, val startMs: Long, val durationMs: Long)
data class ResumePoint(val capture: String, val sequence: Long, val uri: String, val offsetMs: Long)
fun saveResumePoint(capture: String?, sequence: Long, segments: List<ResumeSegment>, positionMs: Long): ResumePoint? =
    saveResumePoint(capture, sequence, segments, positionMs, { it.uri }, { it.startMs }, { it.durationMs })
inline fun <T> saveResumePoint(capture: String?, sequence: Long, segments: List<T>, positionMs: Long,
    uri: (T) -> String, start: (T) -> Long, duration: (T) -> Long): ResumePoint? {
    if (capture == null) return null
    val index = segments.indexOfLast { positionMs >= start(it) && positionMs < start(it) + duration(it) }
    if (index < 0) {
        val tail = segments.lastOrNull() ?: return null
        return if (positionMs == start(tail) + duration(tail))
            ResumePoint(capture, sequence + segments.size, "", 0) else null
    }
    val segment = segments[index]
    return ResumePoint(capture, sequence + index, uri(segment), positionMs - start(segment))
}
fun resumePosition(point: ResumePoint, capture: String?, sequence: Long, segments: List<ResumeSegment>): Long? {
    if (capture != point.capture) return null
    val index = point.sequence - sequence
    if (index < 0 || index >= segments.size) return null
    val segment = segments[index.toInt()]
    if ((point.uri.isNotEmpty() && segment.uri != point.uri) || point.offsetMs < 0 || point.offsetMs >= segment.durationMs) return null
    return segment.startMs + point.offsetMs
}
