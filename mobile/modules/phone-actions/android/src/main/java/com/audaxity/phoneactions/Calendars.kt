package com.audaxity.phoneactions

import android.content.ContentUris
import android.content.Context
import android.provider.CalendarContract

/** Reading the phone's calendar, for the plan and for the background job. */
internal object Calendars {
  /** Every note this app puts on an event ends with this. */
  fun wroteIt(notes: String?) = notes?.trimEnd()?.endsWith("From Audaxity.") == true

  fun between(context: Context, begin: Long, end: Long): List<Map<String, Any>> {
    // Instances, not Events: a weekly meeting is one event and many instances.
    val uri = CalendarContract.Instances.CONTENT_URI.buildUpon().let {
      ContentUris.appendId(it, begin)
      ContentUris.appendId(it, end)
      it.build()
    }
    val columns = arrayOf(
      CalendarContract.Instances.EVENT_ID,
      CalendarContract.Instances.TITLE,
      CalendarContract.Instances.BEGIN,
      CalendarContract.Instances.END,
      CalendarContract.Instances.ALL_DAY,
      CalendarContract.Instances.AVAILABILITY,
      CalendarContract.Instances.STATUS,
      CalendarContract.Instances.SELF_ATTENDEE_STATUS,
      CalendarContract.Instances.DESCRIPTION,
    )
    val found = mutableListOf<Map<String, Any>>()
    context.contentResolver.query(
      uri, columns, "${CalendarContract.Instances.VISIBLE} = 1", null, "${CalendarContract.Instances.BEGIN} ASC",
    )?.use { rows ->
      while (rows.moveToNext()) {
        // Called off, or turned down: not something they will be at.
        if (!rows.isNull(6) && rows.getInt(6) == CalendarContract.Events.STATUS_CANCELED) continue
        if (rows.getInt(7) == CalendarContract.Attendees.ATTENDEE_STATUS_DECLINED) continue
        found.add(mapOf(
          "id" to rows.getLong(0).toDouble(),
          "title" to (rows.getString(1) ?: ""),
          "begin" to rows.getLong(2).toDouble(),
          "end" to rows.getLong(3).toDouble(),
          "allDay" to (rows.getInt(4) == 1),
          "free" to (rows.getInt(5) == CalendarContract.Events.AVAILABILITY_FREE),
          "ours" to wroteIt(rows.getString(8)),
        ))
      }
    }
    return found
  }
}
