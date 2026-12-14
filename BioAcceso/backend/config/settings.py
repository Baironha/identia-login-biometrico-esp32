"""
Configuración de Django para Identia (Proyecto IPM - ULEAD).

En su computadora la configuración se lee de backend/.env (copie .env.example).
En AWS las variables las inyecta Elastic Beanstalk y las contraseñas se leen de
AWS Secrets Manager (nunca se guardan en el código).
"""
import hashlib
import json
import os
from datetime import timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name, default=None):
    return os.environ.get(name, default)


def env_bool(name, default=False):
    return str(env(name, str(default))).lower() in ("1", "true", "yes", "on")


def env_list(name, default=""):
    return [v.strip() for v in env(name, default).split(",") if v.strip()]


def _load_dotenv():
    """Carga backend/.env (si existe) para no tener que escribir variables en la terminal.
    Las variables reales del sistema (las de AWS) tienen prioridad."""
    path = BASE_DIR / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()

# --------------------------------------------------------------------------
# Básicos
# --------------------------------------------------------------------------
# En tu computadora arranca en modo desarrollo automáticamente.
# En AWS (ON_AWS=1, lo define la plantilla) arranca en modo producción.
DEBUG = env_bool("DJANGO_DEBUG", not env_bool("ON_AWS", False))


def _app_secrets():
    """En AWS los secretos de la app viven en Secrets Manager (APP_SECRET_ARN),
    no en variables de entorno ni en el código."""
    arns = [env(k) for k in ("APP_SECRET_ARN", "DEVICE_SECRET_ARN", "ORIGIN_SECRET_ARN", "LEDGER_SECRET_ARN") if env(k)]
    if not arns:
        return {}
    import boto3

    client = boto3.client("secretsmanager", region_name=env("AWS_REGION", "us-east-1"))
    merged = {}
    for arn in arns:
        merged.update(json.loads(client.get_secret_value(SecretId=arn)["SecretString"]))
    return merged


_APP_SECRETS = _app_secrets()
SECRET_KEY = _APP_SECRETS.get("django_secret_key") or env("DJANGO_SECRET_KEY")
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = "dev-only-insecure-key-change-me-never-use-in-production"
    else:
        raise RuntimeError("DJANGO_SECRET_KEY es obligatoria cuando DEBUG=False")

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")


def _instance_private_ip():
    """IP privada de la instancia EC2 (IMDSv2) para que el health check del balanceador pase."""
    import urllib.request

    try:
        token = urllib.request.urlopen(urllib.request.Request(
            "http://169.254.169.254/latest/api/token", method="PUT",
            headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"}), timeout=1).read().decode()
        return urllib.request.urlopen(urllib.request.Request(
            "http://169.254.169.254/latest/meta-data/local-ipv4",
            headers={"X-aws-ec2-metadata-token": token}), timeout=1).read().decode()
    except Exception:
        return None


if env_bool("ON_AWS", False):
    _ip = _instance_private_ip()
    if _ip:
        ALLOWED_HOSTS.append(_ip)

# CloudFront agrega esta cabecera secreta; peticiones que lleguen directo al
# balanceador (saltándose CloudFront y su WAF) se rechazan.
ORIGIN_VERIFY_SECRET = _APP_SECRETS.get("origin_verify_secret") or env("ORIGIN_VERIFY_SECRET", "")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",
    "corsheaders",
    "core",
]

MIDDLEWARE = [
    "core.middleware.OriginVerifyMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.SecurityHeadersMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# --------------------------------------------------------------------------
# Base de datos: MySQL (local en su computadora y Amazon RDS for MySQL en AWS).
# Los datos de conexión locales se leen de backend/.env
# --------------------------------------------------------------------------
def _db_credentials():
    """En AWS lee usuario/contraseña de Secrets Manager; en local, de .env."""
    secret_arn = env("DB_SECRET_ARN")
    if secret_arn:
        import boto3

        client = boto3.client("secretsmanager", region_name=env("AWS_REGION", "us-east-1"))
        data = json.loads(client.get_secret_value(SecretId=secret_arn)["SecretString"])
        return data["username"], data["password"]
    return env("DB_USER", "root"), env("DB_PASSWORD", "")


if env("DB_ENGINE", "mysql") == "sqlite":  # opcional, solo para pruebas rápidas
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": env("SQLITE_NAME", BASE_DIR / "db.sqlite3")}}
else:
    _user, _password = _db_credentials()
    _options = {
        "charset": "utf8mb4",
        "init_command": "SET sql_mode='STRICT_TRANS_TABLES'",
    }
    if env("DB_SSL_CA"):  # en AWS: conexión cifrada (TLS) verificando el certificado de RDS
        _options["ssl"] = {"ca": str(BASE_DIR / env("DB_SSL_CA"))}
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.mysql",
            "NAME": env("DB_NAME", "identia"),
            "USER": _user,
            "PASSWORD": _password,
            "HOST": env("DB_HOST", "127.0.0.1"),
            "PORT": env("DB_PORT", "3306"),
            "CONN_MAX_AGE": 60,
            "OPTIONS": _options,
            "TEST": {"CHARSET": "utf8mb4", "COLLATION": "utf8mb4_unicode_ci"},
        }
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --------------------------------------------------------------------------
# Contraseñas fuertes
# --------------------------------------------------------------------------
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.ScryptPasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]

LANGUAGE_CODE = "es"
TIME_ZONE = "America/Costa_Rica"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# --------------------------------------------------------------------------
# API REST + JWT
# --------------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "core.authentication.ActiveAccountJWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": "30/min",
        "user": "300/min",
        "login": env("LOGIN_RATE", "60/min"),
        "terminal": "120/min",
        "face": "20/min",
        "biometric": "600/min",  # el navegador consulta cada 250-500 ms durante una solicitud
        "terminal_biometric": "300/min",  # el ESP32 dispara una captura cada ~0.6 s
        "register": env("REGISTER_RATE", "1000/hour"),  # registro libre; súbalo o bájelo con REGISTER_RATE
        "terminal_status": "30/min",  # el panel consulta el heartbeat cada 5 s
    },
    "DEFAULT_PAGINATION_CLASS": "core.pagination.Pagination",
    "PAGE_SIZE": 25,
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=15),
    "REFRESH_TOKEN_LIFETIME": timedelta(hours=8),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": True,
}

# --------------------------------------------------------------------------
# CORS: solo el dominio del front-end (CloudFront) puede llamar la API.
# --------------------------------------------------------------------------
CORS_ALLOWED_ORIGINS = env_list("FRONTEND_ORIGINS", "http://localhost:5173")
CSRF_TRUSTED_ORIGINS = CORS_ALLOWED_ORIGINS

# --------------------------------------------------------------------------
# Cabeceras y transporte seguro (activas fuera de DEBUG)
# --------------------------------------------------------------------------
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_REFERRER_POLICY = "same-origin"
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")  # detrás del balanceador
    SECURE_SSL_REDIRECT = env_bool("DJANGO_SSL_REDIRECT", True)
    SECURE_REDIRECT_EXEMPT = [r"^health/$"]
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

# Caché (anti-replay, bloqueo por intentos fallidos y muestras biométricas en curso).
# Vive en la base de datos para que todos los workers de gunicorn vean lo mismo
# (crear la tabla con: python manage.py createcachetable).
CACHES = {"default": {"BACKEND": "django.core.cache.backends.db.DatabaseCache", "LOCATION": "identia_cache"}}

# --------------------------------------------------------------------------
# Biometría / AWS
# --------------------------------------------------------------------------
AWS_REGION = env("AWS_REGION", "us-east-1")
MAX_IMAGE_BYTES = int(env("MAX_IMAGE_BYTES", str(2 * 1024 * 1024)))

# Llave maestra de terminales: el secreto de cada ESP32 se DERIVA de ella
# (HMAC-SHA256), así que no se guardan secretos de terminales en la base de datos.
DEVICE_MASTER_KEY = _APP_SECRETS.get("device_master_key") or env("DEVICE_MASTER_KEY", SECRET_KEY if DEBUG else None)
if not DEVICE_MASTER_KEY:
    raise RuntimeError("DEVICE_MASTER_KEY es obligatoria cuando DEBUG=False")
DEVICE_CLOCK_SKEW_SECONDS = 300

# --------------------------------------------------------------------------
# Control de efectivo
# --------------------------------------------------------------------------
CURRENCY = env("CURRENCY", "CRC")
MOVEMENT_TTL_SECONDS = 90
BUSINESS_HOURS = (6, 20)  # hora local de apertura y cierre
WEEKEND_DAYS = (5, 6)  # sábado y domingo (lunes = 0)
RISK_DUAL = int(env("RISK_DUAL", "40"))  # desde este puntaje se exige supervisor
RISK_BLOCK = int(env("RISK_BLOCK", "80"))  # desde este puntaje se rechaza y alerta

# Llave del libro inalterable (HMAC de la cadena de movimientos). En AWS viene de
# Secrets Manager; en local se deriva de SECRET_KEY.
LEDGER_KEY = _APP_SECRETS.get("ledger_key") or env("LEDGER_KEY") or hashlib.sha256(
    ("ledger:" + SECRET_KEY).encode()).hexdigest()

# Métrica de CloudWatch para movimientos de riesgo alto (opcional, solo en AWS)
CLOUDWATCH_METRICS = env_bool("CLOUDWATCH_METRICS", False)

LOGIN_MAX_FAILURES = 5
LOGIN_LOCKOUT_SECONDS = 15 * 60

# --------------------------------------------------------------------------
# Biometría del panel (registro y login "tipo huella" con el ESP32)
# El ESP32 ordena cada captura; la webcam del navegador solo responde a esas órdenes.
# Análisis con OpenCV (YuNet + SFace); solo se guardan plantillas cifradas.
# --------------------------------------------------------------------------
BIOMETRIC_MODEL_DIR = Path(env("BIOMETRIC_MODEL_DIR", BASE_DIR / "models"))
BIOMETRIC_REQUEST_SECONDS = int(env("BIOMETRIC_REQUEST_SECONDS", "300"))  # registro: 3 etapas x 8 capturas desde Wokwi
# Registro libre: la cuenta queda activa al terminar el registro facial (sin aprobación de un admin).
REGISTRATION_AUTO_APPROVE = env("REGISTRATION_AUTO_APPROVE", "1") == "1"
# Rol de las cuentas auto-registradas: "auditor" (solo lectura, recomendado) o "admin".
REGISTER_DEFAULT_ROLE = env("REGISTER_DEFAULT_ROLE", "auditor")
# False: terminal sin teclado (no se digita el código de 2 dígitos en el ESP32).
BIOMETRIC_REQUIRE_CODE = env("BIOMETRIC_REQUIRE_CODE", "0") == "1"
BIOMETRIC_CAPTURE_WAIT_SECONDS = 3  # long-poll de la orden de captura del ESP32
BIOMETRIC_CAMERA_MAX_FAILURES = 5
BIOMETRIC_CODE_MAX_ATTEMPTS = 3
# Capturas válidas por etapa. Registro: 1 por lado + 1 de frente (rápido en la demo con Wokwi).
# Para más precisión súbalo en .env (p. ej. BIOMETRIC_ENROLL_SAMPLES=3).
BIOMETRIC_SAMPLES = {
    "register": int(env("BIOMETRIC_ENROLL_SAMPLES", "1")),
    "enroll": int(env("BIOMETRIC_ENROLL_SAMPLES", "1")),
    "login": int(env("BIOMETRIC_VERIFY_SAMPLES", "1")),
    "withdraw": int(env("BIOMETRIC_VERIFY_SAMPLES", "1")),
}
# Retiros desde el panel (el rostro de quien lo pide se verifica 1:1 en la terminal)
WITHDRAW_SINGLE_LIMIT = int(env("WITHDRAW_SINGLE_LIMIT", "25000"))
WITHDRAW_DAILY_LIMIT = int(env("WITHDRAW_DAILY_LIMIT", "50000"))
BIOMETRIC_REGISTER_STEPS = ["left_profile", "right_profile", "front"]
BIOMETRIC_YAW_RANGES = {"left_profile": (-50, -20), "right_profile": (20, 50), "front": (-10, 10)}
# yaw = SIGN * FACTOR * (nariz.x - centro_ojos.x) / distancia_ojos, sobre la imagen SIN espejo.
# SIGN=-1 deja negativo el perfil izquierdo de la persona. Calibrar frente a la webcam real.
BIOMETRIC_YAW_FACTOR = float(env("BIOMETRIC_YAW_FACTOR", "90"))
BIOMETRIC_YAW_SIGN = int(env("BIOMETRIC_YAW_SIGN", "-1"))
BIOMETRIC_MATCH_THRESHOLD = float(env("BIOMETRIC_MATCH_THRESHOLD", "0.40"))  # coseno SFace (calibrar)
BIOMETRIC_AMBIGUITY_MARGIN = float(env("BIOMETRIC_AMBIGUITY_MARGIN", "0.03"))  # 1:N: dos empleados así de cerca → ambiguous
BIOMETRIC_MIN_BRIGHTNESS = float(env("BIOMETRIC_MIN_BRIGHTNESS", "60"))
BIOMETRIC_MIN_SHARPNESS = float(env("BIOMETRIC_MIN_SHARPNESS", "25"))
BIOMETRIC_MAX_FRAME_BYTES = 400 * 1024
BIOMETRIC_LOGIN_TERMINAL_ID = env("BIOMETRIC_LOGIN_TERMINAL_ID", "")
BIOMETRIC_TERMINAL_ONLINE_SECONDS = 120
# Cifrado de sobre (AES-256-GCM): en AWS la llave de datos la genera KMS; en local se envuelve
# con BIOMETRIC_MASTER_KEY (o una derivada de SECRET_KEY solo en desarrollo).
BIOMETRIC_KMS_KEY_ID = env("BIOMETRIC_KMS_KEY_ID", "")
BIOMETRIC_MASTER_KEY = _APP_SECRETS.get("biometric_master_key") or env("BIOMETRIC_MASTER_KEY") or (
    hashlib.sha256(("biometric:" + SECRET_KEY).encode()).hexdigest() if DEBUG else "")
if not BIOMETRIC_MASTER_KEY and not BIOMETRIC_KMS_KEY_ID:
    raise RuntimeError("BIOMETRIC_KMS_KEY_ID o BIOMETRIC_MASTER_KEY es obligatoria cuando DEBUG=False")
# Si KMS no responde (p. ej. venció la sesión de `aws login`), las plantillas NUEVAS se envuelven con la
# llave local para no cortar el registro. Las que ya están envueltas con KMS siguen necesitando KMS.
BIOMETRIC_KMS_FALLBACK = env_bool("BIOMETRIC_KMS_FALLBACK", True) and bool(BIOMETRIC_MASTER_KEY)
# Proyección aleatoria por persona antes de cifrar (biometría revocable).
BIOMETRIC_PROJECTION_KEY = _APP_SECRETS.get("biometric_projection_key") or env("BIOMETRIC_PROJECTION_KEY") or \
    hashlib.sha256(("projection:" + SECRET_KEY).encode()).hexdigest()
# Respaldo cifrado de las plantillas en S3 (outbox CloudSyncTask + python manage.py sync_cloud)
BIOMETRIC_BUCKET = env("BIOMETRIC_BUCKET", "")
# Subir a S3 apenas se registra un rostro (además del comando sync_cloud para reintentos)
BIOMETRIC_SYNC_ON_SAVE = env_bool("BIOMETRIC_SYNC_ON_SAVE", True)
REGISTRATION_ENABLED = env_bool("REGISTRATION_ENABLED", True)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}

ENABLE_DJANGO_ADMIN = env_bool("ENABLE_DJANGO_ADMIN", False)
SECURE_HSTS_PRELOAD = not DEBUG
