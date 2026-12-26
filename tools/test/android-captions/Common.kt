package androidx.media3.common

object C { const val TRACK_TYPE_TEXT = 3 }
object MimeTypes { const val APPLICATION_CEA608 = "application/cea-608"; const val APPLICATION_CEA708 = "application/cea-708" }
data class Format(val language: String? = null, val label: String? = null,
    val sampleMimeType: String? = MimeTypes.APPLICATION_CEA608, val accessibilityChannel: Int = -1, val roleFlags: Int = 0)
class TrackGroup(val formats: List<Format>)
class Tracks(val groups: List<Group>) {
    class Group(val mediaTrackGroup: TrackGroup, val type: Int = C.TRACK_TYPE_TEXT, val supported: Boolean = true) {
        val length get() = mediaTrackGroup.formats.size
        fun getTrackFormat(index: Int) = mediaTrackGroup.formats[index]
        fun isTrackSupported(index: Int) = supported
    }
}
data class TrackSelectionOverride(val mediaTrackGroup: TrackGroup, val trackIndex: Int)
data class TrackSelectionParameters(val disabled: Boolean = true, val override: TrackSelectionOverride? = null,
    val undetermined: Boolean = false, val videoLimit: Int = 720) {
    fun buildUpon() = Builder(this)
    class Builder(private var value: TrackSelectionParameters) {
        fun clearOverridesOfType(type: Int) = apply { value = value.copy(override = null) }
        fun setTrackTypeDisabled(type: Int, disabled: Boolean) = apply { value = value.copy(disabled = disabled) }
        fun setSelectUndeterminedTextLanguage(on: Boolean) = apply { value = value.copy(undetermined = on) }
        fun addOverride(override: TrackSelectionOverride) = apply { value = value.copy(override = override) }
        fun build() = value
    }
}
interface Player { interface Listener { fun onTracksChanged(tracks: Tracks) {} } }
