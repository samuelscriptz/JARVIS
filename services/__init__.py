"""Desktop device companion services (security, pairing, Wi-Fi/BLE transport)."""

from services.device_manager import DeviceManager, PairedDevice
from services.device_security import (
    DeviceSecurityError,
    DeviceSecurityManager,
    RateLimitExceededError,
    ReplayAttackError,
)
from services.device_transport import DeviceTransportManager, JARVIS_BLE_SERVICE_UUID

__all__ = [
    "DeviceManager",
    "PairedDevice",
    "DeviceSecurityError",
    "DeviceSecurityManager",
    "RateLimitExceededError",
    "ReplayAttackError",
    "DeviceTransportManager",
    "JARVIS_BLE_SERVICE_UUID",
]
