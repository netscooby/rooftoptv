package android.os

object SystemClock {
    var offset = 0L
    fun elapsedRealtime() = System.nanoTime() / 1_000_000 + offset
}
