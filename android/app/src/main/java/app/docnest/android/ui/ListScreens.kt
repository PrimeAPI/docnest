package app.docnest.android.ui

import androidx.compose.foundation.clickable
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

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun FoldersScreen(padding: PaddingValues, places: MutableList<Place>) {
    val api = LocalApi.current
    val nav = LocalNav.current
    val session = LocalSession.current
    val folders = rememberLoad(nav.version) { api.folders() }
    val place = places.lastOrNull() ?: Place.Top
    val all = folders.data.orEmpty()
    val children = all.filter { it.parentId == (place as? Place.In)?.folder?.id }.sortedBy { it.name.lowercase() }
    val paged = remember(place) {
        Paged { page ->
            when (place) {
                Place.Top -> DocumentPage(emptyList(), 0, 1, 30)
                Place.Unfiled -> api.documents(unfiled = true, page = page)
                is Place.In -> api.documents(folder = place.folder.id, page = page)
            }
        }
    }
    LaunchedEffect(place, nav.version) { paged.reset(session) }
    val list = rememberLazyListState()
    LoadMore(list, paged)

    Column(Modifier.fillMaxSize().padding(bottom = padding.calculateBottomPadding())) {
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
        )
        PullToRefreshBox(isRefreshing = folders.loading && folders.data != null, onRefresh = { nav.changed() }) {
            when {
                folders.data == null && folders.error != null -> ErrorState(folders.error, folders.reload)
                folders.data == null -> Loading()
                else -> LazyColumn(Modifier.fillMaxSize(), state = list, contentPadding = PaddingValues(bottom = 24.dp)) {
                    items(children, key = { "f${it.id}" }) { f ->
                        val subs = all.count { it.parentId == f.id }
                        FolderRow(f.name, folderInfo(f.documentCount, subs), Icons.Outlined.Folder) { places.add(Place.In(f)) }
                    }
                    if (place == Place.Top) {
                        item(key = "unfiled") {
                            FolderRow("Without folder", "Documents not filed yet", Icons.Outlined.FolderOff) { places.add(Place.Unfiled) }
                        }
                        if (children.isEmpty()) {
                            item { Text("No folders yet. Create them in the web app or approve a suggestion in the inbox.", Modifier.padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant) }
                        }
                    } else {
                        if (children.isNotEmpty() && paged.items.isNotEmpty()) item { HorizontalDivider(Modifier.padding(vertical = 4.dp)) }
                        items(paged.items, key = { it.id }) { doc ->
                            DocumentRow(doc, Modifier.clickable { nav.open(Route.Document(doc.id, doc.title)) }, showFolder = false)
                        }
                        listStatus(paged, emptyText = if (children.isEmpty()) "This folder is empty." else null)
                    }
                }
            }
        }
    }
}

private fun folderInfo(docs: Int, subs: Int) = listOfNotNull(
    docs.takeIf { it > 0 }?.let { if (it == 1) "1 document" else "$it documents" },
    subs.takeIf { it > 0 }?.let { if (it == 1) "1 folder" else "$it folders" },
).joinToString(" · ").ifEmpty { "Empty" }

@Composable
private fun FolderRow(name: String, info: String, icon: androidx.compose.ui.graphics.vector.ImageVector, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = 16.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(icon, null, tint = MaterialTheme.colorScheme.primary)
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
fun SearchScreen(padding: PaddingValues) {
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

    Column(Modifier.fillMaxSize().padding(bottom = padding.calculateBottomPadding())) {
        Spacer(Modifier.padding(top = padding.calculateTopPadding()))
        TextField(
            value = query,
            onValueChange = { query = it },
            placeholder = { Text("Search all documents") },
            leadingIcon = { Icon(Icons.Outlined.Search, null) },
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
            LazyColumn(Modifier.fillMaxSize(), state = list, contentPadding = PaddingValues(bottom = 24.dp)) {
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
        Icon(Icons.Outlined.Folder, null, Modifier.size(20.dp), tint = if (selected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant)
        Spacer(Modifier.width(12.dp))
        Text(
            if (filtered) f.path else f.name,
            style = MaterialTheme.typography.bodyLarge,
            fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
            color = if (selected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface,
        )
    }
}
