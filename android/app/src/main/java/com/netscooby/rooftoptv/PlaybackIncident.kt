package com.netscooby.rooftoptv

/** Pure bounded detector; all times are monotonic milliseconds. No playback decisions or I/O. */
data class IncidentSample(val at: Long, val position: Long, val ahead: Long, val offset: Long?,
    val state: Int, val wants: Boolean, val loading: Boolean, val playing: Boolean,
    val rendered: Int?, val dropped: Int?, val reference: Long? = null, val segmentReference: String? = null, val progressPosition: Long = position,
    val qualityMode: String? = null, val rendition: String? = null, val bandwidth: Long? = null)
class IncidentWindow {
    val history = java.util.ArrayDeque<IncidentSample>()
    var established = false
        private set
    private var graceUntil = 0L
    private var progressAt = 0L
    private var framesAt = 0L
    private var previous: IncidentSample? = null
    fun transition(now: Long) { graceUntil = now + 5000; progressAt = now; framesAt = now; previous = null }
    fun canTrigger(now: Long) = established && now >= graceUntil
    fun sample(s: IncidentSample): String? {
        val old = previous
        history.addLast(s)
        while (history.size > 40 || history.first.at < s.at - 30000) history.removeFirst()
        previous = s
        if (!s.wants) { transition(s.at); return null }
        if (old == null) { progressAt = s.at; framesAt = s.at; return null }
        val advances = s.progressPosition > old.progressPosition + 30
        if (advances && s.playing) established = true
        if (advances) progressAt = s.at
        if (s.rendered == null || old.rendered == null || s.rendered != old.rendered) framesAt = s.at
        if (!established || s.at < graceUntil) return null
        return when {
            s.state == 2 -> "rebuffer"
            s.at - progressAt >= 5000 -> "playback clock stopped"
            advances && s.rendered != null && s.at - framesAt >= 5000 -> "rendered frames stopped while clock advances"
            else -> null
        }
    }
}
