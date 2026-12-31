package com.jarvis.companion.ble

import android.annotation.SuppressLint
import android.bluetooth.BluetoothManager
import android.bluetooth.le.AdvertiseCallback
import android.bluetooth.le.AdvertiseData
import android.bluetooth.le.AdvertiseSettings
import android.bluetooth.le.BluetoothLeAdvertiser
import android.content.Context
import android.os.ParcelUuid
import java.util.UUID

/**
 * Handles BLE advertising for proximity/discovery hints alongside the desktop BleakScanner.
 * Security Note: BLE discovery never grants authorization; all commands require ECDSA-signed Wi-Fi auth.
 */
class BleCompanionManager(private val context: Context) {

    companion object {
        val SERVICE_UUID: UUID = UUID.fromString("7a520001-8c3b-4d4a-9b1f-4a7e8f1c0001")
    }

    private var advertiser: BluetoothLeAdvertiser? = null
    private var callback: AdvertiseCallback? = null

    @SuppressLint("MissingPermission")
    fun startAdvertising(onState: (String) -> Unit) {
        val btManager = context.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager
        val adapter = btManager?.adapter ?: run {
            onState("Bluetooth adapter unavailable")
            return
        }
        if (!adapter.isEnabled) {
            onState("Bluetooth is disabled")
            return
        }

        advertiser = adapter.bluetoothLeAdvertiser ?: run {
            onState("BLE peripheral advertising unsupported on this device")
            return
        }

        val settings = AdvertiseSettings.Builder()
            .setAdvertiseMode(AdvertiseSettings.ADVERTISE_MODE_LOW_POWER)
            .setConnectable(false)
            .setTimeout(0)
            .build()

        val data = AdvertiseData.Builder()
            .setIncludeDeviceName(true)
            .addServiceUuid(ParcelUuid(SERVICE_UUID))
            .build()

        val cb = object : AdvertiseCallback() {
            override fun onStartSuccess(settingsInEffect: AdvertiseSettings?) {
                onState("BLE proximity beacon active")
            }

            override fun onStartFailure(errorCode: Int) {
                onState("BLE advertising error code=$errorCode")
            }
        }
        callback = cb
        advertiser?.startAdvertising(settings, data, cb)
    }

    @SuppressLint("MissingPermission")
    fun stopAdvertising() {
        val cb = callback ?: return
        advertiser?.stopAdvertising(cb)
        callback = null
    }
}
