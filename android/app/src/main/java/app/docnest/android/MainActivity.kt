package app.docnest.android

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.key
import androidx.core.content.IntentCompat
import androidx.fragment.app.FragmentActivity
import app.docnest.android.ui.AppShell
import app.docnest.android.ui.DocNestTheme
import app.docnest.android.ui.LocalApi
import app.docnest.android.ui.LocalSession
import app.docnest.android.ui.LockScreen
import app.docnest.android.ui.PairScreen
import app.docnest.android.ui.parsePairLink
import java.util.UUID

class MainActivity : FragmentActivity() {
    private val session get() = (application as DocNestApp).session

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // No screenshots, no screen recording, no preview in the app switcher. (Debug builds allow
        // screenshots, so the app can be tested on an emulator.)
        if (!BuildConfig.DEBUG) window.setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)
        enableEdgeToEdge()
        if (savedInstanceState == null) handle(intent)
        setContent {
            DocNestTheme {
                CompositionLocalProvider(LocalSession provides session) {
                    when (val phase = session.phase) {
                        is Phase.Pairing -> PairScreen(phase)
                        Phase.Locked -> LockScreen()
                        is Phase.Unlocked -> key(phase.api) {
                            CompositionLocalProvider(LocalApi provides phase.api) { AppShell(phase) }
                        }
                    }
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handle(intent)
    }

    private fun handle(intent: Intent?) {
        intent?.getStringExtra(DOCUMENT_ID)?.let { id ->
            // Any app can start this activity: only a document id may become part of a request.
            if (runCatching { UUID.fromString(id) }.isSuccess) {
                session.pendingDocument = id to (intent.getStringExtra(DOCUMENT_TITLE) ?: "")
            }
            return
        }
        when (intent?.action) {
            Intent.ACTION_VIEW -> intent.dataString?.let(::parsePairLink)?.let {
                // A link never pairs by itself: the pairing screen shows the server and waits for "Pair".
                if (!session.vault.isPaired) session.pendingPair = it
            }
            Intent.ACTION_SEND -> IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java)
                ?.let { session.pendingFolder = null; session.pendingShare = listOf(it) }
            Intent.ACTION_SEND_MULTIPLE -> IntentCompat.getParcelableArrayListExtra(intent, Intent.EXTRA_STREAM, Uri::class.java)
                ?.takeIf { it.isNotEmpty() }?.let { session.pendingFolder = null; session.pendingShare = it.toList() }
        }
    }

    companion object {
        const val OPEN_DOCUMENT = "app.docnest.android.OPEN_DOCUMENT/"
        const val DOCUMENT_ID = "document_id"
        const val DOCUMENT_TITLE = "document_title"
    }
}
