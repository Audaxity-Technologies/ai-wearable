package com.audaxity.wakelock

import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.PowerManager
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition

/**
 * A partial wake lock, held while recording.
 *
 * ## Why this exists
 *
 * A measured result, not a precaution. With the app recording through
 * expo-audio's microphone foreground service, locking the screen for 150
 * seconds produced ONE segment instead of four, and the rotation only
 * happened on wake. Audio was never lost - the service kept capturing - but
 * the JavaScript interval that closes a segment and uploads it had stopped
 * running entirely.
 *
 * The usual suspect is Doze, and it was not: `dumpsys deviceidle` reported
 * `mState=ACTIVE` with `mCharging=true` throughout, and adding the app to
 * the device-idle whitelist changed nothing - still zero rotations in a
 * second 100-second test.
 *
 * The real cause is simpler. With the screen off and no wake lock held, the
 * SoC suspends. A foreground service keeps the process from being killed and
 * keeps AudioRecord fed, but it does not keep the CPU running, and
 * expo-audio's AudioRecordingService takes no wake lock of its own - there
 * is no `PowerManager` reference anywhere in it. So the native capture
 * thread survives and the JS thread does not.
 *
 * `PARTIAL_WAKE_LOCK` is the one that keeps the CPU up while allowing the
 * screen to turn off, which is exactly a phone in a pocket. `expo-keep-awake`
 * cannot do this: it holds a *screen* lock, so the display stays lit all day.
 *
 * ## The cost, stated plainly
 *
 * This prevents the device from sleeping. That is a real battery cost and a
 * genuine way to ruin someone's day if it leaks, so:
 *
 *  - the lock is not reference counted, making acquire and release
 *    idempotent - a double acquire cannot require two releases
 *  - it is released on module destroy as well as on stop, so a reloaded
 *    JS bundle in development cannot strand it
 *  - the tag is namespaced, so it is identifiable in `dumpsys power`
 */
class WakeLockModule : Module() {
  private var wakeLock: PowerManager.WakeLock? = null

  override fun definition() = ModuleDefinition {
    Name("AudaxityWakeLock")

    Function("captureSnapshot") {
      val context = appContext.reactContext ?: error("App context unavailable")
      val state = CaptureStore.read(context)
      if (state.optBoolean("active") && !CaptureService.running) {
        CaptureStore.update(context) {
          it.put("active", false).put("error", "Recording was interrupted. Completed segments were preserved; the unfinished tail may be missing.")
          it.getJSONArray("closed").put(it.getString("sessionId"))
        }
      }
      CaptureStore.read(context).apply {
        put("ready", optBoolean("active"))
        put("active", CaptureService.running)
        CaptureService.lastError?.let { put("error", it) }
      }.toString()
    }
    Function("startCapture") { session: String, seconds: Int ->
      check(appContext.currentActivity != null) { "Open Audaxity before starting recording" }
      check(!CaptureService.running) { "Already recording" }
      val context = appContext.reactContext ?: error("App context unavailable")
      val intent = Intent(context, CaptureService::class.java).putExtra("session", session).putExtra("seconds", seconds)
      if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(intent) else context.startService(intent)
      true
    }
    Function("stopCapture") {
      val context = appContext.reactContext ?: error("App context unavailable")
      if (CaptureService.running) context.startService(Intent(context, CaptureService::class.java).setAction(CaptureService.STOP))
      true
    }
    Function("acknowledgeCapture") { kind: String, id: String ->
      require(kind == "segments" || kind == "closed")
      CaptureStore.acknowledge(appContext.reactContext ?: error("App context unavailable"), kind, id)
    }

    Function("acquire") {
      val existing = wakeLock
      if (existing != null && existing.isHeld) return@Function true

      val context: Context =
        appContext.reactContext ?: return@Function false
      val power =
        context.getSystemService(Context.POWER_SERVICE) as? PowerManager
          ?: return@Function false

      val lock = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, TAG)
      // Not reference counted: one release always clears it, however many
      // times acquire was called.
      lock.setReferenceCounted(false)
      lock.acquire()
      wakeLock = lock
      lock.isHeld
    }

    Function("release") {
      val lock = wakeLock
      wakeLock = null
      if (lock != null && lock.isHeld) {
        lock.release()
      }
      true
    }

    Function("isHeld") { wakeLock?.isHeld == true }

    // A development reload tears the module down without calling stop(), and
    // a leaked PARTIAL_WAKE_LOCK would quietly drain the phone until reboot.
    OnDestroy {
      wakeLock?.let { if (it.isHeld) it.release() }
      wakeLock = null
    }
  }

  private companion object {
    const val TAG = "Audaxity::Recording"
  }
}
