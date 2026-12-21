package app.docnest.android.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxHeight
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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.outlined.KeyboardArrowRight
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.ArrowDownward
import androidx.compose.material.icons.outlined.ArrowUpward
import androidx.compose.material.icons.outlined.Inventory2
import androidx.compose.material.icons.outlined.TaskAlt
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.MenuAnchorType
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.rememberModalBottomSheetState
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
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.docnest.android.api.DocumentDetail
import app.docnest.android.api.PaperLocation
import app.docnest.android.api.PendingPaper
import kotlinx.coroutines.launch
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.util.Locale

// Paper originals, as in the web app's Paper page: where a sheet lies, and putting scans away.

private const val SHEET_MM = 0.1 // 80 g/m² office paper
private const val DEFAULT_CAPACITY = 500
private val Highlight = Color(0xFFF59E0B) // the web app's amber band for "this document"

/** "0.4 mm" or "1.2 cm": how thick a pile of sheets is. */
internal fun thickness(sheets: Int): String {
    val mm = sheets * SHEET_MM
    return if (mm >= 10) String.format(Locale.US, "%.1f cm", mm / 10) else String.format(Locale.US, "%.1f mm", mm)
}

private fun sheetCount(n: Int) = if (n == 1) "1 sheet" else "$n sheets"

/** Side view of a binder, filled from the bottom; the document is the amber band. Same drawing as the web app. */
@Composable
fun BinderPicture(capacity: Int, total: Int, below: Int, sheets: Int, modifier: Modifier = Modifier) {
    val body = MaterialTheme.colorScheme.surfaceVariant
    val edge = MaterialTheme.colorScheme.outlineVariant
    val inside = MaterialTheme.colorScheme.surface
    val paper = MaterialTheme.colorScheme.primary
    Canvas(
        modifier
            .width(64.dp)
            .aspectRatio(80f / 168f)
            .semantics {
                contentDescription = "Binder with $total of $capacity sheets; the document lies ${total - below - sheets} sheets below the top"
            },
    ) {
        val u = size.width / 80f
        drawRoundRect(body, Offset(4 * u, 2 * u), Size(72 * u, size.height - 4 * u), CornerRadius(5 * u))
        drawRoundRect(edge, Offset(4 * u, 2 * u), Size(72 * u, size.height - 4 * u), CornerRadius(5 * u), style = Stroke(2 * u))
        val x = 14 * u
        val y = 10 * u
        val w = 52 * u
        val h = size.height - 20 * u
        drawRect(inside, Offset(x, y), Size(w, h))
        val scale = h / maxOf(capacity, total, 1)
        val stackH = total * scale
        val stackY = y + h - stackH
        drawRect(paper.copy(alpha = 0.15f), Offset(x, stackY), Size(w, stackH))
        for (i in 1..minOf(40, (stackH / (5 * u)).toInt())) {
            val ly = y + h - i * 5 * u
            drawLine(paper.copy(alpha = 0.2f), Offset(x + 2 * u, ly), Offset(x + w - 2 * u, ly), 0.6f * u)
        }
        val docH = maxOf(3 * u, sheets * scale)
        val docY = y + h - below * scale - docH
        drawRoundRect(Highlight, Offset(x - 6 * u, docY), Size(w + 12 * u, docH), CornerRadius(u))
        drawLine(paper, Offset(x, stackY), Offset(x + w, stackY), 1.5f * u)
    }
}

/** Used / added / free sheets of a location, as one bar. */
@Composable
private fun FillBar(sheets: Int, capacity: Int, extra: Int = 0) {
    val over = sheets + extra > capacity
    val color = if (over) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary
    val used = (sheets.toFloat() / capacity).coerceIn(0f, 1f)
    val added = (extra.toFloat() / capacity).coerceIn(0f, 1f - used)
    Row(
        Modifier.fillMaxWidth().height(6.dp).clip(CircleShape).background(MaterialTheme.colorScheme.outlineVariant.copy(alpha = 0.5f)),
    ) {
        if (used > 0f) Box(Modifier.fillMaxHeight().weight(used).background(color))
        if (added > 0f) Box(Modifier.fillMaxHeight().weight(added).background(color.copy(alpha = 0.4f)))
        if (1f - used - added > 0.001f) Spacer(Modifier.weight(1f - used - added))
    }
}

// --- On the document screen ----------------------------------------------------------------------

/** One line above the pages: where the paper original is. Tapping it opens [PaperSheet]. */
@Composable
fun PaperStrip(doc: DocumentDetail, onClick: () -> Unit) {
    val paper = doc.paper
    val pos = paper.position
    val text = when {
        !paper.hasPaper -> "No paper original"
        pos != null && paper.locationPath != null ->
            "${paper.locationPath} · ${pos.indexFromTop} of ${pos.count} from the top"
        else -> "Paper original not put away yet"
    }
    Surface(onClick = onClick, color = MaterialTheme.colorScheme.surface) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(
                Icons.Outlined.Inventory2, null, Modifier.size(20.dp),
                tint = if (pos != null) Highlight else MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Spacer(Modifier.width(12.dp))
            Text(
                text, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis,
                color = if (paper.hasPaper) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Icon(Icons.AutoMirrored.Outlined.KeyboardArrowRight, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

/** Where exactly the sheet lies, with the binder picture; put it away elsewhere or say there is none. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun PaperSheet(doc: DocumentDetail, onDismiss: () -> Unit, onChanged: (String) -> Unit) {
    val api = LocalApi.current
    val nav = LocalNav.current
    val session = LocalSession.current
    val scope = rememberCoroutineScope()
    val paper = doc.paper
    val pos = paper.position
    var picking by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }

    fun change(message: String, block: kotlinx.serialization.json.JsonObjectBuilder.() -> Unit) {
        busy = true
        scope.launch {
            session.attempt { api.edit(doc.id, buildJsonObject(block)) }
                .onSuccess { onChanged(message) }
                .onFailure { nav.toast(it.userMessage()) }
            busy = false
        }
    }

    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(Modifier.verticalScroll(rememberScrollState()).padding(horizontal = 20.dp).padding(bottom = 32.dp)) {
            Text("Paper original", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.SemiBold)
            Spacer(Modifier.height(16.dp))
            when {
                !paper.hasPaper -> {
                    Text("There is no paper original, for example because the PDF was digital.", color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Spacer(Modifier.height(16.dp))
                    OutlinedButton(onClick = { change("Marked as kept on paper") { put("has_paper", true) } }, enabled = !busy, modifier = Modifier.fillMaxWidth()) {
                        Text("I have it on paper")
                    }
                }
                else -> {
                    if (pos != null && paper.locationPath != null) {
                        Row {
                            BinderPicture(pos.capacity, pos.totalSheets, pos.sheetsBelow, pos.sheets)
                            Spacer(Modifier.width(20.dp))
                            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                Text(paper.locationPath, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
                                Text("Document ${pos.indexFromTop} of ${pos.count} from the top · ${sheetCount(pos.sheets)}")
                                Text(
                                    (if (pos.sheetsAbove == 0) "Lies on top of the stack."
                                    else "About ${thickness(pos.sheetsAbove)} below the top (${sheetCount(pos.sheetsAbove)} above it).") +
                                        (if (pos.sheetsBelow > 0) " ${thickness(pos.sheetsBelow)} from the bottom." else ""),
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                                formatDateTime(paper.placedAt)?.let {
                                    Text("Put away $it", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                            }
                        }
                        Spacer(Modifier.height(12.dp))
                        pos.above?.let { Neighbour(Icons.Outlined.ArrowUpward, "On top of it", it.title) { onDismiss(); nav.open(Route.Document(it.id, it.title)) } }
                        pos.below?.let { Neighbour(Icons.Outlined.ArrowDownward, "Under it", it.title) { onDismiss(); nav.open(Route.Document(it.id, it.title)) } }
                    } else {
                        Text(
                            "Not put away yet. Put everything scanned since last time away at once under Folders → Paper originals, or choose a location for this one.",
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    Spacer(Modifier.height(16.dp))
                    Button(onClick = { picking = true }, enabled = !busy, modifier = Modifier.fillMaxWidth()) {
                        Text(if (paper.locationId == null) "Put away…" else "Put away elsewhere…")
                    }
                    if (paper.locationId != null) {
                        TextButton(onClick = { change("Not put away any more") { put("clear_paper_location", true) } }, enabled = !busy, modifier = Modifier.fillMaxWidth()) {
                            Text("Not put away yet")
                        }
                    }
                    TextButton(onClick = { change("Marked as having no paper original") { put("has_paper", false) } }, enabled = !busy, modifier = Modifier.fillMaxWidth()) {
                        Text("There is no paper original")
                    }
                }
            }
        }
    }
    if (picking) {
        LocationPicker("Put “${doc.title}” away", paper.locationId, adding = pos?.sheets ?: 1, onDismiss = { picking = false }) { loc ->
            picking = false
            change("Put away in ${loc.path}") { put("paper_location_id", loc.id) }
        }
    }
}

@Composable
private fun Neighbour(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, title: String, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        Spacer(Modifier.width(10.dp))
        Column(Modifier.weight(1f)) {
            Text(label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Text(title, maxLines = 1, overflow = TextOverflow.Ellipsis, color = MaterialTheme.colorScheme.primary)
        }
    }
}

// --- Choosing a location -------------------------------------------------------------------------

/** The cabinets, binders and boxes, with how full each is; a new one can be created here too. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun LocationPicker(title: String, current: Int?, adding: Int, onDismiss: () -> Unit, onPick: (PaperLocation) -> Unit) {
    val api = LocalApi.current
    val locations = rememberLoad { api.paperLocations() }
    var creating by remember { mutableStateOf(false) }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxHeight(0.8f)) {
            Text(title, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp))
            when {
                locations.data == null && locations.error != null -> ErrorState(locations.error, locations.reload)
                locations.data == null -> Loading()
                else -> LazyColumn(contentPadding = PaddingValues(bottom = 32.dp)) {
                    items(locations.data, key = { it.id }) { loc ->
                        Row(
                            Modifier.fillMaxWidth().clickable { onPick(loc) }.padding(horizontal = 20.dp, vertical = 12.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Icon(Icons.Outlined.Inventory2, null, tint = if (loc.id == current) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant)
                            Spacer(Modifier.width(16.dp))
                            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                Text(
                                    loc.path,
                                    fontWeight = if (loc.id == current) FontWeight.SemiBold else FontWeight.Normal,
                                    color = if (loc.id == current) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface,
                                )
                                FillBar(loc.sheets, loc.capacity, if (loc.id == current) 0 else adding)
                                Text("${loc.sheets} of ${loc.capacity} sheets", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                        }
                    }
                    if (locations.data.isEmpty()) item {
                        Text("No locations yet. Create the binder or box the paper goes into.", Modifier.padding(20.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    item {
                        HorizontalDivider()
                        Row(Modifier.fillMaxWidth().clickable { creating = true }.padding(horizontal = 20.dp, vertical = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                            Icon(Icons.Outlined.Add, null, tint = MaterialTheme.colorScheme.primary)
                            Spacer(Modifier.width(16.dp))
                            Text("New location", color = MaterialTheme.colorScheme.primary)
                        }
                    }
                }
            }
        }
    }
    if (creating) {
        NewLocationDialog(locations.data.orEmpty(), onDismiss = { creating = false }) { creating = false; onPick(it) }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun NewLocationDialog(locations: List<PaperLocation>, onDismiss: () -> Unit, onCreated: (PaperLocation) -> Unit) {
    val api = LocalApi.current
    val nav = LocalNav.current
    val session = LocalSession.current
    val scope = rememberCoroutineScope()
    var name by remember { mutableStateOf("") }
    var parent by remember { mutableStateOf<PaperLocation?>(null) }
    var capacity by remember { mutableStateOf(DEFAULT_CAPACITY.toString()) }
    var parentMenu by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    val ready = name.isNotBlank() && !name.contains('/') && (capacity.toIntOrNull() ?: 0) in 1..100_000
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("New location") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                OutlinedTextField(name, { name = it.take(80) }, label = { Text("Name") }, placeholder = { Text("e.g. Binder 2026-2") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                if (locations.isNotEmpty()) {
                    ExposedDropdownMenuBox(expanded = parentMenu, onExpandedChange = { parentMenu = it }) {
                        OutlinedTextField(
                            value = parent?.path ?: "Top level", onValueChange = {}, readOnly = true, label = { Text("Inside") },
                            trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(parentMenu) },
                            modifier = Modifier.fillMaxWidth().menuAnchor(MenuAnchorType.PrimaryNotEditable),
                        )
                        ExposedDropdownMenu(expanded = parentMenu, onDismissRequest = { parentMenu = false }) {
                            DropdownMenuItem(text = { Text("Top level") }, onClick = { parent = null; parentMenu = false })
                            locations.forEach { l -> DropdownMenuItem(text = { Text(l.path) }, onClick = { parent = l; parentMenu = false }) }
                        }
                    }
                }
                OutlinedTextField(
                    capacity, { capacity = it.filter(Char::isDigit).take(6) }, label = { Text("Capacity (sheets)") }, singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), modifier = Modifier.fillMaxWidth(),
                )
            }
        },
        confirmButton = {
            TextButton(enabled = ready && !busy, onClick = {
                busy = true
                scope.launch {
                    session.attempt { api.newPaperLocation(name.trim(), parent?.id, capacity.toInt()) }
                        .onSuccess(onCreated)
                        .onFailure { nav.toast(it.userMessage()) }
                    busy = false
                }
            }) { Text("Create") }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}

// --- Putting paper away --------------------------------------------------------------------------

/** A pile of waiting paper: everything scanned into one filing folder (or into none). */
internal data class Pile(val key: String, val label: String, val color: String?, val count: Int, val sheets: Int)

internal fun piles(docs: List<PendingPaper>): List<Pile> =
    docs.groupBy { it.folderId?.toString() ?: "none" }
        .map { (key, ds) -> Pile(key, ds.first().folder ?: "No folder", ds.first().folderColor, ds.size, ds.sumOf { it.sheets }) }
        .sortedWith(compareBy<Pile> { it.key == "none" }.thenBy { it.label.lowercase() })

/** "Everything scanned since last time goes into this binder", minus the piles or sheets you keep back. */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun PutAwayScreen() {
    val api = LocalApi.current
    val nav = LocalNav.current
    val session = LocalSession.current
    val scope = rememberCoroutineScope()
    val pending = rememberLoad { api.paperPending() }
    val locations = rememberLoad { api.paperLocations() }
    val skipped = remember { mutableStateListOf<String>() } // pile keys left out this time
    val excluded = remember { mutableStateListOf<String>() } // single documents left out
    var target by remember { mutableStateOf<PaperLocation?>(null) }
    var picking by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }

    // Default: the most recently created location, usually the binder being filled right now
    LaunchedEffect(locations.data) {
        val list = locations.data ?: return@LaunchedEffect
        target = list.find { it.id == target?.id } ?: list.maxByOrNull { it.createdAt }
    }

    val all = pending.data?.documents.orEmpty()
    val groups = piles(all)
    val shown = all.filter { (it.folderId?.toString() ?: "none") !in skipped }.reversed() // newest on top, as they will lie
    val chosen = shown.filter { it.id !in excluded }
    val sheets = chosen.sumOf { it.sheets }

    fun putAway() {
        val loc = target ?: return
        busy = true
        scope.launch {
            session.attempt { api.putAway(loc.id, chosen.map { it.id }) }
                .onSuccess {
                    nav.toast("${if (it.placed == 1) "1 document" else "${it.placed} documents"} put away in ${it.location.path}")
                    excluded.clear(); skipped.clear()
                    nav.changed(); pending.reload(); locations.reload()
                }
                .onFailure { nav.toast(it.userMessage()) }
            busy = false
        }
    }

    Scaffold(
        snackbarHost = { SnackbarHost(nav.snackbar) },
        topBar = {
            TopAppBar(
                title = { Text("Put away paper") },
                navigationIcon = { IconButton(onClick = nav.back) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") } },
            )
        },
        bottomBar = {
            if (all.isNotEmpty()) Surface(tonalElevation = 3.dp, shadowElevation = 8.dp) {
                Button(
                    onClick = ::putAway,
                    enabled = !busy && chosen.isNotEmpty() && target != null,
                    modifier = Modifier.fillMaxWidth().navigationBarsPadding().padding(12.dp),
                ) {
                    Icon(Icons.Outlined.Inventory2, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp))
                    Text(if (chosen.isEmpty()) "Put away" else "Put away ${chosen.size} (${sheetCount(sheets)})")
                }
            }
        },
    ) { padding ->
        Box(Modifier.fillMaxSize().padding(padding)) {
            when {
                pending.data == null && pending.error != null -> ErrorState(pending.error, pending.reload)
                pending.data == null -> Loading()
                all.isEmpty() -> CenterMessage("Nothing to put away", "Every paper original has its place.", Icons.Outlined.TaskAlt)
                else -> LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 24.dp)) {
                    if (busy) item { LinearProgressIndicator(Modifier.fillMaxWidth()) }
                    item {
                        Text(
                            "Everything scanned since last time goes into one location, newest on top. Untick the piles or documents you are not putting away now.",
                            Modifier.padding(16.dp), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    if (groups.size > 1) item {
                        Text("Piles by folder", Modifier.padding(horizontal = 16.dp), style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)
                        FlowRow(Modifier.padding(horizontal = 16.dp, vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            groups.forEach { g ->
                                val on = g.key !in skipped
                                FilterChip(
                                    selected = on,
                                    onClick = { if (on) skipped.add(g.key) else skipped.remove(g.key) },
                                    label = { Text("${g.label} · ${g.count}", maxLines = 1, overflow = TextOverflow.Ellipsis) },
                                    leadingIcon = {
                                        Box(Modifier.size(10.dp).background(if (g.key == "none") MaterialTheme.colorScheme.outline else folderColor(g.color), CircleShape))
                                    },
                                )
                            }
                        }
                    }
                    item {
                        Surface(
                            onClick = { picking = true },
                            shape = RoundedCornerShape(16.dp),
                            color = MaterialTheme.colorScheme.surfaceContainer,
                            modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp),
                        ) {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                Text("Into", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Icon(Icons.Outlined.Inventory2, null, tint = MaterialTheme.colorScheme.primary)
                                    Spacer(Modifier.width(12.dp))
                                    Text(target?.path ?: "Choose a location", Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
                                    Icon(Icons.AutoMirrored.Outlined.KeyboardArrowRight, null)
                                }
                                target?.let { loc ->
                                    FillBar(loc.sheets, loc.capacity, sheets)
                                    Text(
                                        "${loc.sheets + sheets} of ${loc.capacity} sheets afterwards (+${sheetCount(sheets)}, ≈ ${thickness(sheets)})" +
                                            if (loc.sheets + sheets > loc.capacity) " — more than fits" else "",
                                        style = MaterialTheme.typography.bodySmall,
                                        color = if (loc.sheets + sheets > loc.capacity) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                                    )
                                }
                            }
                        }
                    }
                    item {
                        Row(Modifier.fillMaxWidth().padding(start = 4.dp, end = 16.dp, top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                            Checkbox(
                                checked = shown.isNotEmpty() && chosen.size == shown.size,
                                onCheckedChange = { all -> if (all) excluded.clear() else excluded.addAll(shown.map { it.id }) },
                            )
                            Text("${chosen.size} of ${shown.size} documents · newest on top", style = MaterialTheme.typography.labelLarge)
                        }
                    }
                    items(shown, key = { it.id }) { d ->
                        val on = d.id !in excluded
                        Row(
                            Modifier.fillMaxWidth().clickable { if (on) excluded.add(d.id) else excluded.remove(d.id) }.padding(start = 4.dp, end = 16.dp, top = 2.dp, bottom = 2.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Checkbox(checked = on, onCheckedChange = { if (it) excluded.remove(d.id) else excluded.add(d.id) })
                            Column(Modifier.weight(1f)) {
                                Text(d.title, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyLarge)
                                Text(
                                    listOfNotNull(d.folder, d.correspondent, formatDate(d.uploadedAt), sheetCount(d.sheets)).joinToString(" · "),
                                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            }
                        }
                    }
                }
            }
        }
    }
    if (picking) {
        LocationPicker("Put away into", target?.id, adding = sheets, onDismiss = { picking = false }) { loc ->
            picking = false
            target = loc
            locations.reload()
        }
    }
}
