package app.docnest.android.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Clear
import androidx.compose.material.icons.outlined.Event
import androidx.compose.material.icons.outlined.PersonAdd
import androidx.compose.material3.Button
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.MenuAnchorType
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberDatePickerState
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.unit.dp
import app.docnest.android.api.Ref
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneOffset

/** What DocNest read from a document, as it can be corrected on the phone. */
data class Facts(val title: String, val date: String?, val from: Ref?, val type: Ref?)

/** Only what changed, in the shape of the mobile API's DocumentPatchIn. */
internal fun changes(before: Facts, title: String, date: String?, fromText: String, fromId: Int?, typeId: Int?): JsonObject =
    buildJsonObject {
        if (title.isNotBlank() && title.trim() != before.title) put("title", title.trim())
        if (date != before.date) if (date == null) put("clear_document_date", true) else put("document_date", date)
        val name = fromText.trim()
        when {
            name.isEmpty() -> if (before.from != null) put("clear_correspondent", true)
            fromId != null -> if (fromId != before.from?.id) put("correspondent_id", fromId)
            name != before.from?.name -> put("correspondent_name", name)
        }
        if (typeId != null && typeId != before.type?.id) put("document_type_id", typeId)
    }

/** Correct title, date, sender and type. Calls [onSaved] with the snackbar message. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun EditSheet(id: String, facts: Facts, onDismiss: () -> Unit, onSaved: (String) -> Unit) {
    val api = LocalApi.current
    val session = LocalSession.current
    val scope = rememberCoroutineScope()
    val senders = rememberLoad { api.correspondents() }
    val types = rememberLoad { api.documentTypes() }
    var title by remember { mutableStateOf(facts.title) }
    var date by remember { mutableStateOf(facts.date) }
    var fromText by remember { mutableStateOf(facts.from?.name ?: "") }
    var fromId by remember { mutableStateOf(facts.from?.id) }
    var type by remember { mutableStateOf(facts.type) }
    var picking by remember { mutableStateOf(false) }
    var typeMenu by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }

    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.verticalScroll(rememberScrollState()).imePadding().padding(horizontal = 20.dp).padding(bottom = 24.dp)) {
            Text("Edit details", style = MaterialTheme.typography.titleLarge)
            Spacer(Modifier.height(16.dp))
            OutlinedTextField(
                value = title, onValueChange = { title = it }, label = { Text("Title") },
                keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences),
                modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(12.dp))
            OutlinedTextField(
                value = formatDate(date) ?: "", onValueChange = {}, readOnly = true, label = { Text("Date on the document") },
                placeholder = { Text("No date") },
                leadingIcon = { IconButton(onClick = { picking = true }) { Icon(Icons.Outlined.Event, "Choose date") } },
                trailingIcon = { if (date != null) IconButton(onClick = { date = null }) { Icon(Icons.Outlined.Clear, "No date") } },
                modifier = Modifier.fillMaxWidth(),
                interactionSource = remember { androidx.compose.foundation.interaction.MutableInteractionSource() }.also { source ->
                    androidx.compose.runtime.LaunchedEffect(source) {
                        source.interactions.collect { if (it is androidx.compose.foundation.interaction.PressInteraction.Release) picking = true }
                    }
                },
            )
            Spacer(Modifier.height(12.dp))
            OutlinedTextField(
                value = fromText,
                onValueChange = { fromText = it; fromId = null },
                label = { Text("From") },
                singleLine = true,
                trailingIcon = { if (fromText.isNotEmpty()) IconButton(onClick = { fromText = ""; fromId = null }) { Icon(Icons.Outlined.Clear, "No sender") } },
                modifier = Modifier.fillMaxWidth(),
            )
            // Known senders that match what is typed; anything else becomes a new sender
            val query = fromText.trim()
            if (fromId == null && query.isNotEmpty()) {
                val matches = senders.data.orEmpty().filter { it.name.contains(query, ignoreCase = true) }.sortedByDescending { it.documentCount }.take(5)
                matches.forEach { c ->
                    Text(
                        c.name,
                        Modifier.fillMaxWidth().clickable { fromText = c.name; fromId = c.id }.padding(horizontal = 16.dp, vertical = 10.dp),
                        style = MaterialTheme.typography.bodyLarge,
                    )
                }
                if (matches.none { it.name.equals(query, ignoreCase = true) }) {
                    Row(Modifier.padding(horizontal = 16.dp, vertical = 8.dp)) {
                        Icon(Icons.Outlined.PersonAdd, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
                        Spacer(Modifier.padding(start = 8.dp))
                        Text("“$query” is added as a new sender", style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
            }
            Spacer(Modifier.height(12.dp))
            ExposedDropdownMenuBox(expanded = typeMenu, onExpandedChange = { typeMenu = it }) {
                OutlinedTextField(
                    value = type?.name ?: "", onValueChange = {}, readOnly = true, label = { Text("Type") },
                    placeholder = { Text("No type") },
                    trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(typeMenu) },
                    modifier = Modifier.fillMaxWidth().menuAnchor(MenuAnchorType.PrimaryNotEditable),
                )
                ExposedDropdownMenu(expanded = typeMenu, onDismissRequest = { typeMenu = false }) {
                    types.data.orEmpty().sortedBy { it.name.lowercase() }.forEach { t ->
                        DropdownMenuItem(text = { Text(t.name) }, onClick = { type = Ref(t.id, t.name); typeMenu = false })
                    }
                }
            }
            error?.let { Text(it, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(top = 12.dp)) }
            Spacer(Modifier.height(20.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = onDismiss, modifier = Modifier.weight(1f)) { Text("Cancel") }
                Button(
                    onClick = {
                        // A sender typed out in full is the known one, not a new one
                        val known = fromId ?: senders.data?.firstOrNull { it.name.equals(fromText.trim(), ignoreCase = true) }?.id
                        val body = changes(facts, title, date, fromText, known, type?.id)
                        if (body.isEmpty()) return@Button onDismiss()
                        busy = true
                        scope.launch {
                            session.attempt { api.edit(id, body) }
                                .onSuccess { onSaved("Details saved") }
                                .onFailure { error = it.userMessage() }
                            busy = false
                        }
                    },
                    enabled = !busy && title.isNotBlank(),
                    modifier = Modifier.weight(1f),
                ) { Text("Save") }
            }
        }
    }

    if (picking) {
        val state = rememberDatePickerState(
            initialSelectedDateMillis = date?.let { LocalDate.parse(it).atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli() },
        )
        DatePickerDialog(
            onDismissRequest = { picking = false },
            confirmButton = {
                TextButton(onClick = {
                    state.selectedDateMillis?.let { date = Instant.ofEpochMilli(it).atZone(ZoneOffset.UTC).toLocalDate().toString() }
                    picking = false
                }) { Text("OK") }
            },
            dismissButton = { TextButton(onClick = { picking = false }) { Text("Cancel") } },
        ) { DatePicker(state) }
    }
}
