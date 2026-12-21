package app.docnest.android.ui

import android.content.ContentResolver
import android.graphics.ImageDecoder
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.pdf.PdfDocument
import android.net.Uri
import android.provider.OpenableColumns
import android.text.format.Formatter
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.KeyboardArrowRight
import androidx.compose.material.icons.outlined.CheckCircle
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.CloudUpload
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material.icons.outlined.Image
import androidx.compose.material.icons.outlined.PictureAsPdf
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer

private class Shared(val uri: Uri, val name: String, val mime: String, val size: Long?) {
    val isPdf get() = mime == "application/pdf" || name.endsWith(".pdf", ignoreCase = true)
}

private fun describe(resolver: ContentResolver, uri: Uri): Shared {
    var name = uri.lastPathSegment ?: "Shared file"
    var size: Long? = null
    runCatching {
        resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { c ->
            if (c.moveToFirst()) {
                c.getString(0)?.let { name = it }
                if (!c.isNull(1)) size = c.getLong(1)
            }
        }
    }
    return Shared(uri, name, resolver.getType(uri) ?: "application/octet-stream", size)
}

/** Photos become PDF pages (A4 width, upright as the camera saw them), all in one document. */
private fun imagesToPdf(images: List<ByteArray>): ByteArray {
    val pdf = PdfDocument()
    try {
        images.forEachIndexed { i, bytes ->
            val bitmap = ImageDecoder.decodeBitmap(ImageDecoder.createSource(ByteBuffer.wrap(bytes))) { decoder, info, _ ->
                decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                val longest = maxOf(info.size.width, info.size.height)
                if (longest > MAX_EDGE) decoder.setTargetSampleSize(Integer.highestOneBit(longest / MAX_EDGE).coerceAtLeast(1))
            }
            val width = A4_WIDTH_PT
            val height = (width * bitmap.height / bitmap.width.toFloat()).toInt().coerceAtLeast(1)
            val page = pdf.startPage(PdfDocument.PageInfo.Builder(width, height, i + 1).create())
            page.canvas.drawBitmap(bitmap, null, Rect(0, 0, width, height), Paint(Paint.FILTER_BITMAP_FLAG))
            pdf.finishPage(page)
            bitmap.recycle()
        }
        return ByteArrayOutputStream().also { pdf.writeTo(it) }.toByteArray()
    } finally {
        pdf.close()
    }
}

private const val A4_WIDTH_PT = 595
private const val MAX_EDGE = 3500

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun UploadScreen() {
    val api = LocalApi.current
    val nav = LocalNav.current
    val session = LocalSession.current
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val files = remember(session.pendingShare) { session.pendingShare.map { describe(context.contentResolver, it) } }
    val images = files.filterNot { it.isPdf }
    var combine by remember { mutableStateOf(true) }
    var folder by remember { mutableStateOf(session.pendingFolder) }
    var picking by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var progress by remember { mutableStateOf("") }
    var result by remember { mutableStateOf<String?>(null) }
    var error by remember { mutableStateOf<String?>(null) }

    fun close() {
        session.pendingShare = emptyList()
        session.pendingFolder = null
        nav.back()
    }

    fun upload() {
        busy = true
        error = null
        scope.launch {
            var created = 0
            var duplicates = 0
            val outcome = session.attempt {
                val resolver = context.contentResolver
                suspend fun read(f: Shared) = withContext(Dispatchers.IO) {
                    resolver.openInputStream(f.uri)?.use { it.readBytes() } ?: throw java.io.IOException("Cannot read ${f.name}")
                }
                // What goes to the server: PDFs as they are, photos turned into PDF pages
                val jobs = mutableListOf<Pair<String, suspend () -> ByteArray>>()
                files.filter { it.isPdf }.forEach { f -> jobs += f.name to { read(f) } }
                if (images.isNotEmpty()) {
                    if (combine) {
                        val name = if (images.size == 1) images[0].name.substringBeforeLast('.') + ".pdf" else "Photos (${images.size} pages).pdf"
                        jobs += name to { withContext(Dispatchers.Default) { imagesToPdf(images.map { read(it) }) } }
                    } else {
                        images.forEach { f -> jobs += (f.name.substringBeforeLast('.') + ".pdf") to { withContext(Dispatchers.Default) { imagesToPdf(listOf(read(f))) } } }
                    }
                }
                jobs.forEachIndexed { i, (name, bytes) ->
                    progress = if (jobs.size == 1) "Uploading…" else "Uploading ${i + 1} of ${jobs.size}…"
                    val r = api.upload(name, "application/pdf", bytes(), folder?.first)
                    if (r.duplicate) duplicates++ else created++
                }
            }
            busy = false
            outcome.onSuccess {
                nav.changed()
                result = buildString {
                    append(if (created == 1) "1 document uploaded." else "$created documents uploaded.")
                    if (duplicates > 0) append(if (duplicates == 1) " 1 was already in DocNest." else " $duplicates were already in DocNest.")
                    if (created > 0) append(" DocNest is reading it now — it appears in your inbox in a moment.")
                }
            }.onFailure { error = it.userMessage() }
        }
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("Upload to DocNest") },
                navigationIcon = { IconButton(onClick = ::close, enabled = !busy) { Icon(Icons.Outlined.Close, "Cancel") } },
            )
        },
    ) { padding ->
        Column(Modifier.fillMaxSize().padding(padding).verticalScroll(rememberScrollState()).navigationBarsPadding().padding(16.dp)) {
            val done = result
            if (done != null) {
                CenterMessage("Uploaded", done, Icons.Outlined.CheckCircle, "Done" to ::close)
                return@Column
            }
            Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
                files.forEachIndexed { i, f ->
                    if (i > 0) HorizontalDivider()
                    Row(Modifier.fillMaxWidth().padding(14.dp), verticalAlignment = Alignment.CenterVertically) {
                        Icon(if (f.isPdf) Icons.Outlined.PictureAsPdf else Icons.Outlined.Image, null, tint = MaterialTheme.colorScheme.primary)
                        Spacer(Modifier.width(12.dp))
                        Column(Modifier.weight(1f)) {
                            Text(f.name, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            f.size?.let { Text(Formatter.formatShortFileSize(context, it), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
                        }
                    }
                }
            }
            if (images.size > 1) {
                Spacer(Modifier.height(12.dp))
                Row(Modifier.fillMaxWidth().clickable { combine = !combine }.padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text("Combine photos into one document")
                        Text("Each photo becomes a page, in this order.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    Switch(checked = combine, onCheckedChange = { combine = it })
                }
            }
            Spacer(Modifier.height(12.dp))
            Row(
                Modifier.fillMaxWidth().clickable(enabled = !busy) { picking = true }.padding(vertical = 12.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(Icons.Outlined.Folder, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
                Spacer(Modifier.width(12.dp))
                Column(Modifier.weight(1f)) {
                    Text("Folder")
                    Text(
                        folder?.second ?: "Inbox — DocNest suggests a folder",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                Icon(Icons.AutoMirrored.Outlined.KeyboardArrowRight, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            Spacer(Modifier.height(24.dp))
            Button(onClick = ::upload, enabled = !busy && files.isNotEmpty(), modifier = Modifier.fillMaxWidth().height(52.dp)) {
                if (busy) {
                    CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp, color = MaterialTheme.colorScheme.onPrimary)
                    Spacer(Modifier.width(12.dp))
                    Text(progress)
                } else {
                    Icon(Icons.Outlined.CloudUpload, null); Spacer(Modifier.width(8.dp)); Text("Upload")
                }
            }
            error?.let { ErrorText(it) }
        }
    }

    if (picking) {
        FolderPicker(
            title = "Upload into",
            current = folder?.first,
            onDismiss = { picking = false },
            onPick = { id, path -> picking = false; folder = id?.let { it to path } },
        )
    }
}
