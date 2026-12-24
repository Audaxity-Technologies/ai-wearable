package com.audaxity.livevoice

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioFocusRequest
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import android.os.Build
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.concurrent.thread
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import okio.ByteString.Companion.toByteString
import org.json.JSONObject

private const val MIC_RATE = 16_000
private const val VOICE_RATE = 24_000
private const val FRAME_BYTES = 3_200 // 100 ms

/** One conversation. Used once; a new one is made for the next. */
class Talk(
  private val context: Context,
  private val url: String,
  /** The first message: the sign-in token and what this app can do. JSON. */
  private val opening: String,
  private val onMessage: (String) -> Unit,
  private val onSpeaking: (Boolean) -> Unit,
  private val onEnd: () -> Unit,
  /**
   * What the microphone and Audaxity's voice sound like right now, each as
   * [loudness, low, mid, high], all 0..1. For drawing only.
   */
  private val onLevel: (DoubleArray, DoubleArray) -> Unit = { _, _ -> },
) {
  private val micBands = Bands(MIC_RATE)
  private val voiceBands = Bands(VOICE_RATE)
  @Volatile private var micLevel = DoubleArray(4)
  @Volatile private var voiceLevel = DoubleArray(4)
  @Volatile private var lastLevelAt = 0L

  /** Muted: the talk stays open, but silence is sent in place of the room. */
  @Volatile var muted = false

  /** At most ~12 a second: enough for a smooth orb, cheap for the bridge. */
  private fun reportLevel() {
    val now = System.currentTimeMillis()
    if (now - lastLevelAt < 80) return
    lastLevelAt = now
    onLevel(micLevel, voiceLevel)
  }

  private val ended = AtomicBoolean(false)
  private val audio = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
  private val queue = LinkedBlockingQueue<ByteArray>()
  private val client = OkHttpClient.Builder()
    .connectTimeout(10, TimeUnit.SECONDS)
    .readTimeout(0, TimeUnit.SECONDS)
    .pingInterval(20, TimeUnit.SECONDS)
    .build()

  @Volatile private var socket: WebSocket? = null
  @Volatile private var track: AudioTrack? = null
  private var focus: AudioFocusRequest? = null
  private var modeBefore = AudioManager.MODE_NORMAL
  private var routed = false

  val open: Boolean get() = !ended.get()

  fun start() {
    val request = try {
      Request.Builder().url(url).build()
    } catch (_: IllegalArgumentException) {
      return end("bad_address")
    }
    socket = client.newWebSocket(request, object : WebSocketListener() {
      override fun onOpen(webSocket: WebSocket, response: Response) {
        // The token travels inside the connection, never in its address.
        webSocket.send(opening)
      }

      override fun onMessage(webSocket: WebSocket, text: String) {
        if (!open) return
        when (JSONObject(text).optString("type")) {
          // Only now: nothing is recorded before somebody is listening.
          "ready" -> begin()
          "interrupted" -> hush()
        }
        this@Talk.onMessage(text)
      }

      override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
        if (open) queue.offer(bytes.toByteArray())
      }

      override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
        webSocket.close(1000, null)
        end("server", reason)
      }

      override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) =
        end("unreachable")
    })
  }

  fun tell(json: String): Boolean = socket?.send(json) ?: false

  /** Idempotent, and safe from any thread. */
  fun end(why: String, detail: String = "") {
    if (!ended.compareAndSet(false, true)) return
    socket?.let {
      if (why == "done" || why == "background") it.send("""{"type":"done"}""")
      it.close(1000, null)
    }
    // Lets `done` leave, then frees the threads.
    client.dispatcher.executorService.shutdown()
    releaseRoute()
    onSpeaking(false)
    onMessage(
      JSONObject().put("type", "closed").put("why", why).put("detail", detail).toString(),
    )
    onEnd()
  }

  private fun begin() {
    try {
      takeRoute()
      thread(name = "live-voice-out") { guarded("speaker") { play() } }
      thread(name = "live-voice-in") { guarded("microphone") { listen() } }
    } catch (_: Exception) {
      end("speaker")
    }
  }

  private fun guarded(part: String, work: () -> Unit) {
    try {
      work()
    } catch (_: Exception) {
      end(part)
    }
  }

  /** Cut off mid-word: the user is talking. */
  private fun hush() {
    queue.clear()
    track?.let {
      try {
        it.pause()
        it.flush()
        it.play()
      } catch (_: IllegalStateException) {
        // Released between the check and the call.
      }
    }
    onSpeaking(false)
  }

  // The microphone permission is asked for, and checked, by the screen.
  @SuppressLint("MissingPermission")
  private fun listen() {
    val mono = AudioFormat.CHANNEL_IN_MONO
    val pcm = AudioFormat.ENCODING_PCM_16BIT
    val least = AudioRecord.getMinBufferSize(MIC_RATE, mono, pcm)
    val record = AudioRecord(
      MediaRecorder.AudioSource.VOICE_COMMUNICATION,
      MIC_RATE, mono, pcm, maxOf(least, FRAME_BYTES * 4),
    )
    if (record.state != AudioRecord.STATE_INITIALIZED) {
      record.release()
      return end("microphone")
    }
    val echo = if (AcousticEchoCanceler.isAvailable()) {
      AcousticEchoCanceler.create(record.audioSessionId)?.apply { enabled = true }
    } else null
    val noise = if (NoiseSuppressor.isAvailable()) {
      NoiseSuppressor.create(record.audioSessionId)?.apply { enabled = true }
    } else null
    try {
      record.startRecording()
      val frame = ByteArray(FRAME_BYTES)
      while (open) {
        val count = record.read(frame, 0, frame.size)
        if (count < 0) return end("microphone")
        if (count > 0) {
          if (muted) java.util.Arrays.fill(frame, 0, count, 0.toByte())
          socket?.send(frame.toByteString(0, count))
          micLevel = micBands.analyse(frame, count)
          reportLevel()
        }
      }
    } finally {
      echo?.release()
      noise?.release()
      try { record.stop() } catch (_: IllegalStateException) {}
      record.release()
    }
  }

  private fun play() {
    val mono = AudioFormat.CHANNEL_OUT_MONO
    val pcm = AudioFormat.ENCODING_PCM_16BIT
    val least = AudioTrack.getMinBufferSize(VOICE_RATE, mono, pcm)
    val output = AudioTrack.Builder()
      .setAudioAttributes(voice())
      .setAudioFormat(
        AudioFormat.Builder().setSampleRate(VOICE_RATE).setChannelMask(mono)
          .setEncoding(pcm).build(),
      )
      .setBufferSizeInBytes(maxOf(least, VOICE_RATE / 5 * 2)) // 200 ms
      .setTransferMode(AudioTrack.MODE_STREAM)
      .build()
    track = output
    var speaking = false
    try {
      output.play()
      while (open) {
        val chunk = queue.poll(300, TimeUnit.MILLISECONDS)
        if (chunk == null) {
          if (speaking) { speaking = false; onSpeaking(false) }
          voiceLevel = DoubleArray(4)
          reportLevel()
          continue
        }
        if (!speaking) { speaking = true; onSpeaking(true) }
        voiceLevel = voiceBands.analyse(chunk, chunk.size)
        reportLevel()
        output.write(chunk, 0, chunk.size)
      }
    } finally {
      track = null
      output.release()
    }
  }

  private fun voice() = AudioAttributes.Builder()
    .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
    .build()

  /** A phone call's audio path, on the loudspeaker unless a headset is on. */
  @Synchronized
  private fun takeRoute() {
    if (!open) return
    modeBefore = audio.mode
    routed = true
    val request = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
      .setAudioAttributes(voice())
      .setOnAudioFocusChangeListener { change ->
        // A real call came in, or another app took the sound for good.
        if (change == AudioManager.AUDIOFOCUS_LOSS ||
          change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT) end("interrupted")
      }
      .build()
    focus = request
    audio.requestAudioFocus(request)
    audio.mode = AudioManager.MODE_IN_COMMUNICATION
    if (Build.VERSION.SDK_INT >= 31) {
      val devices = audio.availableCommunicationDevices
      val headset = devices.firstOrNull {
        it.type in setOf(
          AudioDeviceInfo.TYPE_WIRED_HEADSET, AudioDeviceInfo.TYPE_WIRED_HEADPHONES,
          AudioDeviceInfo.TYPE_USB_HEADSET, AudioDeviceInfo.TYPE_BLUETOOTH_SCO,
          AudioDeviceInfo.TYPE_BLE_HEADSET,
        )
      }
      val speaker = devices.firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER }
      (headset ?: speaker)?.let { audio.setCommunicationDevice(it) }
    } else {
      @Suppress("DEPRECATION")
      audio.isSpeakerphoneOn = !audio.isWiredHeadsetOn
    }
  }

  @Synchronized
  private fun releaseRoute() {
    if (!routed) return
    routed = false
    if (Build.VERSION.SDK_INT >= 31) {
      audio.clearCommunicationDevice()
    } else {
      @Suppress("DEPRECATION")
      audio.isSpeakerphoneOn = false
    }
    audio.mode = modeBefore
    focus?.let { audio.abandonAudioFocusRequest(it) }
    focus = null
  }
}

/**
 * 16-bit little-endian PCM to [loudness, low, mid, high], each 0..1.
 *
 * Loudness is RMS in decibels (quiet room about -50 dB is 0, loud speech
 * -10 dB is 1). The bands come from one 512-point FFT of the newest audio
 * in the buffer: low is the voice's body (60-300 Hz), mid its vowels
 * (300-2000 Hz), high its consonants and breath (2000 Hz up). Speech has far
 * less energy up high, so each band has its own floor.
 */
internal class Bands(private val rate: Int) {
  private val n = 512
  private val re = DoubleArray(n)
  private val im = DoubleArray(n)
  private val hann = DoubleArray(n) { 0.5 - 0.5 * Math.cos(2 * Math.PI * it / (n - 1)) }

  fun analyse(pcm: ByteArray, count: Int): DoubleArray {
    val out = DoubleArray(4)
    val samples = count / 2
    if (samples == 0) return out
    var sum = 0.0
    val from = maxOf(0, samples - n)
    for (i in 0 until samples) {
      val lo = pcm[2 * i].toInt() and 0xFF
      val hi = pcm[2 * i + 1].toInt()
      val v = ((hi shl 8) or lo).toShort() / 32768.0
      sum += v * v
      if (i >= from) re[i - from] = v * hann[i - from]
    }
    for (i in (samples - from) until n) re[i] = 0.0
    java.util.Arrays.fill(im, 0.0)
    out[0] = scaled(Math.sqrt(sum / samples), -50.0, -10.0)
    fft()
    val perBin = rate.toDouble() / n
    out[1] = scaled(band(60.0, 300.0, perBin), -52.0, -14.0)
    out[2] = scaled(band(300.0, 2000.0, perBin), -55.0, -16.0)
    out[3] = scaled(band(2000.0, minOf(8000.0, rate / 2.0), perBin), -68.0, -30.0)
    return out
  }

  /** The band's amplitude, where a full-scale tone in it reads about 1. */
  private fun band(fromHz: Double, toHz: Double, perBin: Double): Double {
    val a = maxOf(1, (fromHz / perBin).toInt())
    val b = minOf(n / 2 - 1, (toHz / perBin).toInt())
    var sum = 0.0
    for (k in a..b) sum += re[k] * re[k] + im[k] * im[k]
    return Math.sqrt(sum) / (n / 4.0)
  }

  private fun scaled(amplitude: Double, floorDb: Double, topDb: Double): Double {
    if (amplitude <= 0.0) return 0.0
    val db = 20 * Math.log10(amplitude)
    return ((db - floorDb) / (topDb - floorDb)).coerceIn(0.0, 1.0)
  }

  /** In-place radix-2 FFT of `re`/`im`. */
  private fun fft() {
    var j = 0
    for (i in 1 until n) {
      var bit = n shr 1
      while (j and bit != 0) { j = j xor bit; bit = bit shr 1 }
      j = j xor bit
      if (i < j) {
        val tr = re[i]; re[i] = re[j]; re[j] = tr
        val ti = im[i]; im[i] = im[j]; im[j] = ti
      }
    }
    var len = 2
    while (len <= n) {
      val angle = -2 * Math.PI / len
      val wr = Math.cos(angle)
      val wi = Math.sin(angle)
      var i = 0
      while (i < n) {
        var cr = 1.0
        var ci = 0.0
        for (k in 0 until len / 2) {
          val a = i + k
          val b = a + len / 2
          val xr = re[b] * cr - im[b] * ci
          val xi = re[b] * ci + im[b] * cr
          re[b] = re[a] - xr; im[b] = im[a] - xi
          re[a] += xr; im[a] += xi
          val nr = cr * wr - ci * wi
          ci = cr * wi + ci * wr
          cr = nr
        }
        i += len
      }
      len = len shl 1
    }
  }
}
