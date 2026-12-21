package app.docnest.android.ui

import android.net.Uri
import android.os.Build
import android.security.keystore.KeyPermanentlyInvalidatedException
import androidx.biometric.BiometricManager.Authenticators.BIOMETRIC_STRONG
import androidx.biometric.BiometricManager.Authenticators.DEVICE_CREDENTIAL
import androidx.biometric.BiometricPrompt
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Fingerprint
import androidx.compose.material.icons.outlined.Lock
import androidx.compose.material.icons.outlined.QrCodeScanner
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity
import app.docnest.android.BuildConfig
import app.docnest.android.PairLink
import app.docnest.android.Phase
import app.docnest.android.api.Api
import app.docnest.android.api.PairResult
import app.docnest.android.api.parseServer
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning
import kotlinx.coroutines.launch
import javax.crypto.Cipher

/** Asks for fingerprint/face or the screen lock, and hands back the cipher it unlocked for one use. */
fun authenticate(
    activity: FragmentActivity,
    cipher: Cipher,
    title: String,
    onSuccess: (Cipher) -> Unit,
    onError: (String?) -> Unit,
) {
    val prompt = BiometricPrompt(
        activity,
        ContextCompat.getMainExecutor(activity),
        object : BiometricPrompt.AuthenticationCallback() {
            override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                result.cryptoObject?.cipher?.let(onSuccess) ?: onError("Authentication failed.")
            }

            override fun onAuthenticationError(code: Int, message: CharSequence) {
                val cancelled = code == BiometricPrompt.ERROR_USER_CANCELED || code == BiometricPrompt.ERROR_CANCELED ||
                    code == BiometricPrompt.ERROR_NEGATIVE_BUTTON
                onError(if (cancelled) null else message.toString())
            }
        },
    )
    val info = BiometricPrompt.PromptInfo.Builder()
        .setTitle(title)
        .setAllowedAuthenticators(BIOMETRIC_STRONG or DEVICE_CREDENTIAL)
        .setConfirmationRequired(false)
        .build()
    prompt.authenticate(info, BiometricPrompt.CryptoObject(cipher))
}

/** "docnest://pair?server=…&code=…" from the QR code; null for anything else. */
fun parsePairLink(text: String): PairLink? {
    val uri = runCatching { Uri.parse(text.trim()) }.getOrNull() ?: return null
    if (uri.scheme != "docnest" || uri.host != "pair") return null
    val server = uri.getQueryParameter("server") ?: return null
    val code = uri.getQueryParameter("code") ?: return null
    return PairLink(server, code)
}

private fun deviceName(): String {
    val maker = Build.MANUFACTURER.replaceFirstChar { it.uppercase() }
    return if (Build.MODEL.startsWith(maker, ignoreCase = true)) Build.MODEL else "$maker ${Build.MODEL}"
}

@Composable
fun PairScreen(phase: Phase.Pairing) {
    val session = LocalSession.current
    val activity = LocalContext.current as FragmentActivity
    val scope = rememberCoroutineScope()
    val link = session.pendingPair
    var server by remember { mutableStateOf(link?.server ?: session.vault.server ?: "") }
    var code by remember { mutableStateOf(link?.code ?: "") }
    var manual by remember { mutableStateOf(link != null) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(phase.message) }
    // Paired on the server, not yet sealed with the screen lock
    var paired by remember { mutableStateOf<Pair<String, PairResult>?>(null) }

    LaunchedEffect(link) {
        if (link != null) {
            server = link.server; code = link.code; manual = true; error = null
            session.pendingPair = null
        }
    }

    fun seal(url: String, result: PairResult) {
        val cipher = try {
            session.vault.encryptCipher()
        } catch (e: Exception) {
            error = "Could not create a protected key on this phone: ${e.message}"
            return
        }
        authenticate(
            activity, cipher, "Protect DocNest",
            onSuccess = {
                session.vault.store(it, url, result.token, result.me.username, result.me.deviceName)
                session.unlocked(result.token)
            },
            onError = { msg -> error = msg ?: "DocNest needs your screen lock to keep the pairing safe." },
        )
    }

    fun submit() {
        val url = parseServer(server, BuildConfig.DEBUG)
        if (url == null) {
            error = "Enter your DocNest address, e.g. docnest.example.com (https only)."
            return
        }
        busy = true
        error = null
        scope.launch {
            runCatching { Api(url, null).pair(code, deviceName()) }
                .onSuccess { paired = url.toString() to it; seal(url.toString(), it) }
                .onFailure { error = it.userMessage() }
            busy = false
        }
    }

    fun scan() {
        val options = GmsBarcodeScannerOptions.Builder().setBarcodeFormats(Barcode.FORMAT_QR_CODE).build()
        GmsBarcodeScanning.getClient(activity, options).startScan()
            .addOnSuccessListener { barcode ->
                val found = barcode.rawValue?.let(::parsePairLink)
                if (found == null) {
                    error = "This is not a DocNest pairing code. Open Settings → Phones → Pair a phone in the web app."
                } else {
                    server = found.server; code = found.code; manual = true; error = null
                }
            }
            .addOnFailureListener {
                manual = true
                error = "The QR scanner is not available on this phone. Type the address and code instead."
            }
    }

    Column(
        Modifier.fillMaxSize().safeDrawingPadding().imePadding().verticalScroll(rememberScrollState()).padding(24.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Spacer(Modifier.height(32.dp))
        Logo()
        Spacer(Modifier.height(20.dp))
        Text("DocNest", style = MaterialTheme.typography.headlineMedium, fontWeight = FontWeight.SemiBold)
        Spacer(Modifier.height(8.dp))
        Text(
            "Pair this phone with your DocNest to file new documents, see your todos and find anything on the go.",
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            textAlign = TextAlign.Center,
        )
        Spacer(Modifier.height(28.dp))

        if (!session.vault.deviceSecure) {
            Notice(
                "Set a screen lock first",
                "DocNest protects its access with your phone's screen lock (PIN, pattern or password, and fingerprint if you like). " +
                    "Set one in the phone's settings, then come back.",
            )
            return@Column
        }

        val pending = paired
        if (pending != null) {
            Notice("Almost done", "Confirm with your fingerprint or screen lock to finish pairing.")
            Spacer(Modifier.height(16.dp))
            Button(onClick = { seal(pending.first, pending.second) }, Modifier.fillMaxWidth()) {
                Icon(Icons.Outlined.Fingerprint, null); Spacer(Modifier.padding(4.dp)); Text("Confirm")
            }
            error?.let { ErrorText(it) }
            return@Column
        }

        Card(
            colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Step(1, "On your computer, open DocNest → Settings → Phones.")
                Step(2, "Click “Pair a phone”.")
                Step(3, "Scan the QR code shown there.")
            }
        }
        Spacer(Modifier.height(20.dp))
        Button(onClick = ::scan, Modifier.fillMaxWidth().height(52.dp), enabled = !busy) {
            Icon(Icons.Outlined.QrCodeScanner, null); Spacer(Modifier.padding(4.dp)); Text("Scan QR code")
        }
        if (!manual) {
            TextButton(onClick = { manual = true }) { Text("Enter the code instead") }
        } else {
            Spacer(Modifier.height(16.dp))
            OutlinedTextField(
                value = server,
                onValueChange = { server = it },
                label = { Text("DocNest address") },
                placeholder = { Text("docnest.example.com") },
                singleLine = true,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Next),
                modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(8.dp))
            OutlinedTextField(
                value = code,
                onValueChange = { code = it.uppercase().take(12) },
                label = { Text("Pairing code") },
                placeholder = { Text("ABCDE-FGHJK") },
                singleLine = true,
                textStyle = MaterialTheme.typography.bodyLarge.copy(fontFamily = FontFamily.Monospace),
                keyboardOptions = KeyboardOptions(
                    capitalization = KeyboardCapitalization.Characters, autoCorrectEnabled = false, imeAction = ImeAction.Done,
                ),
                keyboardActions = KeyboardActions(onDone = { submit() }),
                modifier = Modifier.fillMaxWidth(),
            )
            parseServer(server, BuildConfig.DEBUG)?.let {
                Text(
                    "This phone will be paired with ${it.host}. Only continue if that is your DocNest.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
                )
            }
            Spacer(Modifier.height(16.dp))
            Button(
                onClick = ::submit,
                enabled = !busy && server.isNotBlank() && code.count { it.isLetterOrDigit() } >= 10,
                modifier = Modifier.fillMaxWidth().height(48.dp),
            ) {
                if (busy) CircularProgressIndicator(Modifier.height(20.dp)) else Text("Pair")
            }
        }
        error?.let { ErrorText(it) }
    }
}

@Composable
fun LockScreen() {
    val session = LocalSession.current
    val activity = LocalContext.current as FragmentActivity
    var error by remember { mutableStateOf<String?>(null) }

    fun unlock() {
        error = null
        val cipher = try {
            session.vault.decryptCipher()
        } catch (_: KeyPermanentlyInvalidatedException) {
            session.signedOut("Your screen lock or fingerprints changed, so this phone has to be paired again.")
            return
        } catch (e: Exception) {
            session.signedOut("The pairing on this phone could not be read (${e.javaClass.simpleName}). Pair it again.")
            return
        }
        authenticate(
            activity, cipher, "Unlock DocNest",
            onSuccess = { c ->
                runCatching { session.vault.read(c) }
                    .onSuccess { session.unlocked(it) }
                    .onFailure { error = "Could not unlock. Try again." }
            },
            onError = { error = it },
        )
    }
    LaunchedEffect(Unit) { unlock() }

    Column(
        Modifier.fillMaxSize().safeDrawingPadding().padding(32.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Logo()
        Spacer(Modifier.height(24.dp))
        Text("DocNest is locked", style = MaterialTheme.typography.titleLarge)
        session.vault.server?.let {
            Spacer(Modifier.height(4.dp))
            Text(Uri.parse(it).host ?: it, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Spacer(Modifier.height(32.dp))
        Button(onClick = ::unlock, Modifier.height(52.dp)) {
            Icon(Icons.Outlined.Lock, null); Spacer(Modifier.padding(4.dp)); Text("Unlock")
        }
        error?.let { ErrorText(it) }
    }
}

@Composable
private fun Step(n: Int, text: String) {
    Text("$n.  $text", style = MaterialTheme.typography.bodyMedium)
}

@Composable
private fun Notice(title: String, body: String) {
    Card(
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.primaryContainer),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(Modifier.padding(16.dp)) {
            Text(title, style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.onPrimaryContainer)
            Spacer(Modifier.height(4.dp))
            Text(body, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onPrimaryContainer)
        }
    }
}

@Composable
fun ErrorText(text: String) {
    Text(
        text,
        color = MaterialTheme.colorScheme.error,
        style = MaterialTheme.typography.bodyMedium,
        textAlign = TextAlign.Center,
        modifier = Modifier.fillMaxWidth().padding(top = 16.dp),
    )
}
