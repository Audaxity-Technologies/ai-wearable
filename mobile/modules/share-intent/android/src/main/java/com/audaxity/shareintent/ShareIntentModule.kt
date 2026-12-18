package com.audaxity.shareintent

import android.app.Activity
import android.content.Intent
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition

/**
 * Receiving text shared into the app from somewhere else.
 *
 * ## Why this needs to be native at all
 *
 * An Android share arrives as `ACTION_SEND` with its payload in intent
 * EXTRAS, not in a URL. `Linking.getInitialURL()` returns nothing for one,
 * and expo-router never sees it. There is no JavaScript-only way to read
 * `EXTRA_TEXT`, which is why this file exists.
 *
 * ## Two arrival paths, and both are real
 *
 * The activity is `launchMode="singleTask"`, so a share reaches the app in
 * one of two ways and missing either loses the share silently:
 *
 *  - **cold start** - the process is not running. The payload is on the
 *    activity's intent by the time JavaScript asks, so `getPending()`
 *    reads it directly.
 *  - **already running** - Android calls `onNewIntent` on the existing
 *    activity. Expo's `OnNewIntent` delivers it here and the module both
 *    stores it and emits, because the JS side may not be listening yet.
 *
 * So the payload is always STORED and additionally emitted. A listener that
 * attaches late still finds it, and one that attaches early is not made to
 * poll.
 *
 * ## Consumed exactly once
 *
 * `getPending()` clears what it returns, and the intent's extras are
 * cleared with it. Without that, every later `getPending()` - and every
 * development reload, which re-runs the whole JS bundle against the same
 * activity - would re-deliver the same share and save it again.
 *
 * ## Scope: text only, deliberately
 *
 * Files and images arrive as `content://` URIs in `EXTRA_STREAM`, which
 * need a content resolver, a copy into app storage, and lifetime handling
 * for a permission grant that expires. That is a separate feature. Text
 * and links are the overwhelming majority of real sharing, and shipping
 * them properly beats shipping both halves badly - so a non-text share is
 * reported as unsupported rather than silently saving nothing.
 */
class ShareIntentModule : Module() {
  /** The last share seen and not yet handed to JavaScript. */
  private var pending: Map<String, Any?>? = null

  override fun definition() = ModuleDefinition {
    Name("AudaxityShareIntent")

    Events("onShare")

    OnCreate {
      // A cold start: the share is already on the activity by the time
      // the module is constructed.
      capture(currentActivity()?.intent, consume = true)
    }

    OnNewIntent { intent ->
      if (capture(intent, consume = true)) {
        pending?.let { sendEvent("onShare", it) }
      }
    }

    /**
     * The share waiting to be handled, or null.
     *
     * Clears what it returns: see the module docs. The caller is expected
     * to have persisted or displayed it before asking again.
     */
    Function("getPending") {
      val found = pending
      pending = null
      return@Function found
    }

    /** Whether anything is waiting, without consuming it. */
    Function("hasPending") {
      return@Function pending != null
    }
  }

  private fun currentActivity(): Activity? =
    appContext.activityProvider?.currentActivity

  /**
   * Read a share out of an intent. True when there was one.
   *
   * `consume` strips the extras from the intent itself, so that a later
   * configuration change or a development reload cannot replay it. The
   * action is cleared too: `singleTask` hands back the SAME intent object
   * on every subsequent resume.
   */
  private fun capture(intent: Intent?, consume: Boolean): Boolean {
    if (intent == null) return false
    if (intent.action != Intent.ACTION_SEND) return false

    val type = intent.type ?: ""
    val text = intent.getStringExtra(Intent.EXTRA_TEXT)

    if (!type.startsWith("text/") || text.isNullOrBlank()) {
      // A file or image share. Reported so the app can say what it does
      // not yet handle, instead of appearing to have saved something.
      pending = mapOf(
        "text" to null,
        "title" to null,
        "mimeType" to type,
        "sourceApp" to sourceApp(intent),
        "unsupported" to true,
      )
      if (consume) clear(intent)
      return true
    }

    pending = mapOf(
      "text" to text,
      // A browser puts the page title here, which is often the only
      // human-readable thing about a shared link.
      "title" to intent.getStringExtra(Intent.EXTRA_SUBJECT),
      "mimeType" to type,
      "sourceApp" to sourceApp(intent),
      "unsupported" to false,
    )
    if (consume) clear(intent)
    return true
  }

  /**
   * Which app sent it, where Android is willing to say.
   *
   * `EXTRA_REFERRER` is set by well-behaved share sheets and absent from
   * plenty of others, so this is a nice-to-have and never required. No
   * package querying is attempted: that needs a `<queries>` declaration
   * and reads as profiling the user's installed apps.
   */
  private fun sourceApp(intent: Intent): String? {
    val referrer = intent.getParcelableExtra<android.net.Uri>(
      Intent.EXTRA_REFERRER
    )
    return referrer?.host ?: referrer?.toString()
  }

  private fun clear(intent: Intent) {
    intent.action = null
    intent.removeExtra(Intent.EXTRA_TEXT)
    intent.removeExtra(Intent.EXTRA_SUBJECT)
    intent.removeExtra(Intent.EXTRA_STREAM)
  }
}
