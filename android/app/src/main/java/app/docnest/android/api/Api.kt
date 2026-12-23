package app.docnest.android.api

import app.docnest.android.push.Registration
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.util.concurrent.TimeUnit

/** An error the server answered with; [message] is its explanation, ready to show. */
class ApiException(val status: Int, message: String) : IOException(message)

/** The phone's token is no longer accepted (signed out in the web app, expired or revoked). */
class SignedOutException : IOException("This phone was signed out of DocNest.")

val json = Json { ignoreUnknownKeys = true; explicitNulls = false }
private val JSON = "application/json".toMediaType()

// No cache: nothing the server sends is written to the phone's storage.
private val http: OkHttpClient = OkHttpClient.Builder()
    .connectTimeout(15, TimeUnit.SECONDS)
    .readTimeout(60, TimeUnit.SECONDS)
    .writeTimeout(120, TimeUnit.SECONDS)
    .cache(null)
    .build()

/** The server address from the QR code or typed in; `null` if it is not a usable https URL. */
fun parseServer(input: String, allowCleartext: Boolean): HttpUrl? {
    val text = input.trim().trimEnd('/').let { if ("://" in it) it else "https://$it" }
    val url = text.toHttpUrlOrNull() ?: return null
    if (url.scheme != "https" && !(allowCleartext && url.host in setOf("10.0.2.2", "localhost"))) return null
    return url
}

/** The mobile API (/api/mobile/v1/). Every call runs on the IO dispatcher. */
class Api(private val server: HttpUrl, private val token: String?) {

    private fun url(path: String, query: Map<String, Any?> = emptyMap()): HttpUrl =
        server.newBuilder().addPathSegments("api/mobile/v1").addPathSegments(path.trimStart('/')).apply {
            query.forEach { (k, v) ->
                when (v) {
                    null -> {}
                    is List<*> -> v.forEach { addQueryParameter(k, it.toString()) }
                    else -> addQueryParameter(k, v.toString())
                }
            }
        }.build()

    private suspend fun send(request: Request.Builder): ByteArray = withContext(Dispatchers.IO) {
        token?.let { request.header("Authorization", "Bearer $it") }
        request.header("User-Agent", "DocNest-Android")
        http.newCall(request.build()).execute().use { r ->
            val body = r.body?.bytes() ?: ByteArray(0)
            if (r.code == 401 && token != null) throw SignedOutException()
            if (!r.isSuccessful) throw ApiException(r.code, detail(body) ?: "The server answered ${r.code}.")
            body
        }
    }

    private fun detail(body: ByteArray): String? = runCatching {
        (json.parseToJsonElement(body.decodeToString()) as JsonObject)["detail"]?.jsonPrimitive?.content
    }.getOrNull()

    private suspend inline fun <reified T> get(path: String, query: Map<String, Any?> = emptyMap()): T =
        json.decodeFromString(send(Request.Builder().url(url(path, query))).decodeToString())

    private suspend inline fun <reified T> post(path: String, body: JsonObject, method: String = "POST"): T =
        json.decodeFromString(
            send(Request.Builder().url(url(path)).method(method, body.toString().toRequestBody(JSON))).decodeToString(),
        )

    suspend fun pair(code: String, deviceName: String): PairResult =
        post("pair", buildJsonObject { put("code", code); put("device_name", deviceName) })

    suspend fun me(): Me = get("me")
    suspend fun counts(): Counts = get("counts")
    suspend fun inbox(): Inbox = get("inbox")
    suspend fun todos(): List<DocumentItem> = get("todos")
    suspend fun folders(): List<Folder> = get("folders")
    suspend fun documentTypes(): List<Choice> = get("document-types")
    suspend fun correspondents(): List<Choice> = get("correspondents")
    suspend fun processing(): Queue = get("processing")
    suspend fun document(id: String): DocumentDetail = get("documents/$id")

    suspend fun documents(
        q: String = "",
        folder: Int? = null,
        unfiled: Boolean = false,
        status: List<String> = emptyList(),
        important: Boolean? = null,
        sort: String? = null,
        page: Int = 1,
    ): DocumentPage = get(
        "documents",
        mapOf(
            "q" to q.ifBlank { null }, "folder" to folder, "unfiled" to unfiled.takeIf { it },
            "status" to status, "important" to important, "sort" to sort, "page" to page,
        ),
    )

    /** action: accept | folder | dismiss. status: new | todo | done (or null to keep). */
    suspend fun file(id: String, action: String, folderId: Int? = null, status: String? = null): DocumentDetail =
        post(
            "documents/$id/file",
            buildJsonObject {
                put("action", action)
                folderId?.let { put("folder_id", it) }
                status?.let { put("status", it) }
            },
        )

    suspend fun update(id: String, status: String? = null, important: Boolean? = null): DocumentDetail =
        post(
            "documents/$id",
            buildJsonObject {
                status?.let { put("status", it) }
                important?.let { put("is_important", it) }
            },
            method = "PATCH",
        )

    /** Corrects what DocNest read. Only the fields of [changes] are sent (see DocumentPatchIn). */
    suspend fun edit(id: String, changes: JsonObject): DocumentDetail = post("documents/$id", changes, method = "PATCH")

    /** action: move | status_done | status_todo | status_new | important | unimportant */
    suspend fun bulk(ids: List<String>, action: String, folderId: Int? = null) {
        send(
            Request.Builder().url(url("bulk")).post(
                buildJsonObject {
                    put("ids", kotlinx.serialization.json.JsonArray(ids.map { kotlinx.serialization.json.JsonPrimitive(it) }))
                    put("action", action)
                    folderId?.let { put("folder_id", it) }
                }.toString().toRequestBody(JSON),
            ),
        )
    }

    suspend fun paperLocations(): List<PaperLocation> = get("paper/locations")

    suspend fun paperPending(): PaperPending = get("paper/pending")

    suspend fun newPaperLocation(name: String, parentId: Int?, capacity: Int): PaperLocation =
        post("paper/locations", buildJsonObject {
            put("name", name)
            parentId?.let { put("parent_id", it) }
            put("capacity", capacity)
        })

    /** Puts the documents on top of the location's stack, in scan order. */
    suspend fun putAway(locationId: Int, ids: List<String>): Placed =
        post("paper/locations/$locationId/place", buildJsonObject {
            put("ids", kotlinx.serialization.json.JsonArray(ids.map { kotlinx.serialization.json.JsonPrimitive(it) }))
        })

    suspend fun pdf(id: String): ByteArray = send(Request.Builder().url(url("documents/$id/file")))

    suspend fun thumbnail(id: String): ByteArray = send(Request.Builder().url(url("documents/$id/thumbnail")))

    suspend fun upload(name: String, mime: String, bytes: ByteArray, folderId: Int?): UploadResult {
        val body = MultipartBody.Builder().setType(MultipartBody.FORM)
            .addFormDataPart("file", name, bytes.toRequestBody(mime.toMediaType()))
            .apply { folderId?.let { addFormDataPart("folder_id", it.toString()) } }
            .build()
        return json.decodeFromString(send(Request.Builder().url(url("upload")).post(body)).decodeToString())
    }

    suspend fun pushKey(): PushKey = get("push")

    suspend fun pushRegister(registration: Registration) {
        send(Request.Builder().url(url("push")).put(json.encodeToString(Registration.serializer(), registration).toRequestBody(JSON)))
    }

    suspend fun pushTest() {
        send(Request.Builder().url(url("push/test")).post(ByteArray(0).toRequestBody(JSON)))
    }

    suspend fun logout() {
        send(Request.Builder().url(url("logout")).post(ByteArray(0).toRequestBody(JSON)))
    }
}
