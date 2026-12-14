package com.audaxity.wakelock

import android.content.Context
import android.util.AtomicFile
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/** Receipts stay until JS commits the segment to SQLite; audio stays until upload. */
object CaptureStore {
  fun directory(context: Context) = File(context.filesDir, "capture").apply { mkdirs() }
  private fun file(context: Context) = AtomicFile(File(directory(context), "receipts.json"))

  @Synchronized fun read(context: Context): JSONObject {
    val source = file(context)
    if (!source.baseFile.exists()) return JSONObject().put("segments", JSONArray()).put("closed", JSONArray())
    return JSONObject(source.openRead().bufferedReader().use { it.readText() })
  }

  @Synchronized fun update(context: Context, edit: (JSONObject) -> Unit) {
    val state = read(context)
    edit(state)
    val destination = file(context)
    val stream = destination.startWrite()
    try {
      stream.write(state.toString().toByteArray(Charsets.UTF_8))
      destination.finishWrite(stream)
    } catch (error: Throwable) {
      destination.failWrite(stream)
      throw error
    }
  }

  @Synchronized fun acknowledge(context: Context, key: String, id: String) = update(context) { state ->
    val rows = state.getJSONArray(key)
    val kept = JSONArray()
    for (i in 0 until rows.length()) {
      val row = rows.get(i)
      val rowId = if (row is JSONObject) row.getString("id") else row.toString()
      if (rowId != id) kept.put(row)
    }
    state.put(key, kept)
  }
}
