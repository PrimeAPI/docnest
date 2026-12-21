package app.docnest.android.security

import android.app.KeyguardManager
import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.security.keystore.StrongBoxUnavailableException
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Keeps the phone's DocNest token, encrypted with a key in the Android Keystore (hardware-backed,
 * StrongBox where available). The key can only be used right after the user unlocked it with
 * their fingerprint/face or screen lock, for one operation each time — so the token is never
 * readable from storage, and only lives in memory while the app is unlocked.
 */
class Vault(context: Context) {
    private val prefs = context.getSharedPreferences("vault", Context.MODE_PRIVATE)
    private val keyguard = context.getSystemService(KeyguardManager::class.java)

    val isPaired: Boolean get() = prefs.contains(TOKEN) && keyStore().containsAlias(ALIAS)
    val server: String? get() = prefs.getString(SERVER, null)
    val username: String? get() = prefs.getString(USER, null)
    val deviceName: String? get() = prefs.getString(DEVICE, null)

    /** A screen lock (PIN, pattern, password) is required, or the Keystore cannot protect the token. */
    val deviceSecure: Boolean get() = keyguard.isDeviceSecure

    /** A cipher to encrypt a new token with, once the user has authenticated (BiometricPrompt). */
    fun encryptCipher(): Cipher {
        keyStore().deleteEntry(ALIAS) // a fresh key for every pairing
        return Cipher.getInstance(TRANSFORMATION).apply { init(Cipher.ENCRYPT_MODE, newKey()) }
    }

    /** A cipher to decrypt the stored token. Throws KeyPermanentlyInvalidatedException if the screen lock changed. */
    fun decryptCipher(): Cipher {
        val key = keyStore().getKey(ALIAS, null) as SecretKey
        val iv = Base64.decode(prefs.getString(IV, null), Base64.NO_WRAP)
        return Cipher.getInstance(TRANSFORMATION).apply { init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(128, iv)) }
    }

    fun store(authenticated: Cipher, server: String, token: String, username: String, deviceName: String) {
        val sealed = authenticated.doFinal(token.toByteArray())
        prefs.edit()
            .putString(SERVER, server)
            .putString(USER, username)
            .putString(DEVICE, deviceName)
            .putString(IV, Base64.encodeToString(authenticated.iv, Base64.NO_WRAP))
            .putString(TOKEN, Base64.encodeToString(sealed, Base64.NO_WRAP))
            .commit()
    }

    fun read(authenticated: Cipher): String =
        authenticated.doFinal(Base64.decode(prefs.getString(TOKEN, null), Base64.NO_WRAP)).decodeToString()

    fun clear() {
        prefs.edit().clear().commit()
        runCatching { keyStore().deleteEntry(ALIAS) }
    }

    private fun keyStore() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

    private fun newKey(): SecretKey {
        fun generate(strongBox: Boolean): SecretKey {
            val spec = KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .setUserAuthenticationRequired(true)
                // 0 = every use needs a fresh authentication bound to that very operation
                .setUserAuthenticationParameters(
                    0,
                    KeyProperties.AUTH_BIOMETRIC_STRONG or KeyProperties.AUTH_DEVICE_CREDENTIAL,
                )
                .setInvalidatedByBiometricEnrollment(true)
                .setIsStrongBoxBacked(strongBox)
                .build()
            return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
                .apply { init(spec) }
                .generateKey()
        }
        return try {
            generate(strongBox = true)
        } catch (_: StrongBoxUnavailableException) {
            generate(strongBox = false)
        }
    }

    private companion object {
        const val ALIAS = "docnest-token"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val TOKEN = "token"
        const val IV = "iv"
        const val SERVER = "server"
        const val USER = "user"
        const val DEVICE = "device"
    }
}
