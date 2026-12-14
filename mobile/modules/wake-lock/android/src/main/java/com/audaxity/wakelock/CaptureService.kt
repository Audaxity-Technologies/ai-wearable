package com.audaxity.wakelock

import android.app.*
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.MediaRecorder
import android.os.*
import org.json.JSONObject
import java.io.File
import java.time.Instant
import java.util.UUID

/** Owns capture independently of React/JS. Never restarts the mic after a kill. */
class CaptureService : Service() {
  private val thread = HandlerThread("AudaxityCapture")
  private lateinit var worker: Handler
  private var recorder: MediaRecorder? = null
  private var lock: PowerManager.WakeLock? = null
  private var session = ""
  private var seq = 0
  private var seconds = 45
  private var began = 0L
  private var elapsedBegan = 0L
  private var audio: File? = null
  /** Loudest sample seen in the current segment, 0..32767. */
  private var peak = 0
  private val sampler = object : Runnable {
    override fun run() {
      // getMaxAmplitude() reports the loudest sample SINCE THE LAST CALL,
      // so this must keep running to see anything: one reading at the end
      // would only describe the final 500ms.
      try { recorder?.let { peak = maxOf(peak, it.maxAmplitude) } } catch (_: Throwable) {}
      worker.postDelayed(this, SAMPLE_MS)
    }
  }

  override fun onCreate() {
    super.onCreate()
    thread.start()
    worker = Handler(thread.looper)
  }

  override fun onBind(intent: Intent?) = null

  override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
    if (intent?.action == STOP) {
      worker.post { finish(null) }
      return START_NOT_STICKY
    }
    if (intent == null || running) { stopIfUnused(); return START_NOT_STICKY }
    try {
      val manager = getSystemService(NotificationManager::class.java)
      if (Build.VERSION.SDK_INT >= 26) manager.createNotificationChannel(NotificationChannel(CHANNEL, "Conversation recording", NotificationManager.IMPORTANCE_LOW))
      val stop = PendingIntent.getService(this, 1, Intent(this, CaptureService::class.java).setAction(STOP), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
      val launch = packageManager.getLaunchIntentForPackage(packageName)
      val builder = if (Build.VERSION.SDK_INT >= 26) Notification.Builder(this, CHANNEL) else Notification.Builder(this)
      val notification = builder
        .setSmallIcon(android.R.drawable.ic_btn_speak_now)
        .setContentTitle("Audaxity is recording")
        .setContentText("Audio is saved on this phone. Tap Stop to finish.")
        .setOngoing(true)
        .addAction(Notification.Action.Builder(null, "Stop", stop).build())
      if (launch != null) notification.setContentIntent(PendingIntent.getActivity(this, 2, launch, PendingIntent.FLAG_IMMUTABLE))
      if (Build.VERSION.SDK_INT >= 29) startForeground(314, notification.build(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
      else startForeground(314, notification.build())
      running = true
      lastError = null
      session = intent.getStringExtra("session") ?: error("Missing session")
      seconds = intent.getIntExtra("seconds", 45).coerceIn(10, 120)
      worker.post {
        try {
          val power = getSystemService(POWER_SERVICE) as PowerManager
          lock = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "Audaxity::NativeCapture").apply {
            setReferenceCounted(false)
            acquire()
          }
          CaptureStore.update(this) { it.put("sessionId", session).put("active", false).put("startedAt", System.currentTimeMillis()).put("count", 0).put("error", JSONObject.NULL) }
          beginSegment()
          CaptureStore.update(this) { it.put("active", true) }
        } catch (error: Throwable) { finish(error.message ?: "Recording failed") }
      }
    } catch (error: Throwable) {
      lastError = error.message ?: "Microphone service could not start"
      running = false
      stopSelf()
    }
    return START_NOT_STICKY
  }

  private fun stopIfUnused() { if (!running) stopSelf() }

  @Suppress("DEPRECATION")
  private fun beginSegment() {
    val target = File(CaptureStore.directory(this), "${UUID.randomUUID()}.m4a")
    audio = target
    val next = if (Build.VERSION.SDK_INT >= 31) MediaRecorder(this) else MediaRecorder()
    recorder = next
    next.setAudioSource(MediaRecorder.AudioSource.MIC)
    next.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4)
    next.setAudioEncoder(MediaRecorder.AudioEncoder.AAC)
    next.setAudioSamplingRate(44100)
    next.setAudioEncodingBitRate(128000)
    next.setAudioChannels(1)
    next.setOutputFile(target.absolutePath)
    next.setOnErrorListener { _, _, _ -> worker.post { finish("Microphone interrupted; recording stopped.") } }
    next.prepare()
    next.start()
    began = System.currentTimeMillis()
    elapsedBegan = SystemClock.elapsedRealtime()
    // The first reading after start() is meaningless; prime it away.
    try { next.maxAmplitude } catch (_: Throwable) {}
    peak = 0
    worker.postDelayed(sampler, SAMPLE_MS)
    worker.postDelayed({
      try { endSegment(); beginSegment() }
      catch (error: Throwable) { finish(error.message ?: "Could not save audio segment") }
    }, seconds * 1000L)
  }

  private fun endSegment() {
    val current = recorder ?: return
    recorder = null
    worker.removeCallbacks(sampler)
    val loudest = peak
    val duration = (SystemClock.elapsedRealtime() - elapsedBegan) / 1000.0
    try { current.stop() } finally { current.release() }
    val completed = audio ?: error("Missing audio file")
    if (completed.length() == 0L) error("Empty audio segment")
    audio = null

    // A segment nobody spoke in is thrown away here rather than uploaded.
    //
    // Measured on this phone: a four-minute recording of a quiet room
    // produced seven segments, and four came back from Whisper as
    // invention - "The", "there is some", "The and the light is still
    // growing". Silence is what makes Whisper hallucinate, and the
    // hallucination filter downstream only catches stock phrases. Not
    // sending the audio at all is the cheaper and more reliable fix, and
    // it was in the old JS recorder until capture moved in here.
    //
    // `peak` of 0 means the measurement itself failed, which is NOT
    // evidence of silence - the segment is kept.
    if (loudest in 1 until QUIET_PEAK) {
      completed.delete()
      CaptureStore.update(this) {
        it.put("skipped", it.optInt("skipped") + 1)
        it.put("skippedSeconds", it.optDouble("skippedSeconds", 0.0) + duration)
      }
      return
    }

    val receipt = JSONObject().put("id", completed.nameWithoutExtension)
      .put("sessionId", session).put("seq", seq++)
      .put("uri", "file://${completed.absolutePath}")
      .put("startedAt", Instant.ofEpochMilli(began).toString())
      .put("durationS", duration)
      // Recorded on every receipt so the threshold can be tuned from real
      // recordings rather than from taste.
      .put("peak", loudest)
    CaptureStore.update(this) {
      it.getJSONArray("segments").put(receipt)
      it.put("count", seq)
    }
  }

  private fun finish(reason: String?) {
    worker.removeCallbacksAndMessages(null)
    var failure = reason
    try { endSegment() } catch (error: Throwable) { failure = failure ?: error.message ?: "Final audio segment could not be saved" }
    try {
      CaptureStore.update(this) {
        it.put("active", false).put("error", failure ?: JSONObject.NULL)
        val closed = it.getJSONArray("closed")
        if (session.isNotEmpty() && (0 until closed.length()).none { i -> closed.getString(i) == session }) closed.put(session)
      }
    } catch (error: Throwable) { failure = failure ?: "Could not save capture receipt: ${error.message}" }
    lastError = failure
    lock?.let { if (it.isHeld) it.release() }
    lock = null
    running = false
    stopForeground(STOP_FOREGROUND_REMOVE)
    stopSelf()
  }

  override fun onDestroy() {
    // Serialize teardown with rotation, including Android stopping the service.
    worker.post {
      if (running) finish("Android stopped recording. Completed segments are saved.")
      thread.quitSafely()
    }
    super.onDestroy()
  }

  companion object {
    const val STOP = "com.audaxity.capture.STOP"
    private const val CHANNEL = "audaxity-native-capture"
    /** How often the loudness sampler runs while a segment is recording. */
    private const val SAMPLE_MS = 500L

    /**
     * Below this peak amplitude a segment is treated as silence.
     *
     * `getMaxAmplitude()` is linear 0..32767, so 700 is about -33 dBFS.
     * Deliberately low: dropping a quiet but real sentence is far worse
     * than uploading a quiet one, and the peak is stored on every kept
     * receipt so this can be raised once there are real numbers to raise
     * it against.
     */
    private const val QUIET_PEAK = 700

    @Volatile var running = false
    @Volatile var lastError: String? = null
  }
}
