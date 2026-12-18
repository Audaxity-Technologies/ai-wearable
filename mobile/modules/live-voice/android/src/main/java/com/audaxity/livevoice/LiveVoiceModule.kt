package com.audaxity.livevoice

import android.view.WindowManager
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition

/**
 * A live conversation: microphone up, voice down, one socket.
 *
 * Native because the two hard parts are: the phone must not hear itself
 * (echo cancelling needs the "voice call" audio path on both ends), and its
 * voice must stop the instant the user talks over it.
 */
class LiveVoiceModule : Module() {
  private var talk: Talk? = null

  override fun definition() = ModuleDefinition {
    Name("AudaxityLiveVoice")
    Events("onMessage", "onSpeaking")

    Function("start") { url: String, token: String ->
      val context = requireNotNull(appContext.reactContext).applicationContext
      synchronized(this@LiveVoiceModule) {
        if (talk?.open == true) return@Function false
        lateinit var mine: Talk
        mine = Talk(
          context, url, token,
          onMessage = { sendEvent("onMessage", mapOf("json" to it)) },
          onSpeaking = { sendEvent("onSpeaking", mapOf("speaking" to it)) },
          onEnd = {
            val last = synchronized(this@LiveVoiceModule) { talk === mine }
            if (last) keepScreenOn(false)
          },
        )
        talk = mine
        keepScreenOn(true)
        mine.start()
        true
      }
    }

    Function("stop") { synchronized(this@LiveVoiceModule) { talk }?.end("done") }

    // Android silences the microphone of an app nobody is looking at. An
    // open conversation that cannot hear is worse than an ended one.
    OnActivityEntersBackground {
      synchronized(this@LiveVoiceModule) { talk }?.end("background")
    }
    OnDestroy { synchronized(this@LiveVoiceModule) { talk }?.end("closed") }
  }

  private fun keepScreenOn(on: Boolean) {
    val activity = appContext.currentActivity ?: return
    activity.runOnUiThread {
      val flag = WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
      if (on) activity.window.addFlags(flag) else activity.window.clearFlags(flag)
    }
  }
}
