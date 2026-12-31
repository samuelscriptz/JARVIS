package com.jarvis.companion.security

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.Signature
import java.security.spec.ECGenParameterSpec

/**
 * Manages the phone's ECDSA P-256 identity key inside AndroidKeyStore.
 * Private key material never leaves the secure hardware/keystore boundary.
 */
class KeystoreCryptoManager(private val alias: String = "jarvis_companion_ec_identity") {

    private val keyStore: KeyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

    fun ensureKeyPair() {
        if (keyStore.containsAlias(alias)) return

        val spec = KeyGenParameterSpec.Builder(
            alias,
            KeyProperties.PURPOSE_SIGN or KeyProperties.PURPOSE_VERIFY
        )
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
            .build()

        val kpg = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore")
        kpg.initialize(spec)
        kpg.generateKeyPair()
    }

    fun getPublicKeyPem(): String {
        ensureKeyPair()
        val cert = keyStore.getCertificate(alias)
        val encoded = Base64.encodeToString(cert.publicKey.encoded, Base64.NO_WRAP)
        val lines = encoded.chunked(64).joinToString("\n")
        return "-----BEGIN PUBLIC KEY-----\n$lines\n-----END PUBLIC KEY-----\n"
    }

    fun signChallenge(deviceId: String, nonce: String, timestampSec: Long): String {
        ensureKeyPair()
        val entry = keyStore.getEntry(alias, null) as KeyStore.PrivateKeyEntry
        val payload = "$deviceId:$nonce:$timestampSec".toByteArray(Charsets.UTF_8)

        val sig = Signature.getInstance("SHA256withECDSA").apply {
            initSign(entry.privateKey)
            update(payload)
        }.sign()

        return Base64.encodeToString(sig, Base64.NO_WRAP)
    }
}
