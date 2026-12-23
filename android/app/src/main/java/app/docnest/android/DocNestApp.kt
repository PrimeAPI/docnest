package app.docnest.android

import android.app.Application
import android.net.Uri
import android.os.SystemClock
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.ProcessLifecycleOwner
import app.docnest.android.api.Api
import app.docnest.android.api.parseServer
import app.docnest.android.push.Push
import app.docnest.android.security.Vault
import app.docnest.android.share.MemoryFiles
import app.docnest.android.ui.Thumbnails

class DocNestApp : Application() {
    lateinit var session: Session
        private set

    override fun onCreate() {
        super.onCreate()
        session = Session(Vault(this), onSignedOut = { Push.clear(this) })
        Push.start(this)
        ProcessLifecycleOwner.get().lifecycle.addObserver(object : DefaultLifecycleObserver {
            override fun onStop(owner: LifecycleOwner) = session.wentToBackground()
            override fun onStart(owner: LifecycleOwner) = session.cameToForeground()
        })
    }
}

/** A pairing link from the web app's QR code: docnest://pair?server=…&code=… */
data class PairLink(val server: String, val code: String)

sealed interface Phase {
    data class Pairing(val message: String? = null) : Phase
    data object Locked : Phase
    data class Unlocked(val api: Api, val username: String, val deviceName: String, val server: String) : Phase
}

class Session(val vault: Vault, private val onSignedOut: () -> Unit) {
    var phase: Phase by mutableStateOf(if (vault.isPaired) Phase.Locked else Phase.Pairing())
        private set

    /** Files shared to DocNest from another app, waiting to be uploaded (kept through unlocking). */
    var pendingShare: List<Uri> by mutableStateOf(emptyList())
    /** The folder files picked in the folders tab go to (id and path). */
    var pendingFolder: Pair<Int, String>? = null
    /** The document of a tapped notification, opened after unlocking (id and title). */
    var pendingDocument: Pair<String, String>? by mutableStateOf(null)
    var pendingPair: PairLink? by mutableStateOf(null)

    private var backgroundSince = 0L

    fun unlocked(token: String) {
        val server = parseServer(vault.server ?: "", BuildConfig.DEBUG) ?: return signedOut(null)
        phase = Phase.Unlocked(Api(server, token), vault.username ?: "", vault.deviceName ?: "", server.toString())
    }

    /** Forget the token (it stays sealed in the Keystore) and everything shown. */
    fun lock() {
        if (phase is Phase.Unlocked) phase = Phase.Locked
        wipeMemory()
    }

    /** The server no longer accepts this phone, or the user unpaired it. */
    fun signedOut(message: String?) {
        vault.clear()
        pendingDocument = null
        onSignedOut()
        wipeMemory()
        phase = Phase.Pairing(message)
    }

    fun wentToBackground() {
        backgroundSince = SystemClock.elapsedRealtime()
    }

    fun cameToForeground() {
        // A short grace period lets the share sheet, the print dialog or a quick app switch return unlocked.
        if (backgroundSince != 0L && SystemClock.elapsedRealtime() - backgroundSince > LOCK_AFTER_MS) lock()
        backgroundSince = 0L
    }

    private fun wipeMemory() {
        MemoryFiles.clear()
        Thumbnails.clear()
    }

    companion object {
        const val LOCK_AFTER_MS = 60_000L
    }
}
