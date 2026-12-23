package app.docnest.android.push

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.core.content.edit
import app.docnest.android.DocNestApp
import app.docnest.android.MainActivity
import app.docnest.android.R
import app.docnest.android.api.json
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.serialization.Serializable
import org.unifiedpush.android.connector.FailedReason
import org.unifiedpush.android.connector.PushService
import org.unifiedpush.android.connector.UnifiedPush
import org.unifiedpush.android.connector.data.PushEndpoint
import org.unifiedpush.android.connector.data.PushMessage

/** Where the server sends this phone's notifications, and the keys it encrypts them with. */
@Serializable
data class Registration(val endpoint: String, val p256dh: String, val auth: String)

/** What the server sends about a new document (see backend/apps/mobile/push.py). */
@Serializable
data class NewDocument(val id: String? = null, val title: String = "", val sender: String? = null, val problem: String? = null)

sealed interface PushState {
    data object Connecting : PushState
    data object On : PushState
    data class Failed(val reason: String) : PushState
}

/**
 * Notifications about new documents. They come through Google Play services, which keep one
 * connection open for the whole phone, so they arrive with the app closed and the phone asleep.
 * The content is encrypted by the DocNest server for this phone; Google cannot read it.
 */
object Push {
    private const val CHANNEL = "new-documents"
    private const val REGISTRATION = "registration"
    private const val ASKED = "asked"
    private const val QUIET_MS = 60_000L

    val state = MutableStateFlow<PushState>(PushState.Connecting)
    /** Kept, because Google may replace it while the app is locked; the server gets it at the next unlock. */
    val registration = MutableStateFlow<Registration?>(null)
    /** A document arrived while the app is running. */
    val arrived = MutableSharedFlow<Unit>(extraBufferCapacity = 1)

    private fun prefs(context: Context) = context.getSharedPreferences("push", Context.MODE_PRIVATE)

    fun start(context: Context) {
        registration.value = prefs(context).getString(REGISTRATION, null)
            ?.let { runCatching { json.decodeFromString<Registration>(it) }.getOrNull() }
        context.getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel(CHANNEL, "New documents", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "When a new document is in the inbox"
                lockscreenVisibility = NotificationCompat.VISIBILITY_PRIVATE
            },
        )
    }

    /** Asks Google Play services for an address that only the server with [serverKey] can send to. */
    fun register(context: Context, serverKey: String) {
        UnifiedPush.saveDistributor(context, context.packageName)
        UnifiedPush.register(context, vapid = serverKey)
    }

    fun registered(context: Context, new: Registration) {
        prefs(context).edit { putString(REGISTRATION, json.encodeToString(Registration.serializer(), new)) }
        registration.value = new
    }

    /** The phone was unpaired: nothing may arrive or stay visible. */
    fun clear(context: Context) {
        runCatching { UnifiedPush.unregister(context) }
        prefs(context).edit { clear() }
        registration.value = null
        state.value = PushState.Connecting
        NotificationManagerCompat.from(context).cancelAll()
    }

    fun allowed(context: Context): Boolean {
        val manager = context.getSystemService(NotificationManager::class.java)
        return manager.areNotificationsEnabled() &&
            manager.getNotificationChannel(CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE
    }

    /** True once per pairing: the first time to ask for the permission. */
    fun firstTime(context: Context): Boolean {
        val first = !prefs(context).getBoolean(ASKED, false)
        if (first) prefs(context).edit { putBoolean(ASKED, true) }
        return first
    }

    fun show(context: Context, document: NewDocument) {
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) return
        val open = Intent(context, MainActivity::class.java)
            .setAction(MainActivity.OPEN_DOCUMENT + (document.id ?: "")) // distinct, or Android reuses the last one's extras
            .putExtra(MainActivity.DOCUMENT_ID, document.id)
            .putExtra(MainActivity.DOCUMENT_TITLE, document.title)
        val title = document.title.ifBlank { "New document" }
        val text = document.problem ?: document.sender ?: "New in your inbox"
        val manager = context.getSystemService(NotificationManager::class.java)
        val now = System.currentTimeMillis()
        val notification = NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_notification)
            .setColor(context.getColor(R.color.brand))
            .setContentTitle(title)
            .setContentText(text)
            .setCategory(NotificationCompat.CATEGORY_STATUS)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            // Many pages from the scanner at once ring once, not twenty times.
            .setSilent(manager.activeNotifications.any { now - it.postTime < QUIET_MS })
            .setAutoCancel(true)
            .setContentIntent(PendingIntent.getActivity(context, 0, open, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
            // On a locked screen that hides private content: no title, no sender.
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setPublicVersion(
                NotificationCompat.Builder(context, CHANNEL).setSmallIcon(R.drawable.ic_notification)
                    .setContentTitle("New document in your inbox").build(),
            )
            .build()
        manager.notify(document.id ?: "test", 0, notification)
        arrived.tryEmit(Unit)
    }

    /** Takes back what is no longer in the inbox, as [inbox] was at the time [asOf]. */
    fun keepOnly(context: Context, inbox: Set<String>, asOf: Long) {
        val manager = context.getSystemService(NotificationManager::class.java)
        manager.activeNotifications
            .filter { it.tag != null && it.tag != "test" && it.tag !in inbox && it.postTime < asOf }
            .forEach { manager.cancel(it.tag, it.id) }
    }
}

/** Started by Google Play services' broadcast, also when the app is closed. */
class DocNestPushService : PushService() {
    override fun onNewEndpoint(endpoint: PushEndpoint, instance: String) {
        val keys = endpoint.pubKeySet ?: return
        Push.registered(this, Registration(endpoint.url, keys.pubKey, keys.auth))
    }

    override fun onMessage(message: PushMessage, instance: String) {
        // Not encrypted for this phone: not from the server.
        if (!message.decrypted || !(application as DocNestApp).session.vault.isPaired) return
        runCatching { json.decodeFromString<NewDocument>(message.content.decodeToString()) }
            .onSuccess { Push.show(this, it) }
    }

    override fun onRegistrationFailed(reason: FailedReason, instance: String) {
        Push.state.value = PushState.Failed(
            when (reason) {
                FailedReason.ACTION_REQUIRED -> "They need Google Play services, which this phone does not have."
                FailedReason.NETWORK -> "There was no internet connection. DocNest tries again when you reopen it."
                else -> "Google Play services did not answer. DocNest tries again when you reopen it."
            },
        )
    }

    override fun onUnregistered(instance: String) = Unit // reopening the app registers again
}
