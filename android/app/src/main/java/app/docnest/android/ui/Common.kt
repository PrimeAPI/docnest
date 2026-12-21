package app.docnest.android.ui

import android.graphics.BitmapFactory
import android.util.LruCache
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Description
import androidx.compose.material.icons.outlined.ErrorOutline
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import app.docnest.android.R
import app.docnest.android.Session
import app.docnest.android.api.Api
import app.docnest.android.api.DocumentItem
import app.docnest.android.api.SignedOutException
import app.docnest.android.api.Snippet
import java.io.IOException
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import kotlinx.coroutines.CancellationException

val LocalSession = staticCompositionLocalOf<Session> { error("no session") }
val LocalApi = staticCompositionLocalOf<Api> { error("no api") }

/** A message for the user, from anything a call can throw. */
fun Throwable.userMessage(): String = when (this) {
    is app.docnest.android.api.ApiException -> message ?: "Something went wrong."
    is SecurityException -> "DocNest may not read this file. Share it again from the other app."
    is IOException -> "No connection to DocNest. Check your internet connection."
    else -> message ?: "Something went wrong."
}

/** Runs a call; a revoked phone goes back to pairing, other errors are returned as a message. */
suspend fun <T> Session.attempt(block: suspend () -> T): Result<T> = try {
    Result.success(block())
} catch (e: CancellationException) {
    throw e
} catch (e: SignedOutException) {
    signedOut("This phone was signed out in DocNest. Pair it again to continue.")
    Result.failure(e)
} catch (e: Exception) {
    Result.failure(e)
}

class Loaded<T>(val data: T?, val error: String?, val loading: Boolean, val reload: () -> Unit)

/** Loads data for a screen; `reload()` fetches again and keeps showing the old data meanwhile. */
@Composable
fun <T> rememberLoad(vararg keys: Any?, fetch: suspend () -> T): Loaded<T> {
    val session = LocalSession.current
    var version by remember { mutableIntStateOf(0) }
    var data by remember(*keys) { mutableStateOf<T?>(null) }
    var error by remember(*keys) { mutableStateOf<String?>(null) }
    var loading by remember(*keys) { mutableStateOf(true) }
    LaunchedEffect(*keys, version) {
        loading = true
        session.attempt { fetch() }
            .onSuccess { data = it; error = null }
            .onFailure { error = it.userMessage() }
        loading = false
    }
    return Loaded(data, error, loading) { version++ }
}

// --- Thumbnails (memory only) --------------------------------------------------------------------

object Thumbnails {
    private val cache = object : LruCache<String, ImageBitmap>(24 * 1024 * 1024) {
        override fun sizeOf(key: String, value: ImageBitmap) = value.width * value.height * 4
    }
    private val missing = mutableSetOf<String>()

    fun get(id: String): ImageBitmap? = cache.get(id)
    fun put(id: String, image: ImageBitmap) { cache.put(id, image) }
    fun isMissing(id: String) = id in missing
    fun markMissing(id: String) { missing += id }
    fun clear() {
        cache.evictAll()
        missing.clear()
    }
}

@Composable
fun Thumb(id: String, modifier: Modifier = Modifier, width: Dp = 52.dp, height: Dp = 68.dp, enabled: Boolean = true) {
    val api = LocalApi.current
    var image by remember(id) { mutableStateOf(Thumbnails.get(id)) }
    LaunchedEffect(id, enabled) {
        if (image != null || !enabled || Thumbnails.isMissing(id)) return@LaunchedEffect
        runCatching { api.thumbnail(id) }
            .mapCatching { BitmapFactory.decodeByteArray(it, 0, it.size)!!.asImageBitmap() }
            .onSuccess { Thumbnails.put(id, it); image = it }
            .onFailure { if (it is app.docnest.android.api.ApiException) Thumbnails.markMissing(id) }
    }
    val shape = RoundedCornerShape(6.dp)
    Box(
        modifier
            .size(width, height)
            .clip(shape)
            .background(MaterialTheme.colorScheme.surfaceContainer)
            .border(1.dp, MaterialTheme.colorScheme.outlineVariant, shape),
        contentAlignment = Alignment.Center,
    ) {
        image?.let {
            Image(it, contentDescription = null, contentScale = ContentScale.Crop, alignment = Alignment.TopCenter, modifier = Modifier.fillMaxSize())
        } ?: Icon(Icons.Outlined.Description, null, tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(22.dp))
    }
}

// --- Formatting -------------------------------------------------------------------------------------

private val dateFormat = DateTimeFormatter.ofLocalizedDate(FormatStyle.MEDIUM)

fun formatDate(iso: String?): String? = iso?.let {
    runCatching { LocalDate.parse(it.take(10)).format(dateFormat) }.getOrNull()
}

fun formatDateTime(iso: String?): String? = iso?.let {
    runCatching {
        OffsetDateTime.parse(it).atZoneSameInstant(java.time.ZoneId.systemDefault())
            .format(DateTimeFormatter.ofLocalizedDateTime(FormatStyle.MEDIUM, FormatStyle.SHORT))
    }.getOrNull()
}

/** "3 Mar 2026 · Stadtwerke" (the date first, so a long sender never hides it) */
fun DocumentItem.subtitle(): String =
    listOfNotNull(formatDate(documentDate) ?: formatDate(uploadedAt), correspondent?.name).joinToString(" · ")

// --- Building blocks ------------------------------------------------------------------------------

@Composable
fun Logo(size: Dp = 72.dp) {
    Box(
        Modifier.size(size).clip(RoundedCornerShape(size * 0.22f)).background(Brand),
        contentAlignment = Alignment.Center,
    ) {
        Image(painterResource(R.drawable.ic_launcher_foreground), null, Modifier.size(size * 1.5f))
    }
}

@Composable
fun DocumentRow(
    doc: DocumentItem,
    modifier: Modifier = Modifier,
    showFolder: Boolean = true,
    selected: Boolean = false,
    trailing: @Composable (() -> Unit)? = null,
) {
    Row(
        modifier
            .background(if (selected) MaterialTheme.colorScheme.secondaryContainer else Color.Transparent)
            .padding(horizontal = 16.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (selected) {
            Box(Modifier.size(width = 44.dp, height = 58.dp), contentAlignment = Alignment.Center) {
                Icon(Icons.Rounded.CheckCircle, "Selected", tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(32.dp))
            }
        } else {
            Thumb(doc.id, width = 44.dp, height = 58.dp, enabled = !doc.processing)
        }
        Spacer(Modifier.width(14.dp))
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (!doc.isRead) {
                    Box(Modifier.size(8.dp).clip(RoundedCornerShape(4.dp)).background(MaterialTheme.colorScheme.primary))
                    Spacer(Modifier.width(6.dp))
                }
                Text(
                    doc.title,
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = if (doc.isRead) FontWeight.Medium else FontWeight.SemiBold,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f, fill = false),
                )
                if (doc.isImportant) {
                    Spacer(Modifier.width(4.dp))
                    Icon(Icons.Rounded.Star, "Important", tint = MaterialTheme.colorScheme.tertiary, modifier = Modifier.size(16.dp))
                }
            }
            val sub = doc.subtitle()
            if (sub.isNotEmpty()) Text(sub, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
            doc.snippet?.let { SnippetText(it) }
            when {
                doc.processing -> Text("Processing…", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.primary)
                doc.failed -> Text("Processing failed", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.error)
                showFolder && doc.folder != null && doc.snippet == null -> Text(
                    doc.folder.path, style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
            }
        }
        trailing?.let { Spacer(Modifier.width(8.dp)); it() }
    }
}

@Composable
private fun SnippetText(snippet: Snippet) {
    val text = buildAnnotatedString {
        var at = 0
        for (h in snippet.highlights.sortedBy { it.firstOrNull() ?: 0 }) {
            val (start, end) = (h.getOrNull(0) ?: continue) to (h.getOrNull(1) ?: continue)
            if (start < at || end > snippet.text.length || start >= end) continue
            append(snippet.text.substring(at, start))
            withStyle(SpanStyle(fontWeight = FontWeight.SemiBold, background = MaterialTheme.colorScheme.tertiaryContainer)) {
                append(snippet.text.substring(start, end))
            }
            at = end
        }
        append(snippet.text.substring(at.coerceAtMost(snippet.text.length)))
    }
    Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2, overflow = TextOverflow.Ellipsis)
}

@Composable
fun CenterMessage(
    title: String,
    body: String? = null,
    icon: androidx.compose.ui.graphics.vector.ImageVector? = null,
    action: Pair<String, () -> Unit>? = null,
) {
    Column(
        Modifier.fillMaxSize().padding(32.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        icon?.let { Icon(it, null, Modifier.size(48.dp), tint = MaterialTheme.colorScheme.primary) }
        Spacer(Modifier.height(16.dp))
        Text(title, style = MaterialTheme.typography.titleMedium, textAlign = TextAlign.Center)
        body?.let {
            Spacer(Modifier.height(6.dp))
            Text(it, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = TextAlign.Center)
        }
        action?.let { (label, onClick) ->
            Spacer(Modifier.height(20.dp))
            Button(onClick = onClick) { Text(label) }
        }
    }
}

@Composable
fun Loading() {
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
}

@Composable
fun ErrorState(message: String, retry: () -> Unit) =
    CenterMessage("Could not load", message, Icons.Outlined.ErrorOutline, "Try again" to retry)


/** The folder colors of the web app (Tailwind 400/500 shades, as its folder icons use). */
fun folderColor(name: String?): Color = Color(
    when (name) {
        "red" -> 0xFFEF4444; "orange" -> 0xFFF97316; "amber" -> 0xFFF59E0B; "lime" -> 0xFF84CC16
        "emerald" -> 0xFF10B981; "teal" -> 0xFF14B8A6; "sky" -> 0xFF0EA5E9; "indigo" -> 0xFF6366F1
        "violet" -> 0xFF8B5CF6; "pink" -> 0xFFEC4899
        else -> 0xFF94A3B8 // slate
    },
)
