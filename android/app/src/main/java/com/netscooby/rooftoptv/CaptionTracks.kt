package com.netscooby.rooftoptv

import androidx.media3.common.C
import androidx.media3.common.Format
import androidx.media3.common.MimeTypes
import androidx.media3.common.Player
import androidx.media3.common.TrackSelectionOverride
import androidx.media3.common.Tracks
import androidx.media3.exoplayer.ExoPlayer
import java.util.Locale
import java.util.WeakHashMap

data class CaptionTrack(val key: String, val label: String, val group: Tracks.Group, val index: Int)

private fun captionLanguage(format: Format): String = when (val language = format.language.orEmpty()) {
    "eng" -> "en"
    "spa" -> "es"
    "und", "zxx" -> ""
    else -> language
}

@androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)
fun captionTracks(player: ExoPlayer): List<CaptionTrack> = player.currentTracks.groups
    .filter { it.type == C.TRACK_TYPE_TEXT }
    .flatMap { group -> (0 until group.length).filter { group.isTrackSupported(it) }.map { index ->
        val format = group.getTrackFormat(index)
        val language = captionLanguage(format)
        val service = if (format.accessibilityChannel > 0) when (format.sampleMimeType) {
            MimeTypes.APPLICATION_CEA608 -> "CC${format.accessibilityChannel}"
            MimeTypes.APPLICATION_CEA708 -> "Service ${format.accessibilityChannel}"
            else -> ""
        } else ""
        val name = language.takeIf { it.isNotEmpty() }?.let {
            Locale.forLanguageTag(it).getDisplayName(Locale.ENGLISH)
        }.orEmpty()
        val label = listOf(name, format.label.orEmpty(), service).filter { it.isNotEmpty() }.distinct()
            .joinToString(" · ").ifEmpty { "Captions" }
        // No track-list indexes or per-session IDs in remembered selections.
        val key = listOf(language, format.sampleMimeType.orEmpty(), service, format.label.orEmpty(), format.roleFlags.toString()).joinToString("|")
        CaptionTrack(key, label, group, index)
    } }.distinctBy { it.key }

private val captionSelections = WeakHashMap<ExoPlayer, String>()

fun applyCaptionChoice(player: ExoPlayer, choice: String) {
    captionSelections[player] = choice
    val track = captionTracks(player).find { it.key == choice }
    val builder = player.trackSelectionParameters.buildUpon()
        .clearOverridesOfType(C.TRACK_TYPE_TEXT)
        .setTrackTypeDisabled(C.TRACK_TYPE_TEXT, choice == "off" || (choice != "auto" && track == null))
        .setSelectUndeterminedTextLanguage(true)
    if (track != null) builder.addOverride(TrackSelectionOverride(track.group.mediaTrackGroup, track.index))
    val parameters = builder.build()
    if (parameters != player.trackSelectionParameters) player.trackSelectionParameters = parameters
}

fun installCaptionSelection(player: ExoPlayer) {
    player.addListener(object : Player.Listener {
        override fun onTracksChanged(tracks: Tracks) {
            applyCaptionChoice(player, captionSelections[player] ?: "off")
        }
    })
    applyCaptionChoice(player, "off")
}
