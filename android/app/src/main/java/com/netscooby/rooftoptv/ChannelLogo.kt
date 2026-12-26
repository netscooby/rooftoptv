package com.netscooby.rooftoptv

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.LruCache
import androidx.compose.foundation.Image
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import java.net.HttpURLConnection
import java.net.URL
import java.io.ByteArrayOutputStream

private val logos = object : LruCache<String, Bitmap>(2 * 1024 * 1024) {
    override fun sizeOf(key: String, value: Bitmap) = value.byteCount
}
private val failedLogos = LruCache<String, Boolean>(128)
private val logoDownloads = Semaphore(4)

/** Optional decoration. Number and callsign remain separate text on every surface. */
@Composable
internal fun ChannelLogo(url: String, modifier: Modifier = Modifier) {
    val bitmap by produceState<Bitmap?>(logos.get(url), url) {
        value = null
        if (!url.startsWith("https://") && !url.startsWith("http://")) return@produceState
        value = withContext(Dispatchers.IO) {
            logoDownloads.withPermit {
                logos.get(url) ?: if (failedLogos.get(url) == true) null else try {
                    val connection = URL(url).openConnection() as HttpURLConnection
                    val bytes = try {
                        connection.connectTimeout = 3000; connection.readTimeout = 3000
                        connection.inputStream.use { input ->
                            val output = ByteArrayOutputStream()
                            val chunk = ByteArray(8192)
                            while (output.size() <= 1_048_576) {
                                val count = input.read(chunk, 0, minOf(chunk.size, 1_048_577 - output.size()))
                                if (count < 0) break
                                output.write(chunk, 0, count)
                            }
                            output.toByteArray()
                        }
                    } finally { connection.disconnect() }
                    check(bytes.size <= 1_048_576)
                    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                    BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
                    var sample = 1
                    while (maxOf(bounds.outWidth, bounds.outHeight) / sample > 128) sample *= 2
                    val image = BitmapFactory.decodeByteArray(bytes, 0, bytes.size, BitmapFactory.Options().apply { inSampleSize = sample })
                    if (image != null) logos.put(url, image) else failedLogos.put(url, true)
                    image
                } catch (_: Exception) { failedLogos.put(url, true); null }
            }
        }
    }
    bitmap?.let { Image(it.asImageBitmap(), contentDescription = null, modifier = modifier, contentScale = ContentScale.Fit) }
}
