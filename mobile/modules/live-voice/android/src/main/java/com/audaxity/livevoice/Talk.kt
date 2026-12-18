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
  private val token: String,
  private val onMessage: (String) -> Unit,
  private val onSpeaking: (Boolean) -> Unit,
  private val onEnd: () -> Unit,
) {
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
        webSocket.send(JSONObject().put("token", token).toString())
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
        if (count > 0) socket?.send(frame.toByteString(0, count))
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
          continue
        }
        if (!speaking) { speaking = true; onSpeaking(true) }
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
