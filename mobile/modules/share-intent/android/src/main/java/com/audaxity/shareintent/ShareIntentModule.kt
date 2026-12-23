package com.audaxity.shareintent

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.provider.DocumentsContract
import android.provider.MediaStore
import android.content.ContentUris
import android.os.Build
import android.provider.OpenableColumns
import android.webkit.MimeTypeMap
import expo.modules.kotlin.Promise
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition
import java.io.File
import java.util.UUID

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
  /** The audio picker's answer, waiting for the activity result. */
  private var picking: Promise? = null

  /** The last share seen and not yet handed to JavaScript. */
  private var pending: Map<String, Any?>? = null

  override fun definition() = ModuleDefinition {
    Name("AudaxityShareIntent")

    Events("onShare")

    /**
     * Let the user choose an audio file (a call recording, a voice note).
     * Resolves with its content URI, or null when they back out.
     */
    AsyncFunction("pickAudio") { promise: Promise ->
      val activity = currentActivity()
      if (activity == null) {
        promise.resolve(null)
        return@AsyncFunction
      }
      if (picking != null) picking?.resolve(null)
      picking = promise
      val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
        addCategory(Intent.CATEGORY_OPENABLE)
        type = "audio/*"
        putExtra(Intent.EXTRA_MIME_TYPES, arrayOf("audio/*", "video/mp4", "application/ogg"))
      }
      activity.startActivityForResult(intent, PICK_AUDIO)
    }

    OnActivityResult { _, payload ->
      if (payload.requestCode != PICK_AUDIO) return@OnActivityResult
      val promise = picking ?: return@OnActivityResult
      picking = null
      val uri = payload.data?.data
      if (payload.resultCode != Activity.RESULT_OK || uri == null) {
        promise.resolve(null)
      } else {
        promise.resolve(uri.toString())
      }
    }

    /**
     * Call recordings the phone's own dialer saved after `sinceMs`, oldest
     * first. Android lets no other app record a call, so the phone records
     * and Audaxity imports. Matched by folder: every maker's recorder puts
     * calls in a folder with "call" in its name (Samsung "Recordings/Call",
     * OPPO and OnePlus "Music/Recordings/Call Recordings", Xiaomi
     * "MIUI/sound_recorder/call_rec"). Needs READ_MEDIA_AUDIO; returns an
     * empty list without it.
     */
    AsyncFunction("findCallRecordings") { sinceMs: Double ->
      val context = appContext.reactContext ?: return@AsyncFunction emptyList<Map<String, Any?>>()
      val collection = if (Build.VERSION.SDK_INT >= 29)
        MediaStore.Audio.Media.getContentUri(MediaStore.VOLUME_EXTERNAL)
      else MediaStore.Audio.Media.EXTERNAL_CONTENT_URI
      val folder = if (Build.VERSION.SDK_INT >= 29) MediaStore.Audio.Media.RELATIVE_PATH
        else MediaStore.Audio.Media.DATA
      val projection = arrayOf(
        MediaStore.Audio.Media._ID,
        MediaStore.Audio.Media.DISPLAY_NAME,
        MediaStore.Audio.Media.SIZE,
        MediaStore.Audio.Media.DATE_MODIFIED,
        MediaStore.Audio.Media.DURATION,
        MediaStore.Audio.Media.MIME_TYPE,
      )
      val found = mutableListOf<Map<String, Any?>>()
      try {
        context.contentResolver.query(
          collection,
          projection,
          "(LOWER($folder) LIKE ? OR LOWER($folder) LIKE ?) AND ${MediaStore.Audio.Media.DATE_MODIFIED} > ?",
          arrayOf("%call%", "%call_rec%", (sinceMs / 1000).toLong().toString()),
          "${MediaStore.Audio.Media.DATE_MODIFIED} ASC",
        )?.use { cursor ->
          val id = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media._ID)
          val name = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media.DISPLAY_NAME)
          val size = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media.SIZE)
          val modified = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media.DATE_MODIFIED)
          val duration = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media.DURATION)
          val mime = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media.MIME_TYPE)
          while (cursor.moveToNext() && found.size < 50) {
            found.add(mapOf(
              "id" to cursor.getLong(id).toString(),
              "uri" to ContentUris.withAppendedId(collection, cursor.getLong(id)).toString(),
              "name" to cursor.getString(name),
              "size" to cursor.getLong(size).toDouble(),
              "modifiedAt" to (cursor.getLong(modified) * 1000).toDouble(),
              "durationMs" to cursor.getLong(duration).toDouble(),
              "mimeType" to cursor.getString(mime),
            ))
          }
        }
      } catch (_: SecurityException) {
        // No permission yet: nothing can be read, which is not an error.
      }
      found
    }

    /**
     * Copy shared or picked audio into the app's cache, where it can be
     * uploaded. Off the main thread: a long call is tens of megabytes.
     * Returns the file and what Android knows about it.
     */
    AsyncFunction("copyAudio") { source: String ->
      val context = appContext.reactContext ?: throw IllegalStateException("No context")
      val uri = Uri.parse(source)
      val resolver = context.contentResolver
      var name: String? = null
      var size: Long? = null
      var modified: Long? = null
      try {
        resolver.query(uri, null, null, null, null)?.use { cursor ->
          if (cursor.moveToFirst()) {
            cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME).takeIf { it >= 0 }
              ?.let { name = cursor.getString(it) }
            cursor.getColumnIndex(OpenableColumns.SIZE).takeIf { it >= 0 }
              ?.let { if (!cursor.isNull(it)) size = cursor.getLong(it) }
            cursor.getColumnIndex(DocumentsContract.Document.COLUMN_LAST_MODIFIED)
              .takeIf { it >= 0 }
              ?.let { if (!cursor.isNull(it)) modified = cursor.getLong(it) }
          }
        }
      } catch (_: Exception) {
        // Some providers answer no queries; the file is still readable.
      }
      val mime = resolver.getType(uri) ?: "audio/mp4"
      val extension = name?.substringAfterLast('.', "")?.takeIf { it.isNotEmpty() }
        ?: MimeTypeMap.getSingleton().getExtensionFromMimeType(mime) ?: "m4a"
      val folder = File(context.cacheDir, "imports").apply { mkdirs() }
      // Old copies are never needed again once uploaded or abandoned.
      folder.listFiles()?.forEach { it.delete() }
      val target = File(folder, "${UUID.randomUUID()}.$extension")
      resolver.openInputStream(uri)?.use { input ->
        target.outputStream().use { output -> input.copyTo(output, 1 shl 16) }
      } ?: throw IllegalStateException("That file could not be opened.")
      mapOf(
        "uri" to Uri.fromFile(target).toString(),
        "name" to (name ?: target.name),
        "mimeType" to mime,
        "size" to (size ?: target.length()).toDouble(),
        "modifiedAt" to modified?.toDouble(),
      )
    }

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

    if (type.startsWith("audio/")) {
      @Suppress("DEPRECATION")
      val stream = intent.getParcelableExtra<Uri>(Intent.EXTRA_STREAM)
      if (stream != null) {
        // Only the address: the copy is made later, off the main thread.
        pending = mapOf(
          "text" to null,
          "title" to intent.getStringExtra(Intent.EXTRA_SUBJECT),
          "mimeType" to type,
          "sourceApp" to sourceApp(intent),
          "unsupported" to false,
          "audioUri" to stream.toString(),
        )
        if (consume) clear(intent)
        return true
      }
    }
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

  private companion object {
    const val PICK_AUDIO = 4127
  }
}
