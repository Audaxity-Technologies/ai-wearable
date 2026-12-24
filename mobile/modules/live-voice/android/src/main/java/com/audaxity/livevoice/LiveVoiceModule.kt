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
    Events("onMessage", "onSpeaking", "onLevel")

    Function("start") { url: String, opening: String ->
      val context = requireNotNull(appContext.reactContext).applicationContext
      synchronized(this@LiveVoiceModule) {
        if (talk?.open == true) return@Function false
        lateinit var mine: Talk
        mine = Talk(
          context, url, opening,
          onMessage = { sendEvent("onMessage", mapOf("json" to it)) },
          onSpeaking = { sendEvent("onSpeaking", mapOf("speaking" to it)) },
          onLevel = { mic, voice ->
            sendEvent(
              "onLevel",
              mapOf(
                "mic" to mic[0], "micLow" to mic[1], "micMid" to mic[2], "micHigh" to mic[3],
                "voice" to voice[0], "voiceLow" to voice[1], "voiceMid" to voice[2],
                "voiceHigh" to voice[3],
              ),
            )
          },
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

    // Mute keeps the talk open and sends silence; false when no talk is open.
    Function("setMuted") { muted: Boolean ->
      val open = synchronized(this@LiveVoiceModule) { talk }?.takeIf { it.open }
      open?.muted = muted
      open != null
    }

    /** A tap on a card, or proof of who is talking. False when no talk is open. */
    Function("send") { json: String ->
      synchronized(this@LiveVoiceModule) { talk }?.takeIf { it.open }?.tell(json) ?: false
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
