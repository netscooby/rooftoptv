package com.netscooby.rooftoptv
import android.content.Context
import android.os.Build
import android.os.Bundle
import android.media.MediaFormat
import androidx.media3.exoplayer.mediacodec.MediaCodecAdapter
fun main() {
 for (name in listOf("c2.realtek.video.avc.decoder","c2.realtek.video.avc.decoder.secure","c2.android.avc.decoder","c2.qti.avc.decoder")) {
  for (sdk in listOf(28,34)) {
   Build.VERSION.SDK_INT=sdk
   val format=MediaFormat().also { it.values.putAll(mapOf("frame-rate" to 59.94f,"operating-rate" to 59.94f,"width" to 1280,"height" to 720,"csd" to "unchanged")) }
   val expected=format.values.toMap()
   val configuration=MediaCodecAdapter.Configuration(MediaCodecAdapter.CodecInfo(name),format)
   val factory=PlaybackRenderers(Context())
   val adapter=factory.adapter(configuration)
   val workaround=sdk>=29 && name=="c2.realtek.video.avc.decoder"
   check(factory.configured===configuration)
   check(format.values==if(workaround) expected-filterKeys else expected)
   val parameters=Bundle().also { it.values.putAll(mapOf("operating-rate" to 60.1f,"priority" to 0f)) }
   adapter.setParameters(parameters)
   check(parameters.values["operating-rate"]==60.1f)
   check(factory.delegate.parameters.last().values==if(workaround) mapOf("priority" to 0f) else parameters.values)
   val before=factory.delegate.parameters.size
   adapter.setParameters(Bundle().also { it.values["operating-rate"]=60.2f })
   check(factory.delegate.parameters.size==before+if(workaround) 0 else 1)
  }
 }
 println("PASS Realtek AVC legacy scheduling hints preserve codec, video dimensions/data and other parameters; other decoders and old Android remain unchanged")
}
private val filterKeys=setOf("frame-rate","operating-rate")
