package com.netscooby.rooftoptv

import androidx.media3.common.*
import androidx.media3.exoplayer.ExoPlayer

fun main() {
    fun group(language: String?, service: Int, supported: Boolean = true) = Tracks.Group(
        TrackGroup(listOf(Format(language = language, accessibilityChannel = service))), supported = supported)
    val player = ExoPlayer()
    installCaptionSelection(player)
    val english = group("eng", 1); val spanish = group("spa", 3)
    player.tracks(english, spanish, group("fr", 2, false))
    val options = captionTracks(player)
    check(options.map { it.label } == listOf("English · CC1", "Spanish · CC3"))
    val choice = options[1].key
    applyCaptionChoice(player, choice)
    check(player.trackSelectionParameters.override?.mediaTrackGroup === spanish.mediaTrackGroup)
    check(!player.trackSelectionParameters.disabled)
    check(player.trackSelectionParameters.videoLimit == 720)
    val newSpanish = group("es", 3); val newEnglish = group("en", 1)
    player.tracks(newSpanish, newEnglish)
    check(player.trackSelectionParameters.override?.mediaTrackGroup === newSpanish.mediaTrackGroup)
    player.tracks(newEnglish)
    check(player.trackSelectionParameters.disabled) // Never substitute another language.
    player.tracks(newEnglish, newSpanish)
    check(player.trackSelectionParameters.override?.mediaTrackGroup === newSpanish.mediaTrackGroup)
    applyCaptionChoice(player, "off")
    check(player.trackSelectionParameters.disabled && player.trackSelectionParameters.override == null)
    applyCaptionChoice(player, "auto")
    check(!player.trackSelectionParameters.disabled && player.trackSelectionParameters.override == null)
    check(player.trackSelectionParameters.undetermined)
    val tile = ExoPlayer(); installCaptionSelection(tile); tile.tracks(newEnglish, newSpanish)
    applyCaptionChoice(tile, choice)
    applyCaptionChoice(player, "off")
    check(!tile.trackSelectionParameters.disabled)
    player.tracks(group(null, 2))
    check(captionTracks(player).single().label == "CC2") // No invented language.
    println("PASS Android caption languages, explicit services, reordered tracks, late discovery, missing language, Off/Automatic, independent players and video settings")
}
