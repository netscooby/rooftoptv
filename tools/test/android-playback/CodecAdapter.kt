package androidx.media3.exoplayer.mediacodec
import android.media.MediaFormat
import android.os.Bundle
interface MediaCodecAdapter {
    fun setParameters(parameters: Bundle)
    fun interface Factory { fun createAdapter(configuration: Configuration): MediaCodecAdapter }
    class Configuration(val codecInfo: CodecInfo,val mediaFormat: MediaFormat)
    class CodecInfo(val name: String)
}
class FixtureAdapter: MediaCodecAdapter {
    val parameters=mutableListOf<Bundle>()
    override fun setParameters(parameters: Bundle) { this.parameters+=parameters }
}
