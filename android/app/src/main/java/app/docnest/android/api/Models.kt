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
) {
    val processing get() = processingState == "pending" || processingState == "running"
}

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
data class Counts(val inbox: Int, val todo: Int, val processing: Int = 0, val failed: Int = 0)

@Serializable
data class Me(val username: String, @SerialName("device_id") val deviceId: Int, @SerialName("device_name") val deviceName: String)

@Serializable
data class PairResult(val token: String, val me: Me)

@Serializable
data class UploadResult(val id: String, val duplicate: Boolean)
