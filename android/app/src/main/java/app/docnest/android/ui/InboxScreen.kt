package app.docnest.android.ui

import app.docnest.android.push.Push
import androidx.compose.ui.platform.LocalContext
import androidx.compose.animation.animateContentSize
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.DriveFileMove
import androidx.compose.material.icons.outlined.AccountCircle
import androidx.compose.material.icons.outlined.AutoAwesome
import androidx.compose.material.icons.outlined.Check
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.CreateNewFolder
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material.icons.outlined.Inbox
import androidx.compose.material.icons.outlined.MoreVert
import androidx.compose.material.icons.outlined.Edit
import androidx.compose.material.icons.outlined.ErrorOutline
import androidx.compose.material.icons.automirrored.outlined.KeyboardArrowRight
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.docnest.android.api.FilingSuggestion
import app.docnest.android.api.InboxItem
import kotlinx.coroutines.launch

/** One way to file a document from the inbox. */
sealed interface Filing {
    data class Approve(val status: String) : Filing
    data object Reject : Filing
    data class Into(val folderId: Int?, val path: String, val status: String?) : Filing
    data class Status(val status: String) : Filing
}

/** Sends a filing decision; returns the message for the snackbar, or throws. */
suspend fun applyFiling(api: app.docnest.android.api.Api, id: String, filing: Filing, suggestion: FilingSuggestion?): String =
    when (filing) {
        is Filing.Approve -> {
            api.file(id, "accept", status = filing.status)
            "Filed in ${suggestion?.target ?: "the suggested folder"}"
        }
        Filing.Reject -> {
            api.file(id, "dismiss")
            "Suggestion rejected"
        }
        is Filing.Into -> {
            api.file(id, "folder", folderId = filing.folderId, status = filing.status)
            if (filing.folderId == null) "Removed from its folder" else "Filed in ${filing.path}"
        }
        is Filing.Status -> {
            api.update(id, status = filing.status)
            if (filing.status == "todo") "Moved to todos" else "Marked as done"
        }
    }

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun InboxScreen(padding: PaddingValues) {
    val api = LocalApi.current
    val nav = LocalNav.current
    val session = LocalSession.current
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    val inbox = rememberLoad(nav.version) {
        val asOf = System.currentTimeMillis()
        api.inbox().also { Push.keepOnly(context, it.items.map { i -> i.document.id }.toSet(), asOf) }
    }
    val items = remember { mutableStateListOf<InboxItem>() }
    var picking by remember { mutableStateOf<InboxItem?>(null) }
    var editing by remember { mutableStateOf<InboxItem?>(null) }
    LaunchedEffect(inbox.data) { inbox.data?.let { items.clear(); items.addAll(it.items) } }

    fun decide(item: InboxItem, filing: Filing) {
        val index = items.indexOf(item)
        val leaves = filing !is Filing.Reject && !(filing is Filing.Into && filing.status == null)
        if (leaves) items.remove(item) else if (index >= 0) items[index] = item.copy(suggestion = null)
        scope.launch {
            session.attempt { applyFiling(api, item.document.id, filing, item.suggestion) }
                .onSuccess { message ->
                    nav.changed()
                    nav.toast(message)
                }
                .onFailure {
                    if (leaves && index >= 0) {
                        items.add(index.coerceAtMost(items.size), item)
                    } else if (index in items.indices) {
                        items[index] = item
                    }
                    nav.toast(it.userMessage())
                }
        }
    }

    Column(Modifier.fillMaxSize().padding(bottom = padding.calculateBottomPadding())) {
        TopAppBar(
            title = {
                Column {
                    Text("Inbox", fontWeight = FontWeight.SemiBold)
                    if (items.isNotEmpty()) {
                        Text(
                            if (items.size == 1) "1 new document" else "${items.size} new documents",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            },
            actions = {
                IconButton(onClick = { nav.open(Route.Settings) }) { Icon(Icons.Outlined.AccountCircle, "Settings") }
            },
        )
        if (inbox.data?.planning == true) {
            Row(
                Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(Icons.Outlined.AutoAwesome, null, Modifier.size(16.dp), tint = MaterialTheme.colorScheme.primary)
                Spacer(Modifier.width(8.dp))
                Text("Working out where new documents belong…", style = MaterialTheme.typography.bodySmall)
            }
            LinearProgressIndicator(Modifier.fillMaxWidth().padding(horizontal = 16.dp))
        }
        ProcessingBanner()
        PullToRefreshBox(isRefreshing = inbox.loading && inbox.data != null, onRefresh = { nav.changed() }) {
            when {
                inbox.data == null && inbox.error != null -> ErrorState(inbox.error, inbox.reload)
                inbox.data == null -> Loading()
                items.isEmpty() -> LazyColumn(Modifier.fillMaxSize()) {
                    item {
                        Column(Modifier.fillParentMaxSize()) {
                            CenterMessage(
                                "Inbox zero",
                                "Everything is filed. New scans appear here — pull down to check.",
                                Icons.Outlined.Inbox,
                            )
                        }
                    }
                }
                else -> LazyColumn(
                    Modifier.fillMaxSize(),
                    contentPadding = PaddingValues(start = 12.dp, end = 12.dp, top = 4.dp, bottom = 88.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    items(items, key = { it.document.id }) { item ->
                        InboxCard(
                            item,
                            onOpen = { nav.open(Route.Document(item.document.id, item.document.title)) },
                            onDecide = { decide(item, it) },
                            onPick = { picking = item },
                            onEdit = { editing = item },
                            modifier = Modifier.animateItem(),
                        )
                    }
                }
            }
        }
    }

    editing?.let { item ->
        val d = item.document
        EditSheet(
            d.id,
            Facts(d.title, d.documentDate, d.correspondent, d.documentType),
            onDismiss = { editing = null },
            onSaved = { editing = null; nav.changed(); nav.toast(it) },
        )
    }

    picking?.let { item ->
        FolderPicker(
            title = "File “${item.document.title}”",
            current = item.document.folder?.id,
            onDismiss = { picking = null },
            onPick = { id, path ->
                picking = null
                decide(item, Filing.Into(id, path, "done"))
            },
        )
    }
}

@Composable
private fun InboxCard(
    item: InboxItem,
    onOpen: () -> Unit,
    onDecide: (Filing) -> Unit,
    onPick: () -> Unit,
    onEdit: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val doc = item.document
    val suggestion = item.suggestion
    var menu by remember { mutableStateOf(false) }
    Card(
        modifier.fillMaxWidth().animateContentSize(),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow),
        shape = RoundedCornerShape(16.dp),
    ) {
        Column(Modifier.padding(14.dp)) {
            Row(Modifier.clickable(onClick = onOpen)) {
                Thumb(doc.id, width = 72.dp, height = 96.dp, enabled = !doc.processing)
                Spacer(Modifier.width(14.dp))
                Column(Modifier.weight(1f)) {
                    Text(
                        doc.title,
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = if (doc.isRead) FontWeight.Medium else FontWeight.SemiBold,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                    )
                    Spacer(Modifier.height(6.dp))
                    when {
                        doc.processing -> Text("Processing…", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
                        doc.failed -> Text("Processing failed", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.error)
                        else -> {
                            Fact("Date", formatDate(doc.documentDate))
                            Fact("From", doc.correspondent?.name)
                            Fact("Type", doc.documentType?.name)
                        }
                    }
                }
                Column {
                    IconButton(onClick = { menu = true }, Modifier.size(36.dp)) { Icon(Icons.Outlined.MoreVert, "More") }
                    DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                        if (suggestion != null) {
                            DropdownMenuItem(
                                text = { Text("Approve and keep as todo") },
                                onClick = { menu = false; onDecide(Filing.Approve("todo")) },
                            )
                            DropdownMenuItem(text = { Text("Reject suggestion") }, onClick = { menu = false; onDecide(Filing.Reject) })
                        }
                        DropdownMenuItem(text = { Text("Mark as todo") }, onClick = { menu = false; onDecide(Filing.Status("todo")) })
                        DropdownMenuItem(
                            text = { Text(if (doc.folder == null) "Done, without folder" else "Done, keep in ${doc.folder.name}") },
                            onClick = { menu = false; onDecide(Filing.Status("done")) },
                        )
                    }
                }
            }
            Spacer(Modifier.height(12.dp))
            if (suggestion != null) {
                SuggestionBox(suggestion)
            } else {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Outlined.Folder, null, Modifier.size(16.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
                    Spacer(Modifier.width(6.dp))
                    Text(
                        doc.folder?.path ?: if (doc.processing) "A folder is suggested after processing" else "No folder suggested",
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
            Spacer(Modifier.height(12.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                if (suggestion != null) {
                    Button(onClick = { onDecide(Filing.Approve("done")) }, Modifier.weight(1f), contentPadding = ButtonDefaults.ButtonWithIconContentPadding) {
                        Icon(Icons.Outlined.Check, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp)); Text("Approve")
                    }
                } else {
                    Button(onClick = onPick, Modifier.weight(1f), contentPadding = ButtonDefaults.ButtonWithIconContentPadding) {
                        Icon(Icons.AutoMirrored.Outlined.DriveFileMove, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp))
                        Text(if (doc.folder == null) "Choose folder" else "Move", maxLines = 1)
                    }
                }
                OutlinedButton(onClick = onEdit, enabled = !doc.processing, contentPadding = PaddingValues(horizontal = 14.dp)) {
                    Icon(Icons.Outlined.Edit, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp)); Text("Edit")
                }
                if (suggestion != null) {
                    OutlinedButton(onClick = onPick, contentPadding = PaddingValues(horizontal = 12.dp)) {
                        Icon(Icons.AutoMirrored.Outlined.DriveFileMove, "Other folder", Modifier.size(18.dp))
                    }
                } else {
                    OutlinedButton(onClick = { onDecide(Filing.Status("done")) }, contentPadding = PaddingValues(horizontal = 12.dp)) {
                        Icon(Icons.Outlined.Check, "Done", Modifier.size(18.dp))
                    }
                }
            }
        }
    }
}

/** "Date  12 Dec 2026", or a visible gap when DocNest found nothing. */
@Composable
private fun Fact(label: String, value: String?) {
    Row(Modifier.padding(vertical = 1.dp)) {
        Text(label, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.width(48.dp))
        Text(
            value ?: "not found",
            style = MaterialTheme.typography.bodyMedium,
            fontStyle = if (value == null) FontStyle.Italic else FontStyle.Normal,
            color = if (value == null) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

/** "2 documents are being processed" (or failed); opens the processing queue. */
@Composable
fun ProcessingBanner() {
    val nav = LocalNav.current
    val c = nav.counts ?: return
    if (c.processing == 0 && c.failed == 0) return
    Surface(
        color = if (c.failed > 0 && c.processing == 0) MaterialTheme.colorScheme.errorContainer else MaterialTheme.colorScheme.secondaryContainer,
        shape = RoundedCornerShape(12.dp),
        modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp).clickable { nav.open(Route.Processing) },
    ) {
        Row(Modifier.padding(horizontal = 14.dp, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
            if (c.processing > 0) {
                androidx.compose.material3.CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
            } else {
                Icon(Icons.Outlined.ErrorOutline, null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.error)
            }
            Spacer(Modifier.width(12.dp))
            Text(
                listOfNotNull(
                    c.processing.takeIf { it > 0 }?.let { if (it == 1) "1 document is being processed" else "$it documents are being processed" },
                    c.failed.takeIf { it > 0 }?.let { "$it failed" },
                ).joinToString(" · "),
                style = MaterialTheme.typography.bodyMedium,
                modifier = Modifier.weight(1f),
            )
            Icon(Icons.AutoMirrored.Outlined.KeyboardArrowRight, null)
        }
    }
}

/** "Suggested: Insurance / Car (new)" and why. */
@Composable
fun SuggestionBox(suggestion: FilingSuggestion) {
    Surface(color = MaterialTheme.colorScheme.primaryContainer, shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(horizontal = 12.dp, vertical = 10.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(
                    if (suggestion.new.isEmpty()) Icons.Outlined.Folder else Icons.Outlined.CreateNewFolder,
                    null,
                    Modifier.size(18.dp),
                    tint = MaterialTheme.colorScheme.onPrimaryContainer,
                )
                Spacer(Modifier.width(8.dp))
                Text(
                    buildFolderPath(suggestion),
                    style = MaterialTheme.typography.bodyLarge,
                    color = MaterialTheme.colorScheme.onPrimaryContainer,
                    fontWeight = FontWeight.Medium,
                )
            }
            if (suggestion.new.isNotEmpty()) {
                Text(
                    if (suggestion.new.size == 1) "Approving creates the folder “${suggestion.new[0]}”" else "Approving creates ${suggestion.new.size} new folders",
                    style = MaterialTheme.typography.labelMedium,
                    fontStyle = FontStyle.Italic,
                    color = MaterialTheme.colorScheme.onPrimaryContainer.copy(alpha = 0.8f),
                    modifier = Modifier.padding(start = 26.dp, top = 2.dp),
                )
            }
            if (suggestion.reason.isNotBlank()) {
                Text(
                    suggestion.reason,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onPrimaryContainer.copy(alpha = 0.8f),
                    modifier = Modifier.padding(start = 26.dp, top = 2.dp),
                    maxLines = 3,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

private fun buildFolderPath(s: FilingSuggestion) = androidx.compose.ui.text.buildAnnotatedString {
    if (s.anchorPath.isNotEmpty()) append(s.anchorPath)
    s.new.forEach {
        if (length > 0) append(" / ")
        pushStyle(androidx.compose.ui.text.SpanStyle(fontStyle = FontStyle.Italic, fontWeight = FontWeight.SemiBold))
        append(it)
        pop()
    }
    if (length == 0) append("Top level")
}
