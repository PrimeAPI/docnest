package app.docnest.android.api

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// Mirrors of the mobile API's schemas (backend/apps/mobile/api.py). Unknown fields are ignored.

@Serializable
data class Ref(val id: Int, val name: String)

@Serializable
data class FolderRef(val id: Int, val name: String, val path: String)

@Serializable
data class TagRef(val id: Int, val name: String, val color: String = "slate")

@Serializable
data class Snippet(val text: String, val highlights: List<List<Int>> = emptyList())

@Serializable
data class DocumentItem(
    val id: String,
    val title: String,
    val folder: FolderRef? = null,
    @SerialName("document_type") val documentType: Ref? = null,
    val correspondent: Ref? = null,
    val tags: List<TagRef> = emptyList(),
    val status: String,
    @SerialName("is_important") val isImportant: Boolean = false,
    @SerialName("is_read") val isRead: Boolean = true,
    @SerialName("document_date") val documentDate: String? = null,
    @SerialName("uploaded_at") val uploadedAt: String,
    @SerialName("page_count") val pageCount: Int = 0,
    @SerialName("processing_state") val processingState: String = "done",
    @SerialName("processing_error") val processingError: String = "",
    val snippet: Snippet? = null,
) {
    val processing get() = processingState == "pending" || processingState == "running"
    val failed get() = processingState == "failed"
}

@Serializable
data class DocumentPage(val items: List<DocumentItem>, val total: Int, val page: Int, @SerialName("page_size") val pageSize: Int)

@Serializable
data class FilingSuggestion(
    @SerialName("anchor_id") val anchorId: Int? = null,
    @SerialName("anchor_path") val anchorPath: String = "",
    val new: List<String> = emptyList(),
    val reason: String = "",
) {
    /** "Insurance / Car" with the folders approving would create. */
    val target get() = (listOf(anchorPath).filter { it.isNotEmpty() } + new).joinToString(" / ")
}

@Serializable
data class InboxItem(val document: DocumentItem, val suggestion: FilingSuggestion? = null)

@Serializable
data class Inbox(val items: List<InboxItem>, val total: Int, val planning: Boolean = false)

@Serializable
data class DocumentDetail(
    val id: String,
    val title: String,
    val folder: FolderRef? = null,
    @SerialName("document_type") val documentType: Ref? = null,
    val correspondent: Ref? = null,
    val tags: List<TagRef> = emptyList(),
    val status: String,
    @SerialName("is_important") val isImportant: Boolean = false,
    @SerialName("document_date") val documentDate: String? = null,
    @SerialName("uploaded_at") val uploadedAt: String,
    @SerialName("page_count") val pageCount: Int = 0,
    @SerialName("processing_state") val processingState: String = "done",
    @SerialName("processing_error") val processingError: String = "",
    @SerialName("filing_suggestion") val filingSuggestion: FilingSuggestion? = null,
    @SerialName("received_from") val receivedFrom: String = "",
    @SerialName("original_filename") val originalFilename: String? = null,
    val stored: Boolean = true,
    val paper: Paper = Paper(),
) {
    val processing get() = processingState == "pending" || processingState == "running"
}

// --- Paper originals ---------------------------------------------------------------------------

@Serializable
data class Neighbour(val id: String, val title: String)

/** Where a sheet lies in its location's stack (newest batch on top). */
@Serializable
data class PaperPosition(
    @SerialName("index_from_top") val indexFromTop: Int,
    val count: Int,
    val sheets: Int,
    @SerialName("sheets_above") val sheetsAbove: Int,
    @SerialName("sheets_below") val sheetsBelow: Int,
    @SerialName("total_sheets") val totalSheets: Int,
    val capacity: Int,
    val above: Neighbour? = null,
    val below: Neighbour? = null,
)

@Serializable
data class Paper(
    @SerialName("has_paper") val hasPaper: Boolean = false,
    @SerialName("location_id") val locationId: Int? = null,
    @SerialName("location_path") val locationPath: String? = null,
    @SerialName("placed_at") val placedAt: String? = null,
    val position: PaperPosition? = null,
)

@Serializable
data class PaperLocation(
    val id: Int,
    val name: String,
    @SerialName("parent_id") val parentId: Int? = null,
    val path: String,
    val capacity: Int,
    @SerialName("document_count") val documentCount: Int = 0,
    val sheets: Int = 0,
    @SerialName("created_at") val createdAt: String = "",
)

@Serializable
data class PendingPaper(
    val id: String,
    val title: String,
    @SerialName("uploaded_at") val uploadedAt: String,
    val correspondent: String? = null,
    val sheets: Int = 1,
    @SerialName("folder_id") val folderId: Int? = null,
    val folder: String? = null,
    @SerialName("folder_color") val folderColor: String? = null,
)

@Serializable
data class PaperPending(val documents: List<PendingPaper> = emptyList(), val sheets: Int = 0)

@Serializable
data class Placed(val placed: Int, val location: PaperLocation)

@Serializable
data class Folder(
    val id: Int,
    val name: String,
    @SerialName("parent_id") val parentId: Int? = null,
    val path: String,
    @SerialName("document_count") val documentCount: Int = 0,
    val color: String = "slate",
)

@Serializable
data class Choice(val id: Int, val name: String, @SerialName("document_count") val documentCount: Int = 0)

@Serializable
data class QueueItem(
    val id: Int,
    @SerialName("document_id") val documentId: String,
    val title: String,
    val state: String,
    val phase: String = "",
    val stage: String = "",
    val step: Int = 0,
    val steps: Int = 0,
    val outcome: String = "",
    val error: String = "",
    @SerialName("created_at") val createdAt: String = "",
    @SerialName("finished_at") val finishedAt: String? = null,
    @SerialName("duration_seconds") val durationSeconds: Double? = null,
)

@Serializable
data class Queue(
    val running: List<QueueItem> = emptyList(),
    val queued: List<QueueItem> = emptyList(),
    @SerialName("queued_total") val queuedTotal: Int = 0,
    val history: List<QueueItem> = emptyList(),
)

@Serializable
data class Counts(val inbox: Int, val todo: Int, val processing: Int = 0, val failed: Int = 0, val paper: Int = 0)

@Serializable
data class Me(val username: String, @SerialName("device_id") val deviceId: Int, @SerialName("device_name") val deviceName: String)

@Serializable
data class PairResult(val token: String, val me: Me)

@Serializable
data class UploadResult(val id: String, val duplicate: Boolean)

/** The server's public key, which this phone registers with for notifications. */
@Serializable
data class PushKey(val key: String)
