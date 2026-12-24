package com.audaxity.phoneactions

import android.graphics.Color
import android.graphics.Paint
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
  private const val BOTTOM = HEIGHT - 60
  private const val INDENT = 14

  private val INK = Color.rgb(0x1C, 0x1B, 0x18)
  private val DIM = Color.rgb(0x6B, 0x68, 0x60)

  private class Style(val paint: TextPaint, val before: Float, val indent: Int = 0)

  /** Each line starts with one letter: h heading, t text, p point, s small. */
  fun write(file: File, title: String, lines: List<String>) {
    val styles = mapOf(
      'h' to Style(paint(13f, bold = true), before = 16f),
      't' to Style(paint(11f), before = 10f),
      'p' to Style(paint(11f), before = 4f, indent = INDENT),
      's' to Style(paint(10f, color = DIM), before = 4f),
    )
    val document = PdfDocument()
    try {
      val pages = Pages(document)
      pages.draw(title, Style(paint(20f, bold = true), before = 0f))
      for ((index, line) in lines.withIndex()) {
        val style = styles[line.firstOrNull()] ?: continue
        val words = line.drop(1).trim()
        if (words.isEmpty()) continue
        // A heading alone at the foot of a page belongs on the next one.
        if (line[0] == 'h' && index < lines.lastIndex) pages.keep(style.before + 50f)
        pages.draw(words, style, bullet = line[0] == 'p')
      }
      pages.finish()
      file.outputStream().use { document.writeTo(it) }
    } finally {
      document.close()
    }
  }

  private class Pages(private val document: PdfDocument) {
    private val footer = paint(9f, color = DIM)
    private var number = 1
    private var page = start()
    private var y = MARGIN.toFloat()

    private fun start() =
      document.startPage(PdfDocument.PageInfo.Builder(WIDTH, HEIGHT, number).create())

    fun finish() {
      val foot = HEIGHT - 32f
      page.canvas.drawText("Shared from Audaxity", MARGIN.toFloat(), foot, footer)
      val count = number.toString()
      page.canvas.drawText(count, WIDTH - MARGIN - footer.measureText(count), foot, footer)
      document.finishPage(page)
    }

    private fun next() {
      finish()
      number += 1
      page = start()
      y = MARGIN.toFloat()
    }

    /** Starts a new page unless this much still fits on this one. */
    fun keep(height: Float) {
      if (y + height > BOTTOM) next()
    }

    fun draw(words: String, style: Style, bullet: Boolean = false) {
      val left = MARGIN + style.indent
      val width = WIDTH - MARGIN - left
      val layout = StaticLayout.Builder
        .obtain(words, 0, words.length, style.paint, width)
        .setAlignment(Layout.Alignment.ALIGN_NORMAL)
        .setLineSpacing(2f, 1.1f)
        .build()
      if (y > MARGIN) y += style.before
      // Line by line, so a paragraph can run over the end of a page.
      for (line in 0 until layout.lineCount) {
        val top = layout.getLineTop(line)
        val height = layout.getLineBottom(line) - top
        keep(height.toFloat())
        val canvas = page.canvas
        if (bullet && line == 0) {
          val middle = y + layout.getLineBaseline(0) - style.paint.textSize * 0.3f
          canvas.drawCircle(MARGIN + 4f, middle, 1.8f, style.paint)
        }
        canvas.save()
        canvas.translate(left.toFloat(), y - top)
        canvas.clipRect(0, top, width, top + height)
        layout.draw(canvas)
        canvas.restore()
        y += height
      }
    }
  }

  private fun paint(size: Float, bold: Boolean = false, color: Int = INK) =
    TextPaint(Paint.ANTI_ALIAS_FLAG).apply {
      textSize = size
      typeface = if (bold) Typeface.DEFAULT_BOLD else Typeface.DEFAULT
      this.color = color
    }
}
