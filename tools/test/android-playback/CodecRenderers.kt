package androidx.media3.exoplayer
import android.content.Context
import androidx.media3.exoplayer.mediacodec.*
open class DefaultRenderersFactory(context: Context) {
    lateinit var configured: MediaCodecAdapter.Configuration
    lateinit var delegate: FixtureAdapter
    protected open fun getCodecAdapterFactory()=MediaCodecAdapter.Factory { configuration ->
        configured=configuration;FixtureAdapter().also { delegate=it }
    }
    fun adapter(configuration: MediaCodecAdapter.Configuration)=getCodecAdapterFactory().createAdapter(configuration)
}
