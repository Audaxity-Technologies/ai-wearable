package com.audaxity.phoneactions

import android.app.Activity
import android.content.Context
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricManager.Authenticators.BIOMETRIC_STRONG
import android.hardware.biometrics.BiometricPrompt
import android.os.Build
import android.os.CancellationSignal
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.security.keystore.KeyProperties
import android.util.Base64
import androidx.annotation.RequiresApi
import expo.modules.kotlin.Promise
import expo.modules.kotlin.exception.CodedException
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec

/**
 * The privacy lock's fingerprint.
 *
 * Not "the phone said yes", which a changed app could make up. The phone's
 * secure hardware holds a key that it uses only right after a fingerprint;
 * the server sends a question, the key signs it, and the server checks the
 * signature. The key cannot leave the phone and never passes through here.
 *
 * Android 11 and later. Below that the PIN does the job.
 */
internal object Fingerprint {
  private const val KEY = "audaxity.lock"
  private const val STORE = "AndroidKeyStore"

  private class Refused(code: String, message: String) : CodedException(code, message, null)

  /** "ready", "none" (no finger set up on the phone) or "unavailable". */
  fun state(context: Context): String {
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return "unavailable"
    val manager = context.getSystemService(BiometricManager::class.java) ?: return "unavailable"
    return when (manager.canAuthenticate(BIOMETRIC_STRONG)) {
      BiometricManager.BIOMETRIC_SUCCESS -> "ready"
      BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED -> "none"
      else -> "unavailable"
    }
  }

  private fun store() = KeyStore.getInstance(STORE).apply { load(null) }

  fun hasKey(): Boolean = try { store().containsAlias(KEY) } catch (_: Exception) { false }

  fun forget() {
    try { store().deleteEntry(KEY) } catch (_: Exception) {}
  }

  /** A new key, replacing any old one. Returns its public half (DER, base64). */
  @RequiresApi(Build.VERSION_CODES.R)
  fun makeKey(): String {
    val spec = KeyGenParameterSpec.Builder(KEY, KeyProperties.PURPOSE_SIGN)
      .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
      .setDigests(KeyProperties.DIGEST_SHA256)
      .setUserAuthenticationRequired(true)
      // 0: every single use needs its own fingerprint.
      .setUserAuthenticationParameters(0, KeyProperties.AUTH_BIOMETRIC_STRONG)
      // Somebody who adds their own finger to the phone does not get in.
      .setInvalidatedByBiometricEnrollment(true)
      .build()
    val pair = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, STORE)
      .apply { initialize(spec) }
      .generateKeyPair()
    return Base64.encodeToString(pair.public.encoded, Base64.NO_WRAP)
  }

  /** Asks for the finger, and gives back the signed challenge. */
  @RequiresApi(Build.VERSION_CODES.R)
  fun sign(activity: Activity, challenge: String, title: String, promise: Promise) {
    val signature = try {
      val key = store().getKey(KEY, null) as? PrivateKey
        ?: return promise.reject(Refused("changed", "Set the fingerprint up again."))
      Signature.getInstance("SHA256withECDSA").apply { initSign(key) }
    } catch (_: KeyPermanentlyInvalidatedException) {
      forget()
      return promise.reject(Refused("changed", "The fingerprints on this phone have changed."))
    } catch (error: Exception) {
      return promise.reject(Refused("failed", error.message ?: "The key could not be used."))
    }
    val callback = object : BiometricPrompt.AuthenticationCallback() {
      override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
        try {
          val ready = requireNotNull(result.cryptoObject?.signature)
          ready.update(challenge.toByteArray(Charsets.UTF_8))
          promise.resolve(Base64.encodeToString(ready.sign(), Base64.NO_WRAP))
        } catch (error: Exception) {
          promise.reject(Refused("failed", error.message ?: "The key could not be used."))
        }
      }

      override fun onAuthenticationError(code: Int, text: CharSequence) {
        val kind = when (code) {
          BiometricPrompt.BIOMETRIC_ERROR_LOCKOUT,
          BiometricPrompt.BIOMETRIC_ERROR_LOCKOUT_PERMANENT -> "blocked"
          else -> "cancelled"
        }
        promise.reject(Refused(kind, text.toString()))
      }
      // One wrong finger is not an ending: Android asks again by itself.
    }
    BiometricPrompt.Builder(activity)
      .setTitle(title)
      .setAllowedAuthenticators(BIOMETRIC_STRONG)
      .setConfirmationRequired(false)
      .setNegativeButton("Use PIN", activity.mainExecutor) { _, _ ->
        promise.reject(Refused("cancelled", "Use your PIN."))
      }
      .build()
      .authenticate(
        BiometricPrompt.CryptoObject(signature), CancellationSignal(), activity.mainExecutor, callback,
      )
  }
}
