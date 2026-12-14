"""Utilidades de seguridad: secretos de terminales, firmas HMAC, libro, cifrado y auditoría."""
import base64
import hashlib
import hmac
import time

from cryptography.fernet import Fernet
from django.conf import settings
from django.core.cache import cache


# --------------------------------------------------------------------------
# Secretos de terminales (derivados, nunca almacenados)
# --------------------------------------------------------------------------
def terminal_secret(terminal) -> str:
    msg = f"{terminal.id}:{terminal.key_version}".encode()
    return hmac.new(settings.DEVICE_MASTER_KEY.encode(), msg, hashlib.sha256).hexdigest()


def canonical_string(method: str, path: str, timestamp: str, nonce: str, body: bytes) -> str:
    """Texto que firma el ESP32. Debe coincidir exactamente con el firmware.

    `path` incluye el query string (ej. /api/terminal/heartbeat/?x=1)
    para que nadie pueda cambiar el paso sin invalidar la firma.
    """
    return f"{method.upper()}\n{path}\n{timestamp}\n{nonce}\n{sha256_bytes(body or b'')}"


def sign(secret: str, method: str, path: str, timestamp: str, nonce: str, body: bytes) -> str:
    return hmac.new(secret.encode(), canonical_string(method, path, timestamp, nonce, body).encode(), hashlib.sha256).hexdigest()


class SignatureError(Exception):
    pass


def verify_terminal_signature(terminal, method, path, timestamp, nonce, body, signature):
    """Valida firma, reloj y nonce (protección contra repetición de mensajes)."""
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        raise SignatureError("timestamp inválido")
    if abs(time.time() - ts) > settings.DEVICE_CLOCK_SKEW_SECONDS:
        raise SignatureError("reloj fuera de rango")
    if not nonce or len(nonce) < 8 or len(nonce) > 64:
        raise SignatureError("nonce inválido")
    expected = sign(terminal_secret(terminal), method, path, timestamp, nonce, body)
    if not hmac.compare_digest(expected, (signature or "").lower()):
        raise SignatureError("firma inválida")
    nonce_key = f"nonce:{terminal.id}:{nonce}"
    if not cache.add(nonce_key, 1, timeout=settings.DEVICE_CLOCK_SKEW_SECONDS * 2):
        raise SignatureError("nonce repetido (posible ataque de repetición)")


# --------------------------------------------------------------------------
# Hashes para el libro inalterable
# --------------------------------------------------------------------------
def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ledger_hash(canonical: str) -> str:
    """HMAC-SHA256 con la llave del libro: sin la llave no se puede recalcular la cadena."""
    return hmac.new(settings.LEDGER_KEY.encode(), canonical.encode(), hashlib.sha256).hexdigest()


# --------------------------------------------------------------------------
# Cifrado simétrico para secretos pequeños (ej. semilla TOTP)
# --------------------------------------------------------------------------
def _fernet() -> Fernet:
    key = hashlib.sha256(("mfa:" + settings.SECRET_KEY).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(text: str) -> str:
    return _fernet().encrypt(text.encode()).decode()


def decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()


# --------------------------------------------------------------------------
# Auditoría
# --------------------------------------------------------------------------
def client_ip(request):
    fwd = request.META.get("HTTP_X_FORWARDED_FOR")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def audit(request, action, target="", **details):
    from .models import AuditLog

    user = getattr(request, "user", None) if request else None
    is_auth = bool(user and user.is_authenticated)
    from django.contrib.auth import get_user_model

    is_db_user = is_auth and isinstance(user, get_user_model())  # las terminales no son usuarios de BD
    AuditLog.objects.create(
        actor=user if is_db_user else None,
        actor_label=(user.get_username() if is_auth else details.pop("actor_label", "sistema")),
        action=action,
        target=str(target)[:200],
        ip=client_ip(request) if request else None,
        user_agent=(request.META.get("HTTP_USER_AGENT", "")[:200] if request else ""),
        details=details,
    )


# --------------------------------------------------------------------------
# Bloqueo por intentos fallidos de inicio de sesión
# --------------------------------------------------------------------------
def _lock_key(username, ip):
    return f"loginfail:{username.lower()}:{ip}"


def is_locked(username, ip):
    return cache.get(_lock_key(username, ip), 0) >= settings.LOGIN_MAX_FAILURES


def register_failure(username, ip):
    key = _lock_key(username, ip)
    if cache.add(key, 1, timeout=settings.LOGIN_LOCKOUT_SECONDS):
        return 1
    return cache.incr(key)


def clear_failures(username, ip):
    cache.delete(_lock_key(username, ip))
