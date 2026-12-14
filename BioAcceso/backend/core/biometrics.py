"""Análisis facial con OpenCV (YuNet + SFace) y plantillas cifradas.

- Cada cuadro llega en memoria, se analiza y se descarta: nunca se escribe en disco ni en la base.
- Una plantilla por etapa = centroide normalizado de los vectores válidos.
- Biometría revocable: el vector se multiplica por una matriz ortogonal aleatoria propia de cada
  enrolamiento (derivada de una llave del servidor y un nonce). El coseno no cambia, pero un vector
  filtrado no sirve en otro sistema y basta re-enrolar para invalidarlo.
- Cifrado de sobre AES-256-GCM: llave de datos de AWS KMS (producción) o envuelta con la llave
  maestra local (desarrollo). AAD = tipo_dueño|id_dueño|etapa|motor.
"""
import base64
import binascii
import hashlib
import hmac
import io
import json
import logging
import os
import secrets
import threading
from dataclasses import dataclass, field

import numpy as np
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from PIL import Image, UnidentifiedImageError

log = logging.getLogger(__name__)

ENGINE = "opencv-sface-2021dec"
MODELS = {
    "yunet": (
        "face_detection_yunet_2023mar.onnx",
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
    "sface": (
        "face_recognition_sface_2021dec.onnx",
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    ),
}
STAGES = ("left_profile", "right_profile", "front")
VECTOR_DIM = 128

MSG_OK = "OK"
MSG_NO_FACE = "No veo su rostro"
MSG_MANY = "Solo una persona"
MSG_CLOSER = "Acérquese"
MSG_FARTHER = "Aléjese un poco"
MSG_LIGHT = "Más luz"
MSG_BLUR = "Imagen movida"
MSG_REPLAY = "Imagen repetida"
MSG_INVALID = "Imagen no válida"


class BiometricUnavailable(Exception):
    """Los modelos no están descargados o no pasan la verificación SHA-256."""


class FaceValidationError(Exception):
    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason
        self.message = message


def decode_image(data) -> bytes:
    """Bytes crudos o base64 (con o sin prefijo data:image/...)."""
    if isinstance(data, str):
        if "," in data[:80]:
            data = data.split(",", 1)[1]
        try:
            data = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            raise FaceValidationError("invalid_image", "La imagen no es base64 válido")
    if not data:
        raise FaceValidationError("invalid_image", "Imagen vacía")
    if len(data) > settings.MAX_IMAGE_BYTES:
        raise FaceValidationError("invalid_image", "La imagen supera el tamaño máximo permitido")
    return data


def sanitize_image(raw: bytes) -> bytes:
    """Verifica JPEG/PNG, descarta metadatos y re-codifica. La imagen no se guarda."""
    try:
        probe = Image.open(io.BytesIO(raw))
        fmt = probe.format
        probe.verify()
        img = Image.open(io.BytesIO(raw))
        img.load()
    except (UnidentifiedImageError, OSError, SyntaxError):
        raise FaceValidationError("invalid_image", "Archivo de imagen inválido o dañado")
    if fmt not in ("JPEG", "PNG"):
        raise FaceValidationError("invalid_image", "Formato no permitido (solo JPEG o PNG)")
    if img.width < 160 or img.height < 160:
        raise FaceValidationError("low_quality", "Resolución demasiado baja (mínimo 160x160)")
    img = img.convert("RGB")
    img.thumbnail((1280, 1280))
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=90)
    return out.getvalue()


@dataclass
class FrameResult:
    valid: bool
    message: str
    yaw: float | None = None
    quality: float | None = None
    vector: np.ndarray | None = field(default=None, repr=False)
    sha256: str = ""
    code: str = ""


# --------------------------------------------------------------------------
# Modelos (descarga verificada con: python manage.py download_models)
# --------------------------------------------------------------------------
def model_path(name):
    return settings.BIOMETRIC_MODEL_DIR / MODELS[name][0]


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


_lock = threading.Lock()
_engine = {}


def _load():
    if _engine:
        return _engine["detector"], _engine["recognizer"]
    import cv2

    for name, (_, _, digest) in MODELS.items():
        path = model_path(name)
        if not path.exists():
            raise BiometricUnavailable("Faltan los modelos faciales: python manage.py download_models")
        if file_sha256(path) != digest:
            raise BiometricUnavailable(f"El modelo {path.name} no coincide con su SHA-256")
    _engine["detector"] = cv2.FaceDetectorYN.create(str(model_path("yunet")), "", (320, 320), 0.8, 0.3, 5000)
    _engine["recognizer"] = cv2.FaceRecognizerSF.create(str(model_path("sface")), "")
    return _engine["detector"], _engine["recognizer"]


# --------------------------------------------------------------------------
# Análisis de un cuadro
# --------------------------------------------------------------------------
def decode_frame(data) -> bytes:
    """base64 (con o sin prefijo data:) -> JPEG re-codificado sin metadatos."""
    raw = decode_image(data)
    if len(raw) > settings.BIOMETRIC_MAX_FRAME_BYTES:
        raise FaceValidationError("invalid_image", "La imagen supera 400 KB")
    return sanitize_image(raw)


def estimate_yaw(landmarks) -> float:
    """Con los 5 puntos de YuNet: (nariz.x - centro_ojos.x) / distancia_ojos, en grados aproximados."""
    eye_a, eye_b, nose = landmarks[0:2], landmarks[2:4], landmarks[4:6]
    center_x = (eye_a[0] + eye_b[0]) / 2
    dist = max(abs(eye_b[0] - eye_a[0]), 1.0)
    yaw = settings.BIOMETRIC_YAW_SIGN * settings.BIOMETRIC_YAW_FACTOR * (nose[0] - center_x) / dist
    return float(max(-60.0, min(60.0, yaw)))


def angle_message(stage, yaw):
    """Corrección para la persona según la etapa. Devuelve "" si el ángulo sirve."""
    lo, hi = settings.BIOMETRIC_YAW_RANGES[stage]
    if lo <= yaw <= hi:
        return ""
    if stage == "left_profile":
        return "← Gire más" if yaw > hi else "Gire menos →"
    if stage == "right_profile":
        return "Gire más →" if yaw < lo else "← Gire menos"
    return "Mire de frente"


def analyze_frame(jpeg: bytes, stage: str) -> FrameResult:
    import cv2

    digest = hashlib.sha256(jpeg).hexdigest()
    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return FrameResult(False, MSG_INVALID, sha256=digest, code="invalid_image")
    h, w = img.shape[:2]
    detector, recognizer = _load()
    with _lock:
        detector.setInputSize((w, h))
        _, faces = detector.detect(img)
    if faces is None or len(faces) == 0:
        return FrameResult(False, MSG_NO_FACE, sha256=digest, code="no_face")
    if len(faces) > 1:
        return FrameResult(False, MSG_MANY, sha256=digest, code="many_faces")
    f = faces[0]
    x, y, fw, fh = (int(v) for v in f[:4])
    if fw / w < 0.18:
        return FrameResult(False, MSG_CLOSER, sha256=digest, code="too_far")
    if fw / w > 0.60:
        return FrameResult(False, MSG_FARTHER, sha256=digest, code="too_close")

    crop = cv2.cvtColor(img[max(y, 0):y + fh, max(x, 0):x + fw], cv2.COLOR_BGR2GRAY)
    if crop.size == 0:
        return FrameResult(False, MSG_NO_FACE, sha256=digest, code="no_face")
    brightness = float(crop.mean())
    sharpness = float(cv2.Laplacian(crop, cv2.CV_64F).var())
    quality = round(min(100.0, sharpness / 4), 1)
    if brightness < settings.BIOMETRIC_MIN_BRIGHTNESS:
        return FrameResult(False, MSG_LIGHT, quality=quality, sha256=digest, code="dark")
    if sharpness < settings.BIOMETRIC_MIN_SHARPNESS:
        return FrameResult(False, MSG_BLUR, quality=quality, sha256=digest, code="blurry")

    yaw = estimate_yaw(f[4:14])
    correction = angle_message(stage, yaw)
    if correction:
        return FrameResult(False, correction, yaw=round(yaw, 1), quality=quality, sha256=digest, code="bad_angle")

    with _lock:
        aligned = recognizer.alignCrop(img, f)
        vec = recognizer.feature(aligned).astype(np.float64).flatten()
    del img, aligned
    return FrameResult(True, MSG_OK, yaw=round(yaw, 1), quality=quality, vector=normalize(vec), sha256=digest)


# --------------------------------------------------------------------------
# Plantillas y comparación
# --------------------------------------------------------------------------
def normalize(v):
    v = np.asarray(v, dtype=np.float64)
    n = np.linalg.norm(v)
    return v / n if n else v


def cosine(a, b) -> float:
    return float(np.dot(normalize(a), normalize(b)))


def build_template(vectors):
    """Centroide normalizado y dispersión media (1 - coseno al centroide)."""
    arr = np.array([normalize(v) for v in vectors])
    centroid = normalize(arr.mean(axis=0))
    dispersion = float(np.mean([1 - float(np.dot(v, centroid)) for v in arr]))
    return centroid, dispersion


def _projection(owner_type, owner_id, projection_nonce):
    seed_bytes = hmac.new(settings.BIOMETRIC_PROJECTION_KEY.encode(),
                          f"{owner_type}|{owner_id}|{projection_nonce}".encode(), hashlib.sha256).digest()
    rng = np.random.default_rng(int.from_bytes(seed_bytes, "big"))
    q, r = np.linalg.qr(rng.standard_normal((VECTOR_DIM, VECTOR_DIM)))
    return q * np.sign(np.diag(r))


def project(vector, owner_type, owner_id, projection_nonce):
    return _projection(owner_type, owner_id, projection_nonce) @ normalize(vector)


# --------------------------------------------------------------------------
# Cifrado de sobre AES-256-GCM
# --------------------------------------------------------------------------
def _local_kek():
    return hashlib.sha256(("kek:" + settings.BIOMETRIC_MASTER_KEY).encode()).digest()


class KeyServiceUnavailable(Exception):
    """AWS KMS no respondió (sin credenciales, sesión vencida o sin red)."""


def _kms():
    import boto3

    return boto3.client("kms", region_name=settings.AWS_REGION)


def _new_data_key(aad: bytes):
    if settings.BIOMETRIC_KMS_KEY_ID:
        try:
            r = _kms().generate_data_key(KeyId=settings.BIOMETRIC_KMS_KEY_ID, KeySpec="AES_256",
                                         EncryptionContext={"aad": aad.decode()})
            return r["Plaintext"], base64.b64encode(r["CiphertextBlob"]).decode(), "kms"
        except Exception as exc:  # botocore: credenciales vencidas, red, permisos
            if not settings.BIOMETRIC_KMS_FALLBACK:
                raise KeyServiceUnavailable(str(exc)) from exc
            log.warning("KMS no disponible (%s): la plantilla se envuelve con la llave local", type(exc).__name__)
    key = AESGCM.generate_key(bit_length=256)
    iv = os.urandom(12)
    wrapped = iv + AESGCM(_local_kek()).encrypt(iv, key, aad)
    return key, base64.b64encode(wrapped).decode(), "local"


def _unwrap(wrapped: str, source: str, aad: bytes) -> bytes:
    blob = base64.b64decode(wrapped)
    if source == "kms":
        try:
            return _kms().decrypt(CiphertextBlob=blob, EncryptionContext={"aad": aad.decode()})["Plaintext"]
        except Exception as exc:
            raise KeyServiceUnavailable(str(exc)) from exc
    return AESGCM(_local_kek()).decrypt(blob[:12], blob[12:], aad)


def _aad(owner_type, owner_id, stage):
    return f"{owner_type}|{owner_id}|{stage}|{ENGINE}".encode()


def seal_template(owner_type, owner_id, stage, centroid, dispersion, samples, projection_nonce):
    """Devuelve los campos cifrados listos para BiometricTemplate."""
    aad = _aad(owner_type, owner_id, stage)
    projected = project(centroid, owner_type, owner_id, projection_nonce)
    payload = json.dumps({"v": [round(float(x), 7) for x in projected]}).encode()
    key, wrapped, source = _new_data_key(aad)
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, payload, aad)
    return {
        "stage": stage, "engine": ENGINE, "ciphertext": base64.b64encode(ciphertext).decode(),
        "nonce": nonce.hex(), "wrapped_key": wrapped, "key_source": source,
        "projection_nonce": projection_nonce, "samples": samples, "dispersion": round(dispersion, 5),
    }


def open_template(template) -> np.ndarray:
    """Vector proyectado de una BiometricTemplate (solo en memoria)."""
    aad = _aad(template.owner_type, template.owner_id, template.stage)
    key = _unwrap(template.wrapped_key, template.key_source, aad)
    payload = AESGCM(key).decrypt(bytes.fromhex(template.nonce), base64.b64decode(template.ciphertext), aad)
    return np.array(json.loads(payload)["v"], dtype=np.float64)


def match_score(template, centroid) -> float:
    """Coseno entre la plantilla guardada y un centroide recién capturado (ambos proyectados)."""
    probe = project(centroid, template.owner_type, template.owner_id, template.projection_nonce)
    return cosine(open_template(template), probe)


def new_projection_nonce():
    return secrets.token_hex(16)


def template_record(template) -> bytes:
    """Lo que se respalda en S3: solo datos cifrados y metadatos, nunca el vector en claro."""
    return json.dumps({
        "owner_type": template.owner_type, "owner_id": template.owner_id, "stage": template.stage,
        "engine": template.engine, "ciphertext": template.ciphertext, "nonce": template.nonce,
        "wrapped_key": template.wrapped_key, "key_source": template.key_source,
        "projection_nonce": template.projection_nonce, "samples": template.samples,
        "dispersion": template.dispersion, "created_at": template.created_at.isoformat(),
    }).encode()


def to_terminal_text(message: str) -> str:
    """La OLED del ESP32 solo tiene ASCII: sin tildes, flechas como <- y ->, máximo 21 caracteres."""
    import unicodedata

    text = message.replace("←", "<-").replace("→", "->")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return text[:21]
