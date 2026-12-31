package com.audaxity.phoneactions

import android.Manifest
import android.app.*
import android.app.job.*
import android.content.*
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

/**
 * Asks the user's own server for anything new and shows it.
 *
 * In place of Firebase, which needs a project nobody has made. Android runs
 * a periodic job at most every 15 minutes, and later when it is saving
 * battery, so this is for "a message is ready", never for alarms.
 */
class NoticeJob : JobService() {
  override fun onStartJob(params: JobParameters): Boolean {
    Thread {
      Notices.check(applicationContext)
      jobFinished(params, false)
    }.start()
    return true
  }

  override fun onStopJob(params: JobParameters) = false
}

object Notices {
  private const val JOB = 7301
  private const val CHANNEL = "updates"
  private const val EVERY_MS = 15 * 60 * 1000L

  /** Not backed up: it holds the sign-in token. */
  private fun file(context: Context) = File(context.noBackupFilesDir, "notices.json")

  @Synchronized private fun read(context: Context): JSONObject? = try {
    JSONObject(file(context).readText())
  } catch (_: Throwable) { null }

  @Synchronized fun watch(context: Context, baseUrl: String, token: String) {
    val old = read(context)
    val same = old?.optString("baseUrl") == baseUrl && old.optString("token") == token
    if (!same) {
      val state = JSONObject().put("baseUrl", baseUrl).put("token", token)
      // Signing in again on the same server keeps its place.
      if (old?.optString("baseUrl") == baseUrl) state.put("cursor", old.optString("cursor"))
      file(context).writeText(state.toString())
    }
    val jobs = context.getSystemService(JobScheduler::class.java)
    if (jobs.getPendingJob(JOB) == null) {
      jobs.schedule(
        JobInfo.Builder(JOB, ComponentName(context, NoticeJob::class.java))
          .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
          .setPeriodic(EVERY_MS)
          .setPersisted(true)
          .build()
      )
    }
  }

  @Synchronized fun stop(context: Context) {
    context.getSystemService(JobScheduler::class.java).cancel(JOB)
    file(context).delete()
  }

  private val checking = Any()

  /** One at a time, so a notice is never shown twice. Its own lock: this
   *  waits on the network, and opening the app must not wait on it. */
  fun check(context: Context): Int = synchronized(checking) { fetch(context) }

  /** False when the user signed out or moved server while we were asking. */
  @Synchronized private fun advance(context: Context, asked: JSONObject, cursor: String): Boolean {
    val now = read(context) ?: return false
    if (now.optString("token") != asked.optString("token") ||
      now.optString("baseUrl") != asked.optString("baseUrl")) return false
    file(context).writeText(now.put("cursor", cursor).toString())
    return true
  }

  private fun fetch(context: Context): Int {
    val state = read(context) ?: return 0
    val cursor = state.optString("cursor")
    var url = state.getString("baseUrl").trimEnd('/') + "/v1/notices"
    if (cursor.isNotEmpty()) url += "?after=" + URLEncoder.encode(cursor, "UTF-8")
    try {
      val connection = URL(url).openConnection() as HttpURLConnection
      val reply = try {
        connection.connectTimeout = 10_000
        connection.readTimeout = 15_000
        connection.setRequestProperty("Authorization", "Bearer " + state.getString("token"))
        if (connection.responseCode != 200) return 0
        JSONObject(connection.inputStream.bufferedReader().use { it.readText() })
      } finally { connection.disconnect() }

      // Saved before showing: missing one is better than repeating it forever.
      if (!advance(context, state, reply.getString("cursor"))) return 0
      val notices = reply.getJSONArray("notices")
      for (i in 0 until notices.length()) show(context, notices.getJSONObject(i))
      return notices.length()
    } catch (_: Throwable) {
      return 0 // Server out of reach. The next run asks from the same place.
    }
  }

  /**
   * Whether something new lands on a meeting. Looked at here, because the
   * calendar does not leave the phone, and said without naming the meeting:
   * this may be read on a locked screen.
   */
  private fun clash(context: Context, notice: JSONObject): String {
    val times = notice.optJSONArray("times") ?: return ""
    if (context.checkSelfPermission(Manifest.permission.READ_CALENDAR) != PackageManager.PERMISSION_GRANTED) return ""
    try {
      for (i in 0 until minOf(times.length(), 10)) {
        val new = times.getJSONObject(i)
        val title = new.getString("title").trim()
        val begin = new.getLong("start")
        val end = new.getLong("end")
        val taken = Calendars.between(context, begin, end).any {
          val from = (it["begin"] as Double).toLong()
          it["allDay"] != true && it["free"] != true && it["ours"] != true &&
            from < end && (it["end"] as Double).toLong() > begin &&
            // Already in the calendar: the same thing, not another.
            !(from == begin && (it["title"] as String).trim().equals(title, ignoreCase = true))
        }
        val which = if (times.length() == 1) "It" else "“$title”"
        if (taken) return " $which is at the same time as something in your calendar."
      }
    } catch (_: Throwable) {
      // The notice matters more than this line on it.
    }
    return ""
  }

  private fun show(context: Context, notice: JSONObject) {
    val manager = context.getSystemService(NotificationManager::class.java)
    if (Build.VERSION.SDK_INT >= 26) {
      manager.createNotificationChannel(
        NotificationChannel(CHANNEL, "Ready for you", NotificationManager.IMPORTANCE_HIGH)
      )
    }
    val id = notice.getString("id").hashCode()
    val route = notice.optString("route", "/").trimStart('/')
    val open = Intent(Intent.ACTION_VIEW, Uri.parse("audaxity://$route"))
      .setPackage(context.packageName)
      .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    val tap = PendingIntent.getActivity(
      context, id, open, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
    )
    @Suppress("DEPRECATION")
    val builder = if (Build.VERSION.SDK_INT >= 26) Notification.Builder(context, CHANNEL)
      else Notification.Builder(context).setPriority(Notification.PRIORITY_HIGH)
    val body = notice.getString("body") + clash(context, notice)
    manager.notify(
      id,
      builder
        .setSmallIcon(android.R.drawable.ic_popup_reminder)
        .setContentTitle(notice.getString("title"))
        .setContentText(body)
        .setStyle(Notification.BigTextStyle().bigText(body))
        // It can name people and promises: hidden on a locked screen when
        // the phone is set to hide sensitive content.
        .setVisibility(Notification.VISIBILITY_PRIVATE)
        .setContentIntent(tap)
        .setAutoCancel(true)
        .build()
    )
  }
}
