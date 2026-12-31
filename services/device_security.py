"""Desktop-side cryptographic pairing, Windows DPAPI storage, challenge-response,
replay protection, and rate limiting for the J.A.R.V.I.S. Android Companion."""

from __future__ import annotations

import base64
from collections import deque
import ctypes
from ctypes import wintypes
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import threading
import time
from typing import Any, Optional

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

import config


class DeviceSecurityError(Exception):
    """Base error for device authentication and security checks."""


class ReplayAttackError(DeviceSecurityError):
    """Raised when a challenge nonce is reused or timestamp is outside allowed skew."""


class RateLimitExceededError(DeviceSecurityError):
    """Raised when a client exceeds pairing or auth attempt limits."""


# ── Windows DPAPI Secret Protection ────────────────────────────

class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def dpapi_protect(raw_bytes: bytes) -> bytes:
    """Encrypt bytes at rest using Windows DPAPI (CurrentUser scope)."""
    if os.name != "nt":
        # Non-Windows fallback prefix (base64 envelope; only used in non-Windows dev environments)
        return b"PLAIN:" + base64.b64encode(raw_bytes)

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_buf = (ctypes.c_ubyte * len(raw_bytes)).from_buffer_copy(raw_bytes)
    in_blob = _DATA_BLOB(len(raw_bytes), in_buf)
    out_blob = _DATA_BLOB()

    if not crypt32.CryptProtectData(
        ctypes.byref(in_blob), "JARVIS-DeviceKey", None, None, None, 0, ctypes.byref(out_blob)
    ):
        raise DeviceSecurityError("Windows DPAPI CryptProtectData failed.")

    try:
        return b"DPAPI:" + ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def dpapi_unprotect(protected_bytes: bytes) -> bytes:
    """Decrypt Windows DPAPI-protected bytes."""
    if protected_bytes.startswith(b"PLAIN:"):
        return base64.b64decode(protected_bytes[6:])
    if not protected_bytes.startswith(b"DPAPI:"):
        raise DeviceSecurityError("Invalid protected secret envelope.")
    if os.name != "nt":
        raise DeviceSecurityError("DPAPI blob cannot be decrypted on non-Windows host.")

    cipher = protected_bytes[6:]
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_buf = (ctypes.c_ubyte * len(cipher)).from_buffer_copy(cipher)
    in_blob = _DATA_BLOB(len(cipher), in_buf)
    out_blob = _DATA_BLOB()

    if not crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)
    ):
        raise DeviceSecurityError("Windows DPAPI CryptUnprotectData failed.")

    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


# ── Sliding-Window Rate Limiter ────────────────────────────────

class SlidingWindowRateLimiter:
    """Limits authentication/pairing attempts per key within a sliding window."""

    def __init__(self, max_attempts: int = 10, window_sec: float = 60.0) -> None:
        self.max_attempts = max_attempts
        self.window_sec = window_sec
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def check(self, key: str) -> None:
        now = time.time()
        with self._lock:
            q = self._buckets.setdefault(key, deque())
            while q and (now - q[0]) > self.window_sec:
                q.popleft()
            if len(q) >= self.max_attempts:
                raise RateLimitExceededError(
                    f"Too many authentication attempts for '{key}'. Try again later."
                )
            q.append(now)


# ── Auth Audit Logging ─────────────────────────────────────────

def log_auth_event(event_type: str, device_id: str, success: bool, detail: str = "") -> None:
    """Append a structured device authentication event (never logs secrets)."""
    try:
        log_path = config.WORKSPACE_DIR / "device_auth_audit.jsonl"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event": event_type,
            "device_id": device_id,
            "success": bool(success),
            "detail": detail[:250],
        }
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


# ── Desktop ECDSA Identity & Challenge-Response Engine ─────────

class DeviceSecurityManager:
    """Handles desktop keypair (DPAPI), pairing sessions, and replay-safe ECDSA verification."""

    CHALLENGE_TTL_SEC = 60.0
    PAIRING_TTL_SEC = 300.0
    MAX_CLOCK_SKEW_SEC = 60.0

    def __init__(self, storage_dir: Optional[Path] = None) -> None:
        self.storage_dir = storage_dir or (config.WORKSPACE_DIR / "devices")
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self._identity_path = self.storage_dir / "desktop_identity.dpapi"
        self._session_secret_path = self.storage_dir / "session_secret.dpapi"
        self._lock = threading.RLock()
        self._private_key = self._load_or_create_identity()
        self._session_secret = self._load_or_create_session_secret()
        self._pairing_sessions: dict[str, dict[str, Any]] = {}
        self._active_challenges: dict[str, dict[str, Any]] = {}
        self._used_nonces: dict[str, float] = {}
        self.rate_limiter = SlidingWindowRateLimiter(max_attempts=12, window_sec=60.0)

    def _load_or_create_identity(self) -> ec.EllipticCurvePrivateKey:
        if self._identity_path.exists():
            try:
                pem_bytes = dpapi_unprotect(self._identity_path.read_bytes())
                key = serialization.load_pem_private_key(pem_bytes, password=None)
                if isinstance(key, ec.EllipticCurvePrivateKey):
                    return key
            except Exception:
                pass

        key = ec.generate_private_key(ec.SECP256R1())
        pem_bytes = key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        self._identity_path.write_bytes(dpapi_protect(pem_bytes))
        return key

    def _load_or_create_session_secret(self) -> bytes:
        if self._session_secret_path.exists():
            try:
                raw = dpapi_unprotect(self._session_secret_path.read_bytes())
                if len(raw) >= 32:
                    return raw
            except Exception:
                pass
        secret = secrets.token_bytes(32)
        self._session_secret_path.write_bytes(dpapi_protect(secret))
        return secret

    def issue_session_token(self, device_id: str, ttl_sec: float = 86400.0) -> str:
        """Issue an HMAC-SHA256 signed bearer token bound to a paired device_id."""
        exp = int(time.time() + ttl_sec)
        nonce = secrets.token_hex(8)
        payload = f"{device_id}.{exp}.{nonce}"
        sig = hmac.new(self._session_secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def verify_session_token(self, token: str) -> str:
        """Verify HMAC signature and expiry; returns device_id or raises DeviceSecurityError."""
        parts = (token or "").strip().split(".")
        if len(parts) != 4:
            raise DeviceSecurityError("Malformed session token.")
        device_id, exp_str, nonce, sig = parts
        try:
            exp = int(exp_str)
        except ValueError as exc:
            raise DeviceSecurityError("Invalid session token expiry.") from exc
        if time.time() > exp:
            raise DeviceSecurityError("Session token expired.")

        payload = f"{device_id}.{exp_str}.{nonce}"
        expected = hmac.new(self._session_secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, sig):
            raise DeviceSecurityError("Invalid session token signature.")
        return device_id

    @property
    def desktop_public_key_pem(self) -> str:
        return (
            self._private_key.public_key()
            .public_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            .decode("utf-8")
        )

    @property
    def desktop_fingerprint(self) -> str:
        raw = self.desktop_public_key_pem.encode("utf-8")
        return hashlib.sha256(raw).hexdigest()[:16]

    def create_pairing_session(self, device_name_hint: str = "") -> dict[str, Any]:
        """Generate a one-time pairing token and 6-digit numeric code (5-minute TTL)."""
        self.rate_limiter.check("pair:initiate")
        token = secrets.token_urlsafe(24)
        code = f"{secrets.randbelow(1_000_000):06d}"
        expires_at = time.time() + self.PAIRING_TTL_SEC

        with self._lock:
            # Purge expired pairing sessions
            now = time.time()
            self._pairing_sessions = {
                k: v for k, v in self._pairing_sessions.items() if v["expires_at"] > now and not v["used"]
            }
            self._pairing_sessions[token] = {
                "pairing_token": token,
                "pairing_code": code,
                "device_name_hint": device_name_hint,
                "expires_at": expires_at,
                "used": False,
            }

        return {
            "pairing_token": token,
            "pairing_code": code,
            "expires_at": expires_at,
            "desktop_fingerprint": self.desktop_fingerprint,
            "desktop_public_key_pem": self.desktop_public_key_pem,
        }

    def consume_pairing_session(self, pairing_token: str, pairing_code: str, client_key: str = "pair") -> bool:
        """Validate and atomically consume a one-time pairing session."""
        self.rate_limiter.check(f"pair:{client_key}")
        with self._lock:
            sess = self._pairing_sessions.get(pairing_token)
            if not sess:
                log_auth_event("pair_complete", client_key, False, "Unknown pairing token")
                raise DeviceSecurityError("Invalid or expired pairing token.")
            if sess["used"]:
                log_auth_event("pair_complete", client_key, False, "Pairing token already used")
                raise DeviceSecurityError("Pairing token has already been used.")
            if time.time() > sess["expires_at"]:
                self._pairing_sessions.pop(pairing_token, None)
                log_auth_event("pair_complete", client_key, False, "Pairing token expired")
                raise DeviceSecurityError("Pairing session expired.")
            if not secrets.compare_digest(str(sess["pairing_code"]), str(pairing_code).strip()):
                log_auth_event("pair_complete", client_key, False, "Incorrect pairing code")
                raise DeviceSecurityError("Invalid pairing code.")
            sess["used"] = True
            return True

    @staticmethod
    def validate_public_key_pem(pem_str: str) -> ec.EllipticCurvePublicKey:
        """Parse and validate an ECDSA public key PEM from Android Keystore."""
        try:
            pub = serialization.load_pem_public_key(pem_str.encode("utf-8"))
        except Exception as exc:
            raise DeviceSecurityError(f"Invalid device public key PEM: {exc}") from exc
        if not isinstance(pub, ec.EllipticCurvePublicKey):
            raise DeviceSecurityError("Device public key must be an EC (P-256) key.")
        return pub

    def issue_challenge(self, device_id: str) -> dict[str, Any]:
        """Create a single-use cryptographic challenge nonce + timestamp for a paired device."""
        nonce = secrets.token_urlsafe(32)
        ts = time.time()
        with self._lock:
            self._prune_nonces(ts)
            self._active_challenges[nonce] = {
                "device_id": device_id,
                "issued_at": ts,
                "expires_at": ts + self.CHALLENGE_TTL_SEC,
            }
        return {"nonce": nonce, "timestamp": ts, "expires_in": self.CHALLENGE_TTL_SEC}

    def verify_signed_challenge(
        self,
        device_id: str,
        public_key_pem: str,
        nonce: str,
        timestamp: float,
        signature_b64: str,
    ) -> bool:
        """Verify ECDSA-SHA256 signature over '<device_id>:<nonce>:<int_timestamp>' with replay protection."""
        self.rate_limiter.check(f"auth:{device_id}")
        now = time.time()

        if abs(now - float(timestamp)) > self.MAX_CLOCK_SKEW_SEC:
            log_auth_event("challenge_verify", device_id, False, "Timestamp outside allowed skew")
            raise ReplayAttackError("Challenge timestamp outside allowed clock skew window.")

        nonce_key = f"{device_id}:{nonce}"
        with self._lock:
            self._prune_nonces(now)
            if nonce_key in self._used_nonces:
                log_auth_event("challenge_verify", device_id, False, "Nonce replay detected")
                raise ReplayAttackError("Replay attack detected: nonce already used.")

            pending = self._active_challenges.get(nonce)
            if not pending or pending["device_id"] != device_id:
                log_auth_event("challenge_verify", device_id, False, "Unknown or mismatched challenge nonce")
                raise DeviceSecurityError("Unknown or mismatched challenge nonce.")
            if now > pending["expires_at"]:
                self._active_challenges.pop(nonce, None)
                log_auth_event("challenge_verify", device_id, False, "Challenge expired")
                raise ReplayAttackError("Challenge expired.")

            self._active_challenges.pop(nonce, None)
            self._used_nonces[nonce_key] = now + (self.CHALLENGE_TTL_SEC * 2)

        pub = self.validate_public_key_pem(public_key_pem)
        payload = f"{device_id}:{nonce}:{int(timestamp)}".encode("utf-8")
        try:
            sig_bytes = base64.b64decode(signature_b64)
            pub.verify(sig_bytes, payload, ec.ECDSA(hashes.SHA256()))
        except (InvalidSignature, Exception) as exc:
            log_auth_event("challenge_verify", device_id, False, f"Invalid signature: {exc}")
            raise DeviceSecurityError("Challenge signature verification failed.") from exc

        log_auth_event("challenge_verify", device_id, True, "Authenticated via ECDSA-SHA256")
        return True

    def _prune_nonces(self, now: float) -> None:
        self._used_nonces = {k: exp for k, exp in self._used_nonces.items() if exp > now}
        self._active_challenges = {k: v for k, v in self._active_challenges.items() if v["expires_at"] > now}


def detect_network_urls(port: int = 8899) -> dict[str, Any]:
    """Detect Tailscale (100.64.0.0/10) and LAN IPv4 addresses for companion connectivity."""
    scheme = "https" if getattr(config, "TLS_ENABLED", False) else "http"
    tailscale_ip = ""
    lan_ip = ""

    # 1. Try Tailscale CLI if installed
    try:
        res = subprocess.run(
            ["tailscale", "ip", "-4"],
            capture_output=True,
            text=True,
            timeout=1.5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                cand = line.strip()
                if cand:
                    tailscale_ip = cand
                    break
    except Exception:
        pass

    # 2. Inspect local interface addresses for CGNAT 100.64.0.0/10 (Tailscale)
    if not tailscale_ip:
        try:
            cgnat = ipaddress.ip_network("100.64.0.0/10")
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                ip_str = info[4][0]
                if ipaddress.ip_address(ip_str) in cgnat:
                    tailscale_ip = ip_str
                    break
        except Exception:
            pass

    # 3. Detect primary LAN IPv4 via non-sending UDP probe
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.5)
        sock.connect(("8.8.8.8", 80))
        cand_lan = sock.getsockname()[0]
        sock.close()
        if cand_lan and not cand_lan.startswith("127."):
            lan_ip = cand_lan
    except Exception:
        pass

    tailscale_url = f"{scheme}://{tailscale_ip}:{port}" if tailscale_ip else ""
    lan_url = f"{scheme}://{lan_ip}:{port}" if lan_ip else ""
    local_url = f"{scheme}://127.0.0.1:{port}"
    preferred_url = tailscale_url or lan_url or local_url

    fallback_urls = [u for u in (tailscale_url, lan_url, local_url) if u]
    return {
        "scheme": scheme,
        "tailscale_ip": tailscale_ip,
        "lan_ip": lan_ip,
        "tailscale_url": tailscale_url,
        "lan_url": lan_url,
        "preferred_url": preferred_url,
        "fallback_urls": fallback_urls,
        "tailscale_active": bool(tailscale_ip),
    }


def ensure_tls_certificate(storage_dir: Optional[Path] = None) -> tuple[str, str, str]:
    """Generate or load a self-signed SAN TLS cert/key pair for local HTTPS/WSS.

    Returns (cert_path, key_path, sha256_fingerprint).
    """
    target_dir = storage_dir or (config.WORKSPACE_DIR / "devices")
    target_dir.mkdir(parents=True, exist_ok=True)
    cert_path = target_dir / "server.crt"
    key_path = target_dir / "server.key"

    if cert_path.exists() and key_path.exists():
        cert_obj = x509.load_pem_x509_certificate(cert_path.read_bytes())
        fp = cert_obj.fingerprint(hashes.SHA256()).hex()
        return str(cert_path), str(key_path), fp

    priv = ec.generate_private_key(ec.SECP256R1())
    net = detect_network_urls(port=getattr(config, "API_PORT", 8899))
    san_ips = [ipaddress.ip_address("127.0.0.1")]
    for raw_ip in (net.get("tailscale_ip"), net.get("lan_ip")):
        if raw_ip:
            try:
                san_ips.append(ipaddress.ip_address(raw_ip))
            except ValueError:
                pass

    now = datetime.now(timezone.utc)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "jarvis.local")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(priv.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName("localhost")] + [x509.IPAddress(ip) for ip in san_ips]
            ),
            critical=False,
        )
        .sign(priv, hashes.SHA256())
    )

    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        priv.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    fp = cert.fingerprint(hashes.SHA256()).hex()
    return str(cert_path), str(key_path), fp
