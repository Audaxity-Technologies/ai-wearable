package com.audaxity.phoneactions

import android.graphics.Typeface
import android.graphics.pdf.PdfDocument
import android.text.Layout
import android.text.StaticLayout
import android.text.TextPaint
import java.io.File

/**
 * Notes as a PDF: every app opens one, and none of them shortens it.
 *
 * Android's own text layout draws it, so Hindi is shaped as it is on screen.
 */
internal object NotesPdf {
  // A4, in points.
  private const val WIDTH = 595
  private const val HEIGHT = 842
  private const val MARGIN = 50

  fun write(file: File, title: String, text: String) {
    val heading = paint(18f, bold = true)
    val body = paint(11f, bold = false)
    val document = PdfDocument()
    try {
      var number = 1
      var page = document.startPage(PdfDocument.PageInfo.Builder(WIDTH, HEIGHT, number).create())
      var y = MARGIN.toFloat()

      fun draw(words: String, paint: TextPaint) {
        val layout = StaticLayout.Builder
          .obtain(words, 0, words.length, paint, WIDTH - 2 * MARGIN)
          .setAlignment(Layout.Alignment.ALIGN_NORMAL)
          .setLineSpacing(2f, 1.1f)
          .build()
        // Line by line, so a paragraph can run over the end of a page.
        for (line in 0 until layout.lineCount) {
          val top = layout.getLineTop(line)
          val bottom = layout.getLineBottom(line)
          if (y + (bottom - top) > HEIGHT - MARGIN) {
            document.finishPage(page)
            number += 1
            page = document.startPage(PdfDocument.PageInfo.Builder(WIDTH, HEIGHT, number).create())
            y = MARGIN.toFloat()
          }
          page.canvas.save()
          page.canvas.translate(MARGIN.toFloat(), y - top)
          page.canvas.clipRect(0, top, WIDTH - 2 * MARGIN, bottom)
          layout.draw(page.canvas)
          page.canvas.restore()
          y += bottom - top
        }
      }

      draw(title, heading)
      y += 8f
      for (paragraph in text.split("\n")) {
        if (paragraph.isBlank()) y += 9f else draw(paragraph, body)
      }
      document.finishPage(page)
      file.outputStream().use { document.writeTo(it) }
    } finally {
      document.close()
    }
  }

  private fun paint(size: Float, bold: Boolean) = TextPaint(TextPaint.ANTI_ALIAS_FLAG).apply {
    textSize = size
    typeface = if (bold) Typeface.DEFAULT_BOLD else Typeface.DEFAULT
  }
}
