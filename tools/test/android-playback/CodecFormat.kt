package android.media
class MediaFormat {
    val values=mutableMapOf<String,Any>()
    fun removeKey(key: String) { values.remove(key) }
    companion object { const val KEY_FRAME_RATE="frame-rate";const val KEY_OPERATING_RATE="operating-rate" }
}
