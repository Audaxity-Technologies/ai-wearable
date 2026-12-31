package com.audaxity.phoneactions

import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Canvas
import android.net.Uri
import android.os.Build
import android.provider.AlarmClock
import android.provider.CalendarContract
import android.provider.Settings
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import expo.modules.kotlin.Promise
import expo.modules.kotlin.functions.Queues
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition
import java.io.File

/**
 * What an approval does on the phone, using the apps already on it.
 *
 * No accounts and no keys: the clock app rings, the phone's calendar (and
 * whatever it syncs with, usually Google) holds the event, and WhatsApp or
 * the mail app opens with the message written. Those two cannot be sent
 * without the user's tap, which is WhatsApp's rule as well as ours.
 */
class PhoneActionsModule : Module() {
  private val context: Context
    get() = appContext.reactContext ?: error("App context unavailable")

  override fun definition() = ModuleDefinition {
    Name("AudaxityPhoneActions")

    Function("setClockAlarm") { hour: Int, minute: Int, label: String ->
      open(
        Intent(AlarmClock.ACTION_SET_ALARM)
          .putExtra(AlarmClock.EXTRA_HOUR, hour)
          .putExtra(AlarmClock.EXTRA_MINUTES, minute)
          .putExtra(AlarmClock.EXTRA_MESSAGE, label)
          .putExtra(AlarmClock.EXTRA_SKIP_UI, true)
      )
    }

    /** The event's id and its calendar's name, or null when there is no
     *  calendar to add to. */
    AsyncFunction("addCalendarEvent") { title: String, begin: Double, end: Double, zone: String, notes: String, remindMinutes: Int ->
      addEvent(title, begin.toLong(), end.toLong(), zone, notes, remindMinutes)
    }

    /** What the calendars the user has switched on hold between two instants.
     *  Read on the phone and kept there; the notes of an event never leave
     *  this function. */
    AsyncFunction("calendarEvents") { begin: Double, end: Double ->
      Calendars.between(context, begin.toLong(), end.toLong())
    }

    /** Only ever an event this app wrote. False when it is not, or is gone. */
    AsyncFunction("moveCalendarEvent") { id: Double, begin: Double, end: Double ->
      moveEvent(id.toLong(), begin.toLong(), end.toLong())
    }

    /** The same rule: only an event this app wrote. */
    AsyncFunction("removeCalendarEvent") { id: Double ->
      val uri = ContentUris.withAppendedId(CalendarContract.Events.CONTENT_URI, id.toLong())
      isOurs(uri) && context.contentResolver.delete(uri, null, null) > 0
    }

    Function("openWhatsApp") { text: String ->
      listOf("com.whatsapp", "com.whatsapp.w4b").any {
        open(Intent(Intent.ACTION_SEND).setType("text/plain").setPackage(it).putExtra(Intent.EXTRA_TEXT, text))
      }
    }

    Function("openEmail") { subject: String, body: String ->
      open(
        Intent(Intent.ACTION_SENDTO, Uri.parse("mailto:"))
          .putExtra(Intent.EXTRA_SUBJECT, subject)
          .putExtra(Intent.EXTRA_TEXT, body)
      )
    }

    Function("copyText") { text: String ->
      val clipboard = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
      clipboard.setPrimaryClip(ClipData.newPlainText("Audaxity", text))
    }

    /** Writes the notes as a PDF at `path`, which must already be ours. */
    AsyncFunction("writeNotes") { path: String, title: String, lines: List<String> ->
      NotesPdf.write(File(path), title, lines)
    }

    /** Drawn by the view itself, so the privacy lock's block on screenshots,
     *  which is about the window, does not blank it. */
    AsyncFunction("savePicture") { nativeID: String, path: String ->
      val window = appContext.currentActivity?.window ?: error("The app is not open.")
      val view = named(window.decorView, nativeID) ?: error("Nothing to picture.")
      check(view.width > 0 && view.height > 0) { "Nothing to picture yet." }
      val picture = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
      try {
        view.draw(Canvas(picture))
        File(path).outputStream().use { picture.compress(Bitmap.CompressFormat.PNG, 100, it) }
      } finally {
        picture.recycle()
      }
    }.runOnQueue(Queues.MAIN)

    /** `uri` is a content:// one: other apps cannot open our files. */
    Function("shareFile") { uri: String, mime: String, title: String ->
      val file = Uri.parse(uri)
      val send = Intent(Intent.ACTION_SEND)
        .setType(mime)
        .putExtra(Intent.EXTRA_STREAM, file)
        .putExtra(Intent.EXTRA_SUBJECT, title)
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
      // The chooser hands the read permission on only through the clip data.
      send.clipData = ClipData.newRawUri(title, file)
      open(Intent.createChooser(send, title).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
    }

    Function("openAppSettings") {
      open(
        Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS)
          .setData(Uri.fromParts("package", context.packageName, null))
      )
    }

    Function("fingerprintState") { Fingerprint.state(context) }
    Function("hasFingerprintKey") { Fingerprint.hasKey() }
    Function("forgetFingerprintKey") { Fingerprint.forget() }
    AsyncFunction("makeFingerprintKey") {
      if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) error("Needs Android 11.")
      Fingerprint.makeKey()
    }
    AsyncFunction("signWithFingerprint") { challenge: String, title: String, promise: Promise ->
      val activity = appContext.currentActivity
      if (activity == null || Build.VERSION.SDK_INT < Build.VERSION_CODES.R) {
        promise.reject("unavailable", "Fingerprint is not available here.", null)
      } else {
        Fingerprint.sign(activity, challenge, title, promise)
      }
    }.runOnQueue(Queues.MAIN)

    /** Blank in recent apps, and no screenshots or screen recording. */
    Function("hideScreen") { on: Boolean ->
      val activity = appContext.currentActivity
      activity?.runOnUiThread {
        val flag = WindowManager.LayoutParams.FLAG_SECURE
        if (on) activity.window.addFlags(flag) else activity.window.clearFlags(flag)
      }
      activity != null
    }

    Function("watchNotices") { baseUrl: String, token: String -> Notices.watch(context, baseUrl, token) }
    Function("stopNotices") { Notices.stop(context) }
    AsyncFunction("checkNotices") { Notices.check(context) }
  }

  /** The view React Native was given this `nativeID` for. */
  private fun named(view: View, nativeID: String): View? {
    // React Native's own id for it, which this module cannot name directly.
    val tag = context.resources.getIdentifier("view_tag_native_id", "id", context.packageName)
    return if (tag == 0) null else tagged(view, tag, nativeID)
  }

  private fun tagged(view: View, tag: Int, value: String): View? {
    if (view.getTag(tag) == value) return view
    if (view is ViewGroup) {
      for (index in 0 until view.childCount) tagged(view.getChildAt(index), tag, value)?.let { return it }
    }
    return null
  }

  private fun open(intent: Intent): Boolean = try {
    val activity = appContext.currentActivity
    if (activity != null) activity.startActivity(intent)
    else context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    true
  } catch (_: ActivityNotFoundException) { false } catch (_: SecurityException) { false }

  private fun addEvent(title: String, begin: Long, end: Long, zone: String, notes: String, remindMinutes: Int): Map<String, Any>? {
    val (id, name) = calendar() ?: return null
    val resolver = context.contentResolver
    val uri = resolver.insert(CalendarContract.Events.CONTENT_URI, ContentValues().apply {
      put(CalendarContract.Events.CALENDAR_ID, id)
      put(CalendarContract.Events.TITLE, title)
      put(CalendarContract.Events.DESCRIPTION, notes)
      put(CalendarContract.Events.DTSTART, begin)
      put(CalendarContract.Events.DTEND, end)
      put(CalendarContract.Events.EVENT_TIMEZONE, zone)
      put(CalendarContract.Events.HAS_ALARM, 1)
    }) ?: return null
    resolver.insert(CalendarContract.Reminders.CONTENT_URI, ContentValues().apply {
      put(CalendarContract.Reminders.EVENT_ID, ContentUris.parseId(uri))
      put(CalendarContract.Reminders.MINUTES, remindMinutes)
      put(CalendarContract.Reminders.METHOD, CalendarContract.Reminders.METHOD_ALERT)
    })
    return mapOf("id" to ContentUris.parseId(uri).toDouble(), "name" to name)
  }

  private fun isOurs(uri: Uri): Boolean {
    val columns = arrayOf(CalendarContract.Events.DESCRIPTION, CalendarContract.Events.DELETED)
    return context.contentResolver.query(uri, columns, null, null, null)?.use {
      it.moveToFirst() && Calendars.wroteIt(it.getString(0)) && it.getInt(1) == 0
    } ?: false
  }

  private fun moveEvent(id: Long, begin: Long, end: Long): Boolean {
    val uri = ContentUris.withAppendedId(CalendarContract.Events.CONTENT_URI, id)
    if (!isOurs(uri)) return false
    return context.contentResolver.update(uri, ContentValues().apply {
      put(CalendarContract.Events.DTSTART, begin)
      put(CalendarContract.Events.DTEND, end)
    }, null, null) > 0
  }

  /** The one the user most likely looks at: visible and theirs to write,
   *  a synced Google one before one that lives only on this phone. */
  private fun calendar(): Pair<Long, String>? {
    val columns = arrayOf(
      CalendarContract.Calendars._ID,
      CalendarContract.Calendars.CALENDAR_DISPLAY_NAME,
      CalendarContract.Calendars.ACCOUNT_TYPE,
      CalendarContract.Calendars.IS_PRIMARY,
    )
    val where = "${CalendarContract.Calendars.CALENDAR_ACCESS_LEVEL} >= ${CalendarContract.Calendars.CAL_ACCESS_CONTRIBUTOR} AND ${CalendarContract.Calendars.VISIBLE} = 1"
    var best: Pair<Long, String>? = null
    var bestScore = -1
    context.contentResolver.query(CalendarContract.Calendars.CONTENT_URI, columns, where, null, null)?.use { rows ->
      while (rows.moveToNext()) {
        val google = rows.getString(2) == "com.google"
        val primary = rows.getInt(3) == 1
        val score = (if (google) 2 else 0) + (if (primary) 1 else 0)
        if (score > bestScore) {
          bestScore = score
          best = rows.getLong(0) to (rows.getString(1) ?: "your calendar")
        }
      }
    }
    return best
  }
}
