package androidx.media3.exoplayer.analytics

interface AnalyticsListener {
    class EventTime
    fun onBandwidthEstimate(t: EventTime, totalLoadTimeMs: Int, totalBytesLoaded: Long, bitrateEstimate: Long) {}
}
