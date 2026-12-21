package app.docnest.android.share

import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.os.ParcelFileDescriptor
import android.print.PageRange
import android.print.PrintAttributes
import android.print.PrintDocumentAdapter
import android.print.PrintDocumentInfo
import android.print.PrintManager
import android.os.Bundle
import android.os.CancellationSignal
import android.provider.OpenableColumns
import android.system.Os
import android.system.OsConstants
import java.io.FileNotFoundException
import java.io.FileOutputStream
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap

private const val MFD_CLOEXEC = 1 // linux/memfd.h

/**
 * A file that exists only in RAM (memfd), seekable like a real file. Used for the PDF renderer
 * and for handing documents to other apps, so no document is ever written to the phone's storage.
 */
fun memoryFile(name: String, bytes: ByteArray): ParcelFileDescriptor {
    val fd = Os.memfd_create(name.take(60), MFD_CLOEXEC)
    try {
        var written = 0
        while (written < bytes.size) written += Os.write(fd, bytes, written, bytes.size - written)
        Os.lseek(fd, 0, OsConstants.SEEK_SET)
        return ParcelFileDescriptor.dup(fd)
    } finally {
        Os.close(fd)
    }
}

/** Documents currently offered to other apps. Cleared when the app locks. */
object MemoryFiles {
    private class Entry(val name: String, val bytes: ByteArray)

    private val entries = ConcurrentHashMap<String, Entry>()

    /** A content:// URI another app can read once it is granted (FLAG_GRANT_READ_URI_PERMISSION). */
    fun offer(context: Context, name: String, bytes: ByteArray): Uri {
        val key = UUID.randomUUID().toString()
        entries[key] = Entry(name, bytes)
        return Uri.Builder().scheme("content").authority("${context.packageName}.files")
            .appendPath(key).appendPath(name).build()
    }

    fun clear() = entries.clear()

    internal fun get(uri: Uri): Pair<String, ByteArray>? =
        uri.pathSegments.firstOrNull()?.let { entries[it] }?.let { it.name to it.bytes }
}

class MemoryFileProvider : ContentProvider() {
    override fun onCreate() = true

    override fun getType(uri: Uri) = "application/pdf"

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
        if (mode != "r") throw SecurityException("read only")
        val (name, bytes) = MemoryFiles.get(uri) ?: throw FileNotFoundException("No longer shared")
        return memoryFile(name, bytes)
    }

    override fun query(uri: Uri, projection: Array<out String>?, s: String?, a: Array<out String>?, o: String?): Cursor {
        val (name, bytes) = MemoryFiles.get(uri) ?: throw FileNotFoundException("No longer shared")
        val columns = projection ?: arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE)
        return MatrixCursor(columns, 1).apply {
            addRow(columns.map { if (it == OpenableColumns.SIZE) bytes.size.toLong() else if (it == OpenableColumns.DISPLAY_NAME) name else null })
        }
    }

    override fun insert(uri: Uri, values: ContentValues?) = throw UnsupportedOperationException()
    override fun delete(uri: Uri, s: String?, a: Array<out String>?) = throw UnsupportedOperationException()
    override fun update(uri: Uri, v: ContentValues?, s: String?, a: Array<out String>?) = throw UnsupportedOperationException()
}

/** A file name for the PDF, from the document's title. */
fun pdfName(title: String): String =
    title.map { if (it.isLetterOrDigit() || it in " -_.") it else '_' }.joinToString("").trim(' ', '_', '.').take(80)
        .ifEmpty { "document" } + ".pdf"

/** Hands the PDF to Android's print system (any printer or "Save as PDF" the phone offers). */
fun printPdf(context: Context, title: String, bytes: ByteArray, pages: Int) {
    val name = pdfName(title)
    context.getSystemService(PrintManager::class.java).print(
        name,
        object : PrintDocumentAdapter() {
            override fun onLayout(
                old: PrintAttributes?, new: PrintAttributes, cancel: CancellationSignal,
                callback: LayoutResultCallback, extras: Bundle?,
            ) {
                if (cancel.isCanceled) return callback.onLayoutCancelled()
                val info = PrintDocumentInfo.Builder(name)
                    .setContentType(PrintDocumentInfo.CONTENT_TYPE_DOCUMENT)
                    .setPageCount(if (pages > 0) pages else PrintDocumentInfo.PAGE_COUNT_UNKNOWN)
                    .build()
                callback.onLayoutFinished(info, old != new)
            }

            override fun onWrite(
                range: Array<out PageRange>, destination: ParcelFileDescriptor,
                cancel: CancellationSignal, callback: WriteResultCallback,
            ) {
                try {
                    FileOutputStream(destination.fileDescriptor).use { it.write(bytes) }
                    callback.onWriteFinished(arrayOf(PageRange.ALL_PAGES))
                } catch (e: Exception) {
                    callback.onWriteFailed(e.message)
                }
            }
        },
        null,
    )
}

/** Opens the system share sheet for PDFs held in memory (title, bytes). DocNest itself is left out. */
fun sharePdfs(context: android.content.Context, files: List<Pair<String, ByteArray>>) {
    if (files.isEmpty()) return
    val uris = files.map { (title, bytes) -> MemoryFiles.offer(context, pdfName(title), bytes) }
    val send = if (uris.size == 1) {
        android.content.Intent(android.content.Intent.ACTION_SEND).putExtra(android.content.Intent.EXTRA_STREAM, uris[0])
            .putExtra(android.content.Intent.EXTRA_SUBJECT, files[0].first)
    } else {
        android.content.Intent(android.content.Intent.ACTION_SEND_MULTIPLE)
            .putParcelableArrayListExtra(android.content.Intent.EXTRA_STREAM, ArrayList(uris))
    }.apply {
        type = "application/pdf"
        clipData = android.content.ClipData.newRawUri("", uris[0]).also { c -> uris.drop(1).forEach { c.addItem(android.content.ClipData.Item(it)) } }
        addFlags(android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION)
    }
    val chooser = android.content.Intent.createChooser(send, if (uris.size == 1) "Share document" else "Share ${uris.size} documents")
        .putExtra(android.content.Intent.EXTRA_EXCLUDE_COMPONENTS, arrayOf(android.content.ComponentName(context, app.docnest.android.MainActivity::class.java)))
    context.startActivity(chooser)
}

/** Writes the PDFs into a folder the user picked in the system dialog: a deliberate export, like a download on the web. */
fun savePdfs(context: Context, tree: Uri, files: List<Pair<String, ByteArray>>) {
    val resolver = context.contentResolver
    val dir = android.provider.DocumentsContract.buildDocumentUriUsingTree(
        tree, android.provider.DocumentsContract.getTreeDocumentId(tree),
    )
    for ((title, bytes) in files) {
        val file = android.provider.DocumentsContract.createDocument(resolver, dir, "application/pdf", pdfName(title))
            ?: throw java.io.IOException("Could not create ${pdfName(title)}")
        resolver.openOutputStream(file)!!.use { it.write(bytes) }
    }
}
