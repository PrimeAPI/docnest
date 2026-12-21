package app.docnest.android.pdf

import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.pdf.PdfRenderer
import app.docnest.android.share.memoryFile
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.withContext

/** A PDF held in memory and rendered page by page. PdfRenderer is not thread-safe: one thread does all of it. */
class PdfDoc private constructor(private val renderer: PdfRenderer, val bytes: ByteArray) : AutoCloseable {
    val pageCount: Int = renderer.pageCount

    /** Width / height of each page. */
    val aspect: List<Float> = (0 until pageCount).map { i ->
        renderer.openPage(i).use { it.width.toFloat() / it.height.coerceAtLeast(1) }
    }

    private var closed = false

    suspend fun render(index: Int, widthPx: Int): Bitmap? = withContext(thread) {
        if (closed) return@withContext null
        renderer.openPage(index).use { page ->
            val width = widthPx.coerceIn(200, 2400)
            val height = (width.toFloat() * page.height / page.width).toInt().coerceAtLeast(1)
            Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888).also {
                it.eraseColor(Color.WHITE)
                page.render(it, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
            }
        }
    }

    override fun close() {
        // On the renderer's thread, after any page that is being drawn.
        kotlinx.coroutines.runBlocking(thread) {
            if (!closed) {
                closed = true
                renderer.close()
            }
        }
    }

    companion object {
        @OptIn(ExperimentalCoroutinesApi::class)
        private val thread = Dispatchers.IO.limitedParallelism(1)

        suspend fun open(bytes: ByteArray): PdfDoc = withContext(thread) {
            PdfDoc(PdfRenderer(memoryFile("document.pdf", bytes)), bytes)
        }
    }
}
