package com.jarvis.companion.security

import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity

/**
 * Triggers Samsung/Android native BiometricPrompt (fingerprint, face, or device PIN)
 * to authenticate the user inside the companion app. Never attempts to bypass the OS lock screen.
 */
object BiometricAuthHelper {

    fun promptUserAuthentication(
        activity: FragmentActivity,
        title: String = "J.A.R.V.I.S. Authentication",
        subtitle: String = "Verify identity to unlock companion session",
        onResult: (authenticated: Boolean, message: String) -> Unit
    ) {
        val authenticators = BiometricManager.Authenticators.BIOMETRIC_STRONG or
            BiometricManager.Authenticators.DEVICE_CREDENTIAL

        val manager = BiometricManager.from(activity)
        val canAuth = manager.canAuthenticate(authenticators)
        if (canAuth != BiometricManager.BIOMETRIC_SUCCESS) {
            onResult(false, "Biometric/device credential not configured (code=$canAuth)")
            return
        }

        val executor = ContextCompat.getMainExecutor(activity)
        val prompt = BiometricPrompt(
            activity,
            executor,
            object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    onResult(true, "Authenticated via Android BiometricPrompt")
                }

                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                    onResult(false, errString.toString())
                }

                override fun onAuthenticationFailed() {
                    onResult(false, "Biometric verification did not match")
                }
            }
        )

        val info = BiometricPrompt.PromptInfo.Builder()
            .setTitle(title)
            .setSubtitle(subtitle)
            .setAllowedAuthenticators(authenticators)
            .build()

        prompt.authenticate(info)
    }
}
