package com.netscooby.rooftoptv

import android.content.Context
import android.media.MediaFormat
import android.os.Build
import android.os.Bundle
import androidx.media3.common.util.Log
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.mediacodec.MediaCodecAdapter

/** Preserve the legacy TS decoder configuration on Realtek AVC. HLS frame-rate
 * metadata remains accurate; these optional codec scheduling hints are not a
 * request to change the media cadence or playback clock.
 */
@androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)
class PlaybackRenderers(context: Context) : DefaultRenderersFactory(context) {
    override fun getCodecAdapterFactory(): MediaCodecAdapter.Factory {
        val factory = super.getCodecAdapterFactory()
        return MediaCodecAdapter.Factory { configuration ->
            val legacyRateHints = Build.VERSION.SDK_INT >= 29 &&
                configuration.codecInfo.name == "c2.realtek.video.avc.decoder"
            if (legacyRateHints) {
                configuration.mediaFormat.removeKey(MediaFormat.KEY_FRAME_RATE)
                configuration.mediaFormat.removeKey(MediaFormat.KEY_OPERATING_RATE)
                Log.i("Rooftop TVDecoder", "Realtek AVC: retaining legacy frame-rate scheduling hints")
            }
            val adapter = factory.createAdapter(configuration)
            if (!legacyRateHints) adapter else object : MediaCodecAdapter by adapter {
                override fun setParameters(parameters: Bundle) {
                    val filtered = Bundle(parameters)
                    filtered.remove(MediaFormat.KEY_OPERATING_RATE)
                    if (!filtered.isEmpty) adapter.setParameters(filtered)
                }
            }
        }
    }
}
