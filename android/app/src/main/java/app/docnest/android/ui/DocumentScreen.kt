package app.docnest.android.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.rememberTransformableState
import androidx.compose.foundation.gestures.transformable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.outlined.DriveFileMove
import androidx.compose.material.icons.outlined.Check
import androidx.compose.material.icons.outlined.CheckBox
import androidx.compose.material.icons.outlined.Inbox
import androidx.compose.material.icons.outlined.TaskAlt
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Edit
import androidx.compose.material.icons.outlined.HourglassTop
import androidx.compose.material.icons.outlined.Info
import androidx.compose.material.icons.outlined.MoreVert
import androidx.compose.material.icons.outlined.Print
import androidx.compose.material.icons.outlined.Share
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import app.docnest.android.api.DocumentDetail
import app.docnest.android.pdf.PdfDoc
import app.docnest.android.share.sharePdfs
import app.docnest.android.share.printPdf
import kotlinx.coroutines.launch

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DocumentScreen(id: String, initialTitle: String) {
    val api = LocalApi.current
    val nav = LocalNav.current
    val session = LocalSession.current
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var reload by remember { mutableStateOf(0) }
    val loaded = rememberLoad(id, reload) { api.document(id) }
    var detail by remember { mutableStateOf<DocumentDetail?>(null) }
    LaunchedEffect(loaded.data) { loaded.data?.let { detail = it } }
    val doc = detail

    // The PDF, held in memory only while this screen is open
    var pdf by remember { mutableStateOf<PdfDoc?>(null) }
    var pdfError by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(id, doc?.processing) {
        if (doc == null || doc.processing || pdf != null) return@LaunchedEffect
        session.attempt { PdfDoc.open(api.pdf(id)) }
            .onSuccess { pdf = it; pdfError = null }
            .onFailure { pdfError = it.userMessage() }
    }
    DisposableEffect(Unit) { onDispose { pdf?.close() } }

    var menu by remember { mutableStateOf(false) }
    var details by remember { mutableStateOf(false) }
    var editing by remember { mutableStateOf(false) }
    var picking by remember { mutableStateOf(false) }
    var paperOpen by remember { mutableStateOf(false) }
    var zoomPage by remember { mutableStateOf<Int?>(null) }
    var busy by remember { mutableStateOf(false) }

    /** Runs an action; with [thenBack], returns to the list afterwards (the document is handled). */
    fun act(thenBack: Boolean = false, block: suspend () -> String?) {
        busy = true
        scope.launch {
            session.attempt { block() }
                .onSuccess { msg ->
                    nav.changed()
                    if (thenBack) nav.back() else reload++
                    msg?.let(nav.toast)
                }
                .onFailure { nav.toast(it.userMessage()) }
            busy = false
        }
    }

    fun share() {
        val bytes = pdf?.bytes ?: return
        sharePdfs(context, listOf((doc?.title ?: initialTitle) to bytes))
    }

    Scaffold(
        snackbarHost = { SnackbarHost(nav.snackbar) },
        topBar = {
            TopAppBar(
                title = { Text(doc?.title ?: initialTitle, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                navigationIcon = { IconButton(onClick = nav.back) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") } },
                actions = {
                    if (doc != null) {
                        IconButton(onClick = { act { api.update(id, important = !doc.isImportant); null } }) {
                            if (doc.isImportant) {
                                Icon(Icons.Rounded.Star, "Unmark important", tint = MaterialTheme.colorScheme.tertiary)
                            } else {
                                Icon(Icons.Rounded.StarBorder, "Mark important")
                            }
                        }
                    }
                    IconButton(onClick = ::share, enabled = pdf != null) { Icon(Icons.Outlined.Share, "Share") }
                    IconButton(onClick = { menu = true }) { Icon(Icons.Outlined.MoreVert, "More") }
                    DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                        DropdownMenuItem(
                            text = { Text("Print") },
                            leadingIcon = { Icon(Icons.Outlined.Print, null) },
                            enabled = pdf != null,
                            onClick = {
                                menu = false
                                pdf?.let { printPdf(context, doc?.title ?: initialTitle, it.bytes, it.pageCount) }
                            },
                        )
                        DropdownMenuItem(
                            text = { Text("Edit details") },
                            leadingIcon = { Icon(Icons.Outlined.Edit, null) },
                            enabled = doc != null && !doc.processing,
                            onClick = { menu = false; editing = true },
                        )
                        DropdownMenuItem(
                            text = { Text("Details") },
                            leadingIcon = { Icon(Icons.Outlined.Info, null) },
                            onClick = { menu = false; details = true },
                        )
                        DropdownMenuItem(
                            text = { Text("Move to folder…") },
                            leadingIcon = { Icon(Icons.AutoMirrored.Outlined.DriveFileMove, null) },
                            onClick = { menu = false; picking = true },
                        )
                        if (doc != null) {
                            HorizontalDivider()
                            listOf(
                                Triple("new", "Back to inbox", Icons.Outlined.Inbox),
                                Triple("todo", "Mark as todo", Icons.Outlined.CheckBox),
                                Triple("done", "Mark as done", Icons.Outlined.TaskAlt),
                            )
                                .filter { it.first != doc.status }
                                .forEach { (status, label, icon) ->
                                    DropdownMenuItem(text = { Text(label) }, leadingIcon = { Icon(icon, null) }, onClick = {
                                        menu = false
                                        act { applyFiling(api, id, Filing.Status(status), null) }
                                    })
                                }
                        }
                    }
                },
            )
        },
        bottomBar = {
            doc?.let {
                ActionBar(
                    it, busy,
                    onAct = { f -> act(thenBack = f !is Filing.Reject) { applyFiling(api, id, f, it.filingSuggestion) } },
                    onPick = { picking = true },
                )
            }
        },
    ) { padding ->
        Column(Modifier.fillMaxSize().padding(padding)) {
        if (doc != null && !doc.processing) {
            PaperStrip(doc) { paperOpen = true }
            HorizontalDivider()
        }
        Box(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.surfaceContainer)) {
            when {
                doc == null && loaded.error != null -> ErrorState(loaded.error, loaded.reload)
                doc == null -> Loading()
                doc.processing -> CenterMessage(
                    "Still processing",
                    "DocNest is reading this document. It will be ready in a moment.",
                    Icons.Outlined.HourglassTop,
                    "Refresh" to { reload++ },
                )
                pdfError != null -> ErrorState(pdfError!!) { pdfError = null; reload++ }
                pdf == null -> Loading()
                else -> Pages(pdf!!, onZoom = { zoomPage = it })
            }
        }
        }
    }

    if (paperOpen && doc != null) {
        PaperSheet(doc, onDismiss = { paperOpen = false }) { msg -> paperOpen = false; reload++; nav.changed(); nav.toast(msg) }
    }

    if (details && doc != null) DetailsSheet(doc, onEdit = { details = false; editing = true }) { details = false }
    if (editing && doc != null) {
        EditSheet(
            id,
            Facts(doc.title, doc.documentDate, doc.correspondent, doc.documentType),
            onDismiss = { editing = false },
            onSaved = { editing = false; reload++; nav.changed(); nav.toast(it) },
        )
    }
    if (picking && doc != null) {
        FolderPicker(
            title = if (doc.status == "new") "File “${doc.title}”" else "Move “${doc.title}”",
            current = doc.folder?.id,
            onDismiss = { picking = false },
            onPick = { folder, path ->
                picking = false
                val fromInbox = doc.status == "new"
                act(thenBack = fromInbox) { applyFiling(api, id, Filing.Into(folder, path, if (fromInbox) "done" else null), null) }
            },
        )
    }
    zoomPage?.let { page -> pdf?.let { ZoomedPage(it, page) { zoomPage = null } } }
}

/** What the document still needs: filing (inbox) or ticking off (todo). */
@Composable
private fun ActionBar(doc: DocumentDetail, busy: Boolean, onAct: (Filing) -> Unit, onPick: () -> Unit) {
    val suggestion = doc.filingSuggestion
    if (doc.status == "done" || doc.processing) return
    Surface(tonalElevation = 3.dp, shadowElevation = 8.dp) {
        Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(12.dp)) {
            when {
                doc.status == "new" && suggestion != null -> {
                    SuggestionBox(suggestion)
                    Spacer(Modifier.height(10.dp))
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(onClick = { onAct(Filing.Approve("done")) }, enabled = !busy, modifier = Modifier.weight(1.2f)) {
                            Icon(Icons.Outlined.Check, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp)); Text("Approve")
                        }
                        OutlinedButton(onClick = onPick, enabled = !busy, modifier = Modifier.weight(1f), contentPadding = PaddingValues(horizontal = 8.dp)) {
                            Text("Other folder", maxLines = 1)
                        }
                        OutlinedButton(onClick = { onAct(Filing.Reject) }, enabled = !busy, contentPadding = PaddingValues(horizontal = 12.dp)) {
                            Icon(Icons.Outlined.Close, "Reject suggestion", Modifier.size(18.dp))
                        }
                    }
                }
                doc.status == "new" -> Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = onPick, enabled = !busy, modifier = Modifier.weight(1f)) {
                        Icon(Icons.AutoMirrored.Outlined.DriveFileMove, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp))
                        Text(if (doc.folder == null) "Choose folder" else "Move")
                    }
                    OutlinedButton(onClick = { onAct(Filing.Status("done")) }, enabled = !busy, modifier = Modifier.weight(1f)) {
                        Icon(Icons.Outlined.Check, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp)); Text("Done")
                    }
                }
                doc.status == "todo" -> Button(onClick = { onAct(Filing.Status("done")) }, enabled = !busy, modifier = Modifier.fillMaxWidth()) {
                    Icon(Icons.Outlined.Check, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp)); Text("Mark as done")
                }
            }
        }
    }
}

@Composable
private fun Pages(pdf: PdfDoc, onZoom: (Int) -> Unit) {
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val widthPx = with(LocalDensity.current) { (maxWidth - 24.dp).roundToPx() }
        LazyColumn(
            Modifier.fillMaxSize(),
            contentPadding = PaddingValues(12.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            items((0 until pdf.pageCount).toList(), key = { it }) { index ->
                var bitmap by remember { mutableStateOf<ImageBitmap?>(null) }
                LaunchedEffect(index, widthPx) { bitmap = pdf.render(index, widthPx)?.asImageBitmap() }
                Box(
                    Modifier
                        .fillMaxWidth()
                        .aspectRatio(pdf.aspect[index])
                        .background(Color.White, RoundedCornerShape(2.dp))
                        .pointerInput(index) { detectTapGestures(onTap = { onZoom(index) }) },
                    contentAlignment = Alignment.Center,
                ) {
                    bitmap?.let { Image(it, "Page ${index + 1}", Modifier.fillMaxSize()) }
                        ?: CircularProgressIndicator(Modifier.size(24.dp))
                }
            }
            item {
                Text(
                    if (pdf.pageCount == 1) "1 page · tap to zoom" else "${pdf.pageCount} pages · tap a page to zoom",
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.fillMaxWidth().padding(8.dp),
                    textAlign = androidx.compose.ui.text.style.TextAlign.Center,
                )
            }
        }
    }
}

/** One page, full screen, pinch to zoom up to 6×, double tap to zoom in/out. */
@Composable
private fun ZoomedPage(pdf: PdfDoc, index: Int, onClose: () -> Unit) {
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        BoxWithConstraints(Modifier.fillMaxSize().background(Color.Black)) {
            val widthPx = with(LocalDensity.current) { maxWidth.roundToPx() }
            var bitmap by remember { mutableStateOf<ImageBitmap?>(null) }
            // Rendered sharper than the screen, so zooming in stays readable
            LaunchedEffect(index) { bitmap = pdf.render(index, (widthPx * 2.5f).toInt())?.asImageBitmap() }
            var scale by remember { mutableFloatStateOf(1f) }
            var offset by remember { mutableStateOf(Offset.Zero) }
            val state = rememberTransformableState { zoom, pan, _ ->
                scale = (scale * zoom).coerceIn(1f, 6f)
                offset = if (scale == 1f) Offset.Zero else offset + pan
            }
            Box(
                Modifier
                    .fillMaxSize()
                    .pointerInput(Unit) {
                        detectTapGestures(onDoubleTap = { if (scale > 1f) { scale = 1f; offset = Offset.Zero } else scale = 2.5f })
                    }
                    .transformable(state),
                contentAlignment = Alignment.Center,
            ) {
                bitmap?.let {
                    Image(
                        it, "Page ${index + 1}",
                        Modifier
                            .fillMaxWidth()
                            .aspectRatio(pdf.aspect[index])
                            .graphicsLayer(scaleX = scale, scaleY = scale, translationX = offset.x, translationY = offset.y),
                    )
                } ?: CircularProgressIndicator()
            }
            IconButton(onClick = onClose, Modifier.align(Alignment.TopEnd).padding(top = 32.dp, end = 8.dp)) {
                Icon(Icons.Outlined.Close, "Close", tint = Color.White)
            }
            Text(
                "Page ${index + 1} of ${pdf.pageCount}",
                color = Color.White.copy(alpha = 0.8f),
                style = MaterialTheme.typography.labelLarge,
                modifier = Modifier.align(Alignment.BottomCenter).navigationBarsPadding().padding(16.dp),
            )
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun DetailsSheet(doc: DocumentDetail, onEdit: () -> Unit, onDismiss: () -> Unit) {
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(Modifier.verticalScroll(rememberScrollState()).padding(horizontal = 20.dp).padding(bottom = 32.dp)) {
            Text(doc.title, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.SemiBold)
            Spacer(Modifier.height(16.dp))
            Detail("Folder", doc.folder?.path ?: "No folder")
            Detail("Status", mapOf("new" to "Inbox", "todo" to "Todo", "done" to "Done")[doc.status] ?: doc.status)
            doc.correspondent?.let { Detail("From", it.name) }
            doc.documentType?.let { Detail("Type", it.name) }
            formatDate(doc.documentDate)?.let { Detail("Date", it) }
            if (doc.tags.isNotEmpty()) Detail("Tags", doc.tags.joinToString(", ") { it.name })
            Detail("Pages", doc.pageCount.toString())
            Detail("Received", listOfNotNull(formatDateTime(doc.uploadedAt), doc.receivedFrom.ifEmpty { null }).joinToString(" · "))
            doc.originalFilename?.let { Detail("File name", it) }
            Spacer(Modifier.height(12.dp))
            OutlinedButton(onClick = onEdit, enabled = !doc.processing, modifier = Modifier.fillMaxWidth()) {
                Icon(Icons.Outlined.Edit, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp)); Text("Edit details")
            }
        }
    }
}

@Composable
private fun Detail(label: String, value: String) {
    Column(Modifier.fillMaxWidth().padding(vertical = 8.dp)) {
        Text(label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(value, style = MaterialTheme.typography.bodyLarge)
    }
}
