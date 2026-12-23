package app.docnest.android.ui

import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CheckBox
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.Inbox
import androidx.compose.material.icons.outlined.CheckBox
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material.icons.outlined.Inbox
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.Icon
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import app.docnest.android.Phase
import app.docnest.android.api.Counts
import app.docnest.android.api.Folder
import kotlinx.coroutines.launch

enum class Tab(val label: String, val icon: ImageVector, val selected: ImageVector) {
    Inbox("Inbox", Icons.Outlined.Inbox, Icons.Filled.Inbox),
    Todos("Todos", Icons.Outlined.CheckBox, Icons.Filled.CheckBox),
    Folders("Folders", Icons.Outlined.Folder, Icons.Filled.Folder),
}

sealed interface Route {
    data class Document(val id: String, val title: String) : Route
    data object Upload : Route
    data object Settings : Route
    data object Search : Route
    data object Processing : Route
    data object PutAway : Route
}

/** Where the folders tab is: the top level, a folder, or the documents without a folder. */
sealed interface Place {
    data object Top : Place
    data object Unfiled : Place
    data class In(val folder: Folder) : Place
}

/** What screens use to move around and to tell the others that something changed. */
class Nav(
    val open: (Route) -> Unit,
    val back: () -> Unit,
    val snackbar: SnackbarHostState,
    /** Shows a message; it stays even if the screen that sent it closes. */
    val toast: (String) -> Unit,
    val changed: () -> Unit,
    val version: Int,
    val counts: Counts?,
    val phase: Phase.Unlocked,
)

val LocalNav = staticCompositionLocalOf<Nav> { error("no nav") }

@Composable
fun AppShell(phase: Phase.Unlocked) {
    val session = LocalSession.current
    val api = LocalApi.current
    var tab by remember { mutableStateOf(Tab.Inbox) }
    val routes = remember { mutableStateListOf<Route>() }
    val places = remember { mutableStateListOf<Place>() }
    val snackbar = remember { SnackbarHostState() }
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    var version by remember { mutableIntStateOf(0) }
    var counts by remember { mutableStateOf<Counts?>(null) }
    val selecting = remember { mutableStateOf(false) } // documents are being selected in a folder

    // Fresh data whenever the app is opened again
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { version++ }
    LaunchedEffect(version) { session.attempt { api.counts() }.onSuccess { counts = it } }
    NotificationSetup(version) { version++ }
    LaunchedEffect(session.pendingDocument) {
        session.pendingDocument?.let { (id, title) ->
            if ((routes.lastOrNull() as? Route.Document)?.id != id) routes.add(Route.Document(id, title))
            session.pendingDocument = null
        }
    }
    LaunchedEffect(session.pendingShare) {
        if (session.pendingShare.isNotEmpty() && routes.lastOrNull() != Route.Upload) routes.add(Route.Upload)
    }

    val nav = Nav(
        open = { routes.add(it) },
        back = { routes.removeLastOrNull() },
        snackbar = snackbar,
        toast = { message -> scope.launch { snackbar.showSnackbar(message) } },
        changed = { version++ },
        version = version,
        counts = counts,
        phase = phase,
    )

    BackHandler(enabled = routes.isNotEmpty() || places.isNotEmpty() || tab != Tab.Inbox) {
        when {
            routes.isNotEmpty() -> routes.removeAt(routes.lastIndex)
            tab == Tab.Folders && places.isNotEmpty() -> places.removeAt(places.lastIndex)
            else -> tab = Tab.Inbox
        }
    }

    androidx.compose.runtime.CompositionLocalProvider(LocalNav provides nav) {
        val route = routes.lastOrNull()
        AnimatedContent(
            targetState = route,
            transitionSpec = {
                if (targetState != null && (initialState == null || routes.size > 1)) {
                    (slideInHorizontally { it / 3 } + fadeIn()) togetherWith fadeOut()
                } else {
                    fadeIn() togetherWith (slideOutHorizontally { it / 3 } + fadeOut())
                }
            },
            label = "route",
        ) { current ->
            when (current) {
                is Route.Document -> DocumentScreen(current.id, current.title)
                Route.Upload -> UploadScreen()
                Route.Settings -> SettingsScreen()
                Route.Search -> SearchScreen()
                Route.Processing -> ProcessingScreen()
                Route.PutAway -> PutAwayScreen()
                null -> Scaffold(
                    snackbarHost = { SnackbarHost(snackbar) },
                    floatingActionButton = {
                        if (!selecting.value) {
                            FloatingActionButton(onClick = { routes.add(Route.Search) }) { Icon(Icons.Outlined.Search, "Search") }
                        }
                    },
                    bottomBar = {
                        NavigationBar {
                            Tab.entries.forEach { t ->
                                val badge = when (t) {
                                    Tab.Inbox -> counts?.inbox
                                    Tab.Todos -> counts?.todo
                                    else -> null
                                }?.takeIf { it > 0 }
                                NavigationBarItem(
                                    selected = tab == t,
                                    onClick = {
                                        if (tab == t && t == Tab.Folders) places.clear()
                                        tab = t
                                    },
                                    icon = {
                                        BadgedBox(badge = { badge?.let { Badge { Text(if (it > 99) "99+" else "$it") } } }) {
                                            Icon(if (tab == t) t.selected else t.icon, null)
                                        }
                                    },
                                    label = { Text(t.label) },
                                )
                            }
                        }
                    },
                ) { padding ->
                    Box(Modifier.fillMaxSize()) {
                        when (tab) {
                            Tab.Inbox -> InboxScreen(padding)
                            Tab.Todos -> TodosScreen(padding)
                            Tab.Folders -> FoldersScreen(padding, places, selecting)
                        }
                    }
                }
            }
        }
    }
}
