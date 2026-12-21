package app.docnest.android.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.combinedClickable
import androidx.compose.material.icons.automirrored.outlined.DriveFileMove
import androidx.compose.material.icons.automirrored.outlined.Sort
import androidx.compose.material.icons.outlined.ArrowDownward
import androidx.compose.material.icons.outlined.ArrowUpward
import androidx.compose.material.icons.outlined.Check
import androidx.compose.material.icons.outlined.Download
import androidx.compose.material.icons.outlined.Inventory2
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Inbox
import androidx.compose.material.icons.outlined.MoreVert
import androidx.compose.material.icons.outlined.SelectAll
import androidx.compose.material.icons.outlined.Share
import androidx.compose.material.icons.outlined.TaskAlt
import androidx.compose.material.icons.outlined.UploadFile
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.outlined.KeyboardArrowRight
import androidx.compose.material.icons.outlined.CheckBox
import androidx.compose.material.icons.outlined.CheckCircleOutline
import androidx.compose.material.icons.outlined.Clear
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material.icons.outlined.FolderOff
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material.icons.outlined.SearchOff
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextField
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.docnest.android.api.DocumentItem
import app.docnest.android.api.DocumentPage
import app.docnest.android.api.Folder
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

// --- Todos -------------------------------------------------------------------------------------------

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TodosScreen(padding: PaddingValues) {
    val api = LocalApi.current
    val nav = LocalNav.current
    val session = LocalSession.current
    val scope = rememberCoroutineScope()
    val todos = rememberLoad(nav.version) { api.todos() }
    val items = remember { mutableStateListOf<DocumentItem>() }
    LaunchedEffect(todos.data) { todos.data?.let { items.clear(); items.addAll(it) } }

    fun done(doc: DocumentItem) {
        val index = items.indexOf(doc)
        items.remove(doc)
        scope.launch {
            session.attempt { api.update(doc.id, status = "done") }
                .onSuccess {
                    nav.changed()
                    val undo = nav.snackbar.showSnackbar("“${doc.title}” done", actionLabel = "Undo", withDismissAction = true)
                    if (undo == androidx.compose.material3.SnackbarResult.ActionPerformed) {
                        session.attempt { api.update(doc.id, status = "todo") }.onSuccess { nav.changed() }
                    }
                }
                .onFailure {
                    items.add(index.coerceIn(0, items.size), doc)
                    nav.snackbar.showSnackbar(it.userMessage())
                }
        }
    }

    Column(Modifier.fillMaxSize().padding(bottom = padding.calculateBottomPadding())) {
        TopAppBar(title = { Text("Todos", fontWeight = FontWeight.SemiBold) })
        PullToRefreshBox(isRefreshing = todos.loading && todos.data != null, onRefresh = { nav.changed() }) {
            when {
                todos.data == null && todos.error != null -> ErrorState(todos.error, todos.reload)
                todos.data == null -> Loading()
                items.isEmpty() -> LazyColumn(Modifier.fillMaxSize()) {
                    item {
                        Column(Modifier.fillParentMaxSize()) {
                            CenterMessage(
                                "Nothing to do",
                                "Documents you still need to reply to, pay or sign show up here.",
                                Icons.Outlined.CheckBox,
                            )
                        }
                    }
                }
                else -> LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 24.dp)) {
                    items(items, key = { it.id }) { doc ->
                        DocumentRow(
                            doc,
                            Modifier.animateItem().clickable { nav.open(Route.Document(doc.id, doc.title)) },
                        ) {
                            IconButton(onClick = { done(doc) }) {
                                Icon(Icons.Outlined.CheckCircleOutline, "Mark as done", tint = MaterialTheme.colorScheme.primary)
                            }
                        }
                    }
                }
            }
        }
    }
}

// --- Paged document lists ------------------------------------------------------------------------------

/** Pages through a document list; the next page loads when the user scrolls near the end. */
class Paged(private val fetch: suspend (Int) -> DocumentPage) {
    val items = mutableStateListOf<DocumentItem>()
    var total by mutableIntStateOf(0)
    var loading by mutableStateOf(false)
    var error by mutableStateOf<String?>(null)
    var loaded by mutableStateOf(false)
    private var page = 0

    val hasMore get() = items.size < total

    suspend fun reset(session: app.docnest.android.Session) {
        page = 0
        loaded = false
        more(session, reset = true)
    }

    suspend fun more(session: app.docnest.android.Session, reset: Boolean = false) {
        if (loading || (!reset && loaded && !hasMore)) return
        loading = true
        session.attempt { fetch(page + 1) }
            .onSuccess {
                if (reset) items.clear()
                items.addAll(it.items.filter { d -> items.none { e -> e.id == d.id } })
                total = it.total
                page = it.page
                error = null
                loaded = true
            }
            .onFailure { error = it.userMessage() }
        loading = false
    }
}

@Composable
private fun LoadMore(state: LazyListState, paged: Paged) {
    val session = LocalSession.current
    val nearEnd by remember {
        derivedStateOf { (state.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: 0) >= state.layoutInfo.totalItemsCount - 5 }
    }
    LaunchedEffect(nearEnd, paged.items.size) { if (nearEnd && paged.hasMore) paged.more(session) }
}

// --- Folders -----------------------------------------------------------------------------------------

/** How documents in a folder are ordered: the API's sort value and its label. */
private enum class SortBy(val key: String, val label: String) {
    Uploaded("uploaded", "Date added"),
    Date("date", "Document date"),
    Title("title", "Name"),
}

// Kept while the app runs, for every folder
private var sortBy by mutableStateOf(SortBy.Uploaded)
private var sortDescending by mutableStateOf(true)

@OptIn(ExperimentalMaterial3Api::class, androidx.compose.foundation.ExperimentalFoundationApi::class)
@Composable
fun FoldersScreen(padding: PaddingValues, places: MutableList<Place>, selecting: androidx.compose.runtime.MutableState<Boolean>) {
    val api = LocalApi.current
    val nav = LocalNav.current
    val session = LocalSession.current
    val context = androidx.compose.ui.platform.LocalContext.current
    val scope = rememberCoroutineScope()
    val folders = rememberLoad(nav.version) { api.folders() }
    val place = places.lastOrNull() ?: Place.Top
    val all = folders.data.orEmpty()
    val children = when (place) {
        Place.Unfiled -> emptyList() // only documents here; the folders are one level up
        else -> all.filter { it.parentId == (place as? Place.In)?.folder?.id }.sortedBy { it.name.lowercase() }
    }
    val sort = (if (sortDescending) "-" else "") + sortBy.key
    val paged = remember(place, sort) {
        Paged { page ->
            when (place) {
                Place.Top -> DocumentPage(emptyList(), 0, 1, 30)
                Place.Unfiled -> api.documents(unfiled = true, sort = sort, page = page)
                is Place.In -> api.documents(folder = place.folder.id, sort = sort, page = page)
            }
        }
    }
    LaunchedEffect(place, sort, nav.version) { paged.reset(session) }
    val list = rememberLazyListState()
    LoadMore(list, paged)

    // Selecting documents for a bulk action (long press to start)
    val selected = remember(place) { mutableStateListOf<String>() }
    LaunchedEffect(selected.size) { selecting.value = selected.isNotEmpty() }
    androidx.compose.runtime.DisposableEffect(Unit) { onDispose { selecting.value = false } }
    androidx.activity.compose.BackHandler(enabled = selected.isNotEmpty()) { selected.clear() }
    var sortMenu by remember { mutableStateOf(false) }
    var moreMenu by remember { mutableStateOf(false) }
    var moving by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }

    val pickFiles = androidx.activity.compose.rememberLauncherForActivityResult(
        androidx.activity.result.contract.ActivityResultContracts.OpenMultipleDocuments(),
    ) { uris ->
        if (uris.isNotEmpty()) {
            session.pendingFolder = (place as? Place.In)?.folder?.let { it.id to it.path }
            session.pendingShare = uris
        }
    }

    fun bulk(action: String, folderId: Int? = null, message: (Int) -> String) {
        val ids = selected.toList()
        busy = true
        scope.launch {
            session.attempt { api.bulk(ids, action, folderId) }
                .onSuccess { selected.clear(); nav.changed(); nav.toast(message(ids.size)) }
                .onFailure { nav.toast(it.userMessage()) }
            busy = false
        }
    }

    fun shareSelected() {
        val docs = paged.items.filter { it.id in selected }
        busy = true
        scope.launch {
            session.attempt { docs.map { it.title to api.pdf(it.id) } }
                .onSuccess { app.docnest.android.share.sharePdfs(context, it) }
                .onFailure { nav.toast(it.userMessage()) }
            busy = false
        }
    }

    fun docs(n: Int) = if (n == 1) "1 document" else "$n documents"

    val pickTarget = androidx.activity.compose.rememberLauncherForActivityResult(
        androidx.activity.result.contract.ActivityResultContracts.OpenDocumentTree(),
    ) { tree ->
        val chosen = paged.items.filter { it.id in selected }
        if (tree == null || chosen.isEmpty()) return@rememberLauncherForActivityResult
        busy = true
        scope.launch {
            session.attempt {
                val files = chosen.map { it.title to api.pdf(it.id) }
                kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                    app.docnest.android.share.savePdfs(context, tree, files)
                }
            }
                .onSuccess { selected.clear(); nav.toast("${docs(chosen.size)} saved") }
                .onFailure { nav.toast(it.userMessage()) }
            busy = false
        }
    }

    Column(Modifier.fillMaxSize().padding(bottom = padding.calculateBottomPadding())) {
        if (selected.isNotEmpty()) {
            TopAppBar(
                title = { Text("${selected.size} selected") },
                navigationIcon = { IconButton(onClick = { selected.clear() }) { Icon(Icons.Outlined.Close, "Cancel selection") } },
                actions = {
                    IconButton(onClick = { selected.clear(); selected.addAll(paged.items.map { it.id }) }, enabled = !busy) {
                        Icon(Icons.Outlined.SelectAll, "Select all")
                    }
                    IconButton(onClick = { moving = true }, enabled = !busy) { Icon(Icons.AutoMirrored.Outlined.DriveFileMove, "Move") }
                    IconButton(onClick = ::shareSelected, enabled = !busy) { Icon(Icons.Outlined.Share, "Share") }
                    IconButton(onClick = { moreMenu = true }, enabled = !busy) { Icon(Icons.Outlined.MoreVert, "More") }
                    DropdownMenu(expanded = moreMenu, onDismissRequest = { moreMenu = false }) {
                        DropdownMenuItem(
                            text = { Text("Save to device") },
                            leadingIcon = { Icon(Icons.Outlined.Download, null) },
                            onClick = { moreMenu = false; pickTarget.launch(null) },
                        )
                        listOf(
                            Triple("status_done", "Mark as done", Icons.Outlined.TaskAlt) to { n: Int -> "${docs(n)} done" },
                            Triple("status_todo", "Mark as todo", Icons.Outlined.CheckBox) to { n: Int -> "${docs(n)} moved to todos" },
                            Triple("status_new", "Back to inbox", Icons.Outlined.Inbox) to { n: Int -> "${docs(n)} back in the inbox" },
                            Triple("important", "Mark important", Icons.Rounded.Star) to { n: Int -> "${docs(n)} marked important" },
                            Triple("unimportant", "Not important", Icons.Rounded.StarBorder) to { n: Int -> "${docs(n)} no longer important" },
                        ).forEach { (item, message) ->
                            DropdownMenuItem(
                                text = { Text(item.second) },
                                leadingIcon = { Icon(item.third, null) },
                                onClick = { moreMenu = false; bulk(item.first, message = message) },
                            )
                        }
                    }
                },
            )
        } else {
            TopAppBar(
                title = {
                    Column {
                        Text(
                            when (place) {
                                Place.Top -> "Folders"
                                Place.Unfiled -> "Without folder"
                                is Place.In -> place.folder.name
                            },
                            fontWeight = FontWeight.SemiBold,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                        (place as? Place.In)?.folder?.path?.takeIf { "/" in it }?.let {
                            Text(it.substringBeforeLast(" / "), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                    }
                },
                navigationIcon = {
                    if (places.isNotEmpty()) IconButton(onClick = { places.removeAt(places.lastIndex) }) {
                        Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back")
                    }
                },
                actions = {
                    IconButton(onClick = { pickFiles.launch(arrayOf("application/pdf", "image/*")) }) {
                        Icon(Icons.Outlined.UploadFile, if (place is Place.In) "Upload to this folder" else "Upload")
                    }
                    if (place != Place.Top) {
                        IconButton(onClick = { sortMenu = true }) { Icon(Icons.AutoMirrored.Outlined.Sort, "Sort") }
                        DropdownMenu(expanded = sortMenu, onDismissRequest = { sortMenu = false }) {
                            SortBy.entries.forEach { s ->
                                DropdownMenuItem(
                                    text = { Text(s.label) },
                                    leadingIcon = { androidx.compose.material3.RadioButton(selected = sortBy == s, onClick = null) },
                                    onClick = { if (s != sortBy) sortDescending = s != SortBy.Title; sortBy = s; sortMenu = false },
                                )
                            }
                            HorizontalDivider()
                            listOf(false, true).forEach { desc ->
                                DropdownMenuItem(
                                    text = {
                                        Text(
                                            when (sortBy) {
                                                SortBy.Title -> if (desc) "Z to A" else "A to Z"
                                                else -> if (desc) "Newest first" else "Oldest first"
                                            },
                                        )
                                    },
                                    leadingIcon = { Icon(if (desc) Icons.Outlined.ArrowDownward else Icons.Outlined.ArrowUpward, null) },
                                    trailingIcon = { if (sortDescending == desc) Icon(Icons.Outlined.Check, null) },
                                    onClick = { sortDescending = desc; sortMenu = false },
                                )
                            }
                        }
                    }
                },
            )
        }
        if (busy) androidx.compose.material3.LinearProgressIndicator(Modifier.fillMaxWidth())
        PullToRefreshBox(isRefreshing = folders.loading && folders.data != null, onRefresh = { nav.changed() }) {
            when {
                folders.data == null && folders.error != null -> ErrorState(folders.error, folders.reload)
                folders.data == null -> Loading()
                else -> LazyColumn(Modifier.fillMaxSize(), state = list, contentPadding = PaddingValues(bottom = 88.dp)) {
                    items(children, key = { "f${it.id}" }) { f ->
                        val subs = all.count { it.parentId == f.id }
                        FolderRow(f.name, folderInfo(f.documentCount, subs), Icons.Outlined.Folder, folderColor(f.color)) {
                            selected.clear(); places.add(Place.In(f))
                        }
                    }
                    if (place == Place.Top) {
                        item(key = "unfiled") {
                            FolderRow("Without folder", "Documents not filed yet", Icons.Outlined.FolderOff, MaterialTheme.colorScheme.onSurfaceVariant) { places.add(Place.Unfiled) }
                        }
                        item(key = "paper") {
                            val waiting = nav.counts?.paper ?: 0
                            FolderRow(
                                "Paper originals",
                                if (waiting == 0) "Everything put away" else if (waiting == 1) "1 document to put away" else "$waiting documents to put away",
                                Icons.Outlined.Inventory2,
                                if (waiting > 0) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant,
                            ) { nav.open(Route.PutAway) }
                        }
                        if (children.isEmpty()) {
                            item { Text("No folders yet. Create them in the web app or approve a suggestion in the inbox.", Modifier.padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant) }
                        }
                    } else {
                        if (children.isNotEmpty() && paged.items.isNotEmpty()) item { HorizontalDivider(Modifier.padding(vertical = 4.dp)) }
                        items(paged.items, key = { it.id }) { doc ->
                            val isSelected = doc.id in selected
                            DocumentRow(
                                doc,
                                Modifier.combinedClickable(
                                    onClick = {
                                        when {
                                            selected.isEmpty() -> nav.open(Route.Document(doc.id, doc.title))
                                            isSelected -> selected.remove(doc.id)
                                            else -> selected.add(doc.id)
                                        }
                                    },
                                    onLongClick = { if (!isSelected) selected.add(doc.id) },
                                ),
                                showFolder = false,
                                selected = isSelected,
                            )
                        }
                        listStatus(paged, emptyText = if (children.isEmpty()) "This folder is empty." else null)
                    }
                }
            }
        }
    }

    if (moving) {
        FolderPicker(
            title = "Move ${docs(selected.size)}",
            current = (place as? Place.In)?.folder?.id,
            onDismiss = { moving = false },
            onPick = { id, path ->
                moving = false
                bulk("move", folderId = id) { n -> "${docs(n)} moved to $path" }
            },
        )
    }
}

private fun folderInfo(docs: Int, subs: Int) = listOfNotNull(
    docs.takeIf { it > 0 }?.let { if (it == 1) "1 document" else "$it documents" },
    subs.takeIf { it > 0 }?.let { if (it == 1) "1 folder" else "$it folders" },
).joinToString(" · ").ifEmpty { "Empty" }

@Composable
private fun FolderRow(name: String, info: String, icon: androidx.compose.ui.graphics.vector.ImageVector, tint: Color, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = 16.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(icon, null, tint = tint)
        Spacer(Modifier.width(16.dp))
        Column(Modifier.weight(1f)) {
            Text(name, style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(info, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Icon(Icons.AutoMirrored.Outlined.KeyboardArrowRight, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

private fun androidx.compose.foundation.lazy.LazyListScope.listStatus(paged: Paged, emptyText: String?) {
    when {
        paged.loading -> item(key = "loading") {
            Row(Modifier.fillMaxWidth().padding(24.dp), horizontalArrangement = androidx.compose.foundation.layout.Arrangement.Center) {
                CircularProgressIndicator(Modifier.size(28.dp))
            }
        }
        paged.error != null -> item(key = "error") { Text(paged.error!!, Modifier.padding(24.dp), color = MaterialTheme.colorScheme.error) }
        paged.loaded && paged.items.isEmpty() && emptyText != null -> item(key = "empty") {
            Text(emptyText, Modifier.padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

// --- Search ------------------------------------------------------------------------------------------

private enum class Scope(val label: String) { All("All"), Inbox("Inbox"), Todo("Todo"), Important("Important") }

@Composable
fun SearchScreen() {
    val api = LocalApi.current
    val nav = LocalNav.current
    val session = LocalSession.current
    val focus = LocalFocusManager.current
    var query by rememberSaveable { mutableStateOf("") }
    var scope by rememberSaveable { mutableStateOf(Scope.All) }
    var debounced by remember { mutableStateOf(query) }
    LaunchedEffect(query) {
        delay(350)
        debounced = query.trim()
    }
    val paged = remember(debounced, scope) {
        Paged { page ->
            api.documents(
                q = debounced,
                status = when (scope) {
                    Scope.Inbox -> listOf("new")
                    Scope.Todo -> listOf("todo")
                    else -> emptyList()
                },
                important = if (scope == Scope.Important) true else null,
                page = page,
            )
        }
    }
    LaunchedEffect(debounced, scope, nav.version) { paged.reset(session) }
    val list = rememberLazyListState()
    LoadMore(list, paged)
    val focusRequester = remember { FocusRequester() }
    var focusedOnce by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(Unit) {
        if (!focusedOnce) { focusRequester.requestFocus(); focusedOnce = true }
    }

    Column(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.surface).statusBarsPadding()) {
        TextField(
            value = query,
            onValueChange = { query = it },
            placeholder = { Text("Search all documents") },
            leadingIcon = { IconButton(onClick = nav.back) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") } },
            trailingIcon = {
                if (query.isNotEmpty()) IconButton(onClick = { query = "" }) { Icon(Icons.Outlined.Clear, "Clear") }
            },
            singleLine = true,
            shape = MaterialTheme.shapes.extraLarge,
            colors = TextFieldDefaults.colors(
                focusedIndicatorColor = Color.Transparent,
                unfocusedIndicatorColor = Color.Transparent,
            ),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
            keyboardActions = KeyboardActions(onSearch = { focus.clearFocus() }),
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp)
                .padding(top = 12.dp, bottom = 8.dp)
                .focusRequester(focusRequester),
        )
        Row(Modifier.padding(horizontal = 16.dp), horizontalArrangement = androidx.compose.foundation.layout.Arrangement.spacedBy(8.dp)) {
            Scope.entries.forEach { s ->
                FilterChip(selected = scope == s, onClick = { scope = s }, label = { Text(s.label) })
            }
        }
        Text(
            when {
                debounced.isEmpty() -> "Recently added"
                !paged.loaded -> " "
                paged.total == 1 -> "1 result"
                else -> "${paged.total} results"
            },
            style = MaterialTheme.typography.labelLarge,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(start = 16.dp, top = 12.dp, bottom = 4.dp),
        )
        if (debounced.isNotEmpty() && paged.loaded && paged.items.isEmpty()) {
            CenterMessage("Nothing found", "No document contains “$debounced”. Try fewer or other words.", Icons.Outlined.SearchOff)
        } else {
            LazyColumn(Modifier.fillMaxSize().navigationBarsPadding().imePadding(), state = list, contentPadding = PaddingValues(bottom = 24.dp)) {
                items(paged.items, key = { it.id }) { doc ->
                    DocumentRow(doc, Modifier.clickable { focus.clearFocus(); nav.open(Route.Document(doc.id, doc.title)) })
                }
                listStatus(paged, emptyText = null)
            }
        }
    }
}

// --- Folder picker -------------------------------------------------------------------------------------

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun FolderPicker(title: String, current: Int?, onDismiss: () -> Unit, onPick: (Int?, String) -> Unit) {
    val api = LocalApi.current
    val folders = rememberLoad { api.folders() }
    var filter by remember { mutableStateOf("") }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxHeight(0.9f)) {
            Text(title, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(horizontal = 20.dp))
            OutlinedTextField(
                value = filter,
                onValueChange = { filter = it },
                placeholder = { Text("Find a folder") },
                leadingIcon = { Icon(Icons.Outlined.Search, null) },
                singleLine = true,
                modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 12.dp),
            )
            when {
                folders.data == null && folders.error != null -> ErrorState(folders.error, folders.reload)
                folders.data == null -> Loading()
                else -> {
                    val shown = folders.data.sortedBy { it.path.lowercase() }
                        .filter { filter.isBlank() || it.path.contains(filter.trim(), ignoreCase = true) }
                    LazyColumn(contentPadding = PaddingValues(bottom = 32.dp)) {
                        items(shown, key = { it.id }) { f -> PickRow(f, filtered = filter.isNotBlank(), selected = f.id == current) { onPick(f.id, f.path) } }
                        if (shown.isEmpty()) item { Text("No folder matches “$filter”.", Modifier.padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant) }
                    }
                }
            }
        }
    }
}

@Composable
private fun PickRow(f: Folder, filtered: Boolean, selected: Boolean, onClick: () -> Unit) {
    val depth = if (filtered) 0 else f.path.split(" / ").size - 1
    Row(
        Modifier.fillMaxWidth().clickable(onClick = onClick).padding(start = 20.dp + (depth * 20).dp, end = 20.dp, top = 12.dp, bottom = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Outlined.Folder, null, Modifier.size(20.dp), tint = folderColor(f.color))
        Spacer(Modifier.width(12.dp))
        Text(
            if (filtered) f.path else f.name,
            style = MaterialTheme.typography.bodyLarge,
            fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
            color = if (selected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface,
        )
    }
}
