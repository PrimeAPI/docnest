package app.docnest.android.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.outlined.CheckCircle
import androidx.compose.material.icons.outlined.ErrorOutline
import androidx.compose.material.icons.outlined.HourglassEmpty
import androidx.compose.material.icons.outlined.Block
import androidx.compose.material.icons.outlined.TaskAlt
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.docnest.android.api.Queue
import app.docnest.android.api.QueueItem
import kotlinx.coroutines.delay

/** The processing queue, as in the web app: running, waiting and recently finished documents. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ProcessingScreen() {
    val api = LocalApi.current
    val nav = LocalNav.current
    val session = LocalSession.current
    var queue by remember { mutableStateOf<Queue?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    // Refreshes while it is open, like the web app's queue
    LaunchedEffect(Unit) {
        while (true) {
            session.attempt { api.processing() }.onSuccess { queue = it; error = null }.onFailure { error = it.userMessage() }
            delay(3000)
        }
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("Processing") },
                navigationIcon = { IconButton(onClick = { nav.changed(); nav.back() }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") } },
            )
        },
    ) { padding ->
        val q = queue
        when {
            q == null && error != null -> ErrorState(error!!) { error = null }
            q == null -> Loading()
            q.running.isEmpty() && q.queued.isEmpty() && q.history.isEmpty() ->
                CenterMessage("Nothing to process", "New scans and uploads show up here while DocNest reads them.", Icons.Outlined.TaskAlt)
            else -> LazyColumn(
                Modifier.fillMaxSize().padding(top = padding.calculateTopPadding()).navigationBarsPadding(),
                contentPadding = PaddingValues(bottom = 24.dp),
            ) {
                section("Processing now", q.running)
                section(if (q.queuedTotal > q.queued.size) "Waiting (${q.queuedTotal})" else "Waiting", q.queued)
                section("Recently finished", q.history)
            }
        }
    }
}

private fun LazyListScope.section(title: String, jobs: List<QueueItem>) {
    if (jobs.isEmpty()) return
    item(key = title) {
        Text(
            title, style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary,
            modifier = Modifier.padding(start = 16.dp, top = 16.dp, bottom = 4.dp),
        )
    }
    items(jobs, key = { "$title${it.id}" }) { JobRow(it) }
}

@Composable
private fun JobRow(job: QueueItem) {
    val nav = LocalNav.current
    Row(
        Modifier.fillMaxWidth().clickable { nav.open(Route.Document(job.documentId, job.title)) }.padding(horizontal = 16.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        when {
            job.state == "running" -> CircularProgressIndicator(Modifier.size(22.dp), strokeWidth = 2.5.dp)
            job.state == "queued" -> Icon(Icons.Outlined.HourglassEmpty, "Waiting", tint = MaterialTheme.colorScheme.onSurfaceVariant)
            job.outcome == "failed" -> Icon(Icons.Outlined.ErrorOutline, "Failed", tint = MaterialTheme.colorScheme.error)
            job.outcome == "cancelled" -> Icon(Icons.Outlined.Block, "Cancelled", tint = MaterialTheme.colorScheme.onSurfaceVariant)
            else -> Icon(Icons.Outlined.CheckCircle, "Done", tint = MaterialTheme.colorScheme.primary)
        }
        Spacer(Modifier.width(16.dp))
        Column(Modifier.weight(1f)) {
            Text(job.title, style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(
                jobStatus(job),
                style = MaterialTheme.typography.bodySmall,
                color = if (job.outcome == "failed") MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            if (job.state == "running" && job.steps > 0) {
                LinearProgressIndicator(
                    progress = { (job.step.toFloat() / job.steps).coerceIn(0f, 1f) },
                    modifier = Modifier.fillMaxWidth().padding(top = 6.dp),
                )
            }
        }
    }
}

/** "Text recognition · step 2 of 4", "Failed: …", "Done in 12 s". */
internal fun jobStatus(job: QueueItem): String {
    val stage = job.stage.replace('_', ' ').replaceFirstChar { it.uppercase() }
    return when {
        job.state == "running" && job.steps > 0 -> "$stage · step ${job.step} of ${job.steps}"
        job.state == "running" -> stage.ifEmpty { "Working" }
        job.state == "queued" -> "Waiting" + (if (job.phase.isNotEmpty()) " · ${job.phase}" else "")
        job.outcome == "failed" -> "Failed" + (if (job.error.isNotBlank()) ": ${job.error}" else "")
        job.outcome == "cancelled" -> "Cancelled"
        else -> listOfNotNull("Done", job.durationSeconds?.let { "in ${it.toInt().coerceAtLeast(1)} s" }, formatDateTime(job.finishedAt)).joinToString(" · ")
    }
}
