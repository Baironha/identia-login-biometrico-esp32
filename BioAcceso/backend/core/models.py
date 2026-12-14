"""Modelos de Identia — control de efectivo con verificación facial.

No se guardan fotos. El rostro de cada empleado y de cada cuenta del panel es una
plantilla por etapa (frente y perfiles), cifrada con AES-256-GCM y proyectada con
una matriz aleatoria por persona (revocable). Los cuadros de la webcam se analizan
en memoria y se descartan.

El dinero siempre se maneja con DecimalField (nunca float).
"""
import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class Employee(models.Model):
    """Persona enrolada con su rostro que puede retirar o aprobar efectivo."""

    class Role(models.TextChoices):
        CASHIER = "cashier", "Cajero"
        SUPERVISOR = "supervisor", "Supervisor"
        MANAGER = "manager", "Gerente"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    full_name = models.CharField("nombre completo", max_length=120)
    document_id = models.CharField("identificación", max_length=40, unique=True)
    role = models.CharField("rol", max_length=12, choices=Role.choices, default=Role.CASHIER)
    can_withdraw = models.BooleanField("puede retirar", default=True)
    can_approve = models.BooleanField("puede aprobar", default=False)
    daily_limit = models.DecimalField("límite diario", max_digits=12, decimal_places=2, default=50000)
    single_limit = models.DecimalField("límite por retiro", max_digits=12, decimal_places=2, default=25000)
    is_active = models.BooleanField("activo", default=True)
    # Consentimiento informado (Ley 8968 de Costa Rica: datos sensibles)
    consent_accepted = models.BooleanField("consentimiento biométrico", default=False)
    consent_at = models.DateTimeField(null=True, blank=True)
    enrolled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["full_name"]

    def __str__(self):
        return self.full_name

    @property
    def is_enrolled(self):
        return self.biometric_templates.count() >= 3

    @property
    def first_name(self):
        return self.full_name.split(" ")[0]


class CashBox(models.Model):
    """Caja chica o gaveta de efectivo de una sucursal."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField("nombre", max_length=80)
    branch = models.CharField("sucursal", max_length=120, blank=True)
    currency = models.CharField("moneda", max_length=3, default="CRC")
    balance = models.DecimalField("saldo", max_digits=14, decimal_places=2, default=0)
    max_balance = models.DecimalField("saldo máximo", max_digits=14, decimal_places=2, default=500000)
    dual_threshold = models.DecimalField("umbral de doble autorización", max_digits=12, decimal_places=2, default=30000)
    is_active = models.BooleanField("activa", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.CheckConstraint(condition=Q(balance__gte=0), name="cashbox_balance_no_negativo")]

    def __str__(self):
        return self.name


class Terminal(models.Model):
    """ESP32 instalado junto a una caja.

    El secreto de la terminal NO se almacena: se deriva con
    HMAC-SHA256(DEVICE_MASTER_KEY, "<id>:<key_version>"). Para revocarlo basta
    con subir key_version (rotación) o desactivar la terminal.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField("nombre", max_length=80)
    cash_box = models.ForeignKey(CashBox, on_delete=models.PROTECT, related_name="terminals")
    is_active = models.BooleanField(default=True)
    key_version = models.PositiveIntegerField(default=1)
    last_seen = models.DateTimeField(null=True, blank=True)
    last_ip = models.GenericIPAddressField(null=True, blank=True)
    last_rssi = models.IntegerField(null=True, blank=True)
    last_temperature = models.FloatField(null=True, blank=True)
    firmware = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def is_online(self):
        return bool(self.last_seen and (timezone.now() - self.last_seen).total_seconds() < 120)


class CashMovement(models.Model):
    """Retiro, reposición o ajuste de una caja. Los aprobados quedan sellados en el libro."""

    class Kind(models.TextChoices):
        WITHDRAWAL = "withdrawal", "Retiro"
        REPLENISHMENT = "replenishment", "Reposición"
        ADJUSTMENT = "adjustment", "Ajuste por arqueo"

    class Direction(models.TextChoices):
        OUT = "out", "Salida"
        IN = "in", "Entrada"

    class Status(models.TextChoices):
        PENDING_REQUESTER = "pending_requester", "Esperando rostro del solicitante"
        PENDING_APPROVER = "pending_approver", "Esperando supervisor"
        APPROVED = "approved", "Aprobado"
        REJECTED = "rejected", "Rechazado"
        EXPIRED = "expired", "Expirado"
        CANCELLED = "cancelled", "Cancelado"

    class Category(models.TextChoices):
        SUPPLIERS = "suppliers", "Pago a proveedores"
        PETTY = "petty", "Gastos menores"
        CHANGE = "change", "Cambio / sencillo"
        ADVANCE = "advance", "Adelanto salarial"
        OTHER = "other", "Otro"

    class Reason(models.TextChoices):
        OK = "ok", "Autorizado"
        NO_MATCH = "no_match", "Rostro no reconocido"
        NO_FACE = "no_face", "No se detectó un rostro"
        MULTIPLE_FACES = "multiple_faces", "Más de un rostro"
        LOW_QUALITY = "low_quality", "Imagen de baja calidad"
        INVALID_IMAGE = "invalid_image", "Imagen inválida"
        INACTIVE = "inactive", "Empleado inactivo"
        NOT_ALLOWED = "not_allowed", "Sin permiso para retirar"
        SINGLE_LIMIT = "single_limit", "Excede el límite por retiro"
        DAILY_LIMIT = "daily_limit", "Excede su límite diario"
        INSUFFICIENT = "insufficient", "Saldo insuficiente en caja"
        SAME_PERSON = "same_person", "El supervisor no puede ser el mismo solicitante"
        NOT_APPROVER = "not_approver", "La persona no puede aprobar"
        HIGH_RISK = "high_risk", "Bloqueado por riesgo alto"
        AMBIGUOUS = "ambiguous", "Varias coincidencias"
        CAMERA = "camera_unavailable", "Cámara no disponible"
        TIMEOUT = "timeout", "Tiempo agotado"
        CANCELLED = "cancelled", "Cancelado por el cajero"

    PENDING = (Status.PENDING_REQUESTER, Status.PENDING_APPROVER)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    cash_box = models.ForeignKey(CashBox, on_delete=models.PROTECT, related_name="movements")
    terminal = models.ForeignKey(Terminal, null=True, blank=True, on_delete=models.SET_NULL, related_name="movements")
    kind = models.CharField(max_length=15, choices=Kind.choices, default=Kind.WITHDRAWAL)
    direction = models.CharField(max_length=3, choices=Direction.choices, default=Direction.OUT)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    category = models.CharField(max_length=12, choices=Category.choices, default=Category.PETTY)
    note = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING_REQUESTER, db_index=True)
    reason = models.CharField(max_length=20, choices=Reason.choices, blank=True)
    challenge = models.CharField(max_length=60, blank=True)
    requester = models.ForeignKey(
        Employee, null=True, blank=True, on_delete=models.SET_NULL, related_name="requested_movements"
    )
    approver = models.ForeignKey(
        Employee, null=True, blank=True, on_delete=models.SET_NULL, related_name="approved_movements"
    )
    requires_dual = models.BooleanField(default=False)
    risk_score = models.PositiveSmallIntegerField(default=0)
    risk_flags = models.JSONField(default=list, blank=True)
    face_stages = models.JSONField(default=dict, blank=True)  # {"requester": ["front", ...], "approver": [...]}
    balance_before = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    balance_after = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    created_by_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    # Libro inalterable
    sequence = models.PositiveBigIntegerField(null=True, blank=True, unique=True)
    prev_hash = models.CharField(max_length=64, blank=True)
    hash = models.CharField(max_length=64, blank=True, db_index=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    expires_at = models.DateTimeField()
    decided_at = models.DateTimeField(null=True, blank=True)
    latency_ms = models.PositiveIntegerField(null=True, blank=True)
    capture_source = models.CharField(max_length=20, blank=True)  # esp32cam | wokwi_sim | panel

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name="movement_amount_positivo")]
        indexes = [
            models.Index(fields=["cash_box", "created_at"]),
            models.Index(fields=["requester", "created_at"]),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} {self.amount} ({self.get_status_display()})"

    @property
    def is_pending(self):
        return self.status in self.PENDING

    def expire_if_needed(self):
        if self.is_pending and timezone.now() >= self.expires_at:
            self.status = self.Status.EXPIRED
            self.reason = self.Reason.TIMEOUT
            self.decided_at = timezone.now()
            self.save(update_fields=["status", "reason", "decided_at"])
        return self


class FaceVerification(models.Model):
    """Cada rostro validado dentro de un movimiento o arqueo (evidencia y análisis)."""

    class Step(models.TextChoices):
        REQUESTER = "requester", "Solicitante"
        APPROVER = "approver", "Supervisor"
        COUNT = "count", "Arqueo"

    id = models.BigAutoField(primary_key=True)
    movement = models.ForeignKey(
        CashMovement, null=True, blank=True, on_delete=models.CASCADE, related_name="verifications"
    )
    cash_count = models.ForeignKey(
        "CashCount", null=True, blank=True, on_delete=models.CASCADE, related_name="verifications"
    )
    step = models.CharField(max_length=10, choices=Step.choices)
    employee = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="+")  # retiros pedidos desde el panel
    matched = models.BooleanField(default=False)
    similarity = models.FloatField(null=True, blank=True)
    quality = models.FloatField(null=True, blank=True)
    reason = models.CharField(max_length=20, blank=True)  # mismos códigos que CashMovement.Reason
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]


class CashCount(models.Model):
    """Arqueo: conteo físico del efectivo comparado con el saldo del sistema."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    cash_box = models.ForeignKey(CashBox, on_delete=models.PROTECT, related_name="counts")
    expected = models.DecimalField(max_digits=14, decimal_places=2)
    counted = models.DecimalField(max_digits=14, decimal_places=2)
    difference = models.DecimalField(max_digits=14, decimal_places=2)  # counted - expected (negativo = faltante)
    counted_by = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    registered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    note = models.CharField(max_length=200, blank=True)
    adjustment = models.OneToOneField(
        CashMovement, null=True, blank=True, on_delete=models.SET_NULL, related_name="cash_count"
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]


class CountSession(models.Model):
    """Arqueo guiado por capturas: el ESP32 (o la página de la caja) pide el rostro del supervisor."""

    class Status(models.TextChoices):
        CAPTURING = "capturing", "Capturando"
        DONE = "done", "Registrado"
        REJECTED = "rejected", "Rechazado"
        EXPIRED = "expired", "Vencido"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    terminal = models.ForeignKey(Terminal, on_delete=models.CASCADE, related_name="count_sessions")
    cash_box = models.ForeignKey(CashBox, on_delete=models.PROTECT, related_name="count_sessions")
    counted = models.DecimalField(max_digits=14, decimal_places=2)
    note = models.CharField(max_length=200, blank=True)
    stages = models.JSONField(default=list)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.CAPTURING, db_index=True)
    reason = models.CharField(max_length=40, blank=True)
    similarity = models.JSONField(default=dict, blank=True)
    count = models.ForeignKey(CashCount, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    def expire_if_needed(self):
        if self.status == self.Status.CAPTURING and timezone.now() >= self.expires_at:
            self.status, self.reason = self.Status.EXPIRED, "timeout"
            self.save(update_fields=["status", "reason"])
        return self


class AuditLog(models.Model):
    """Bitácora inmutable de acciones administrativas y de seguridad."""

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    actor_label = models.CharField(max_length=150, blank=True)
    action = models.CharField(max_length=60, db_index=True)
    target = models.CharField(max_length=200, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=200, blank=True)
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValueError("La bitácora de auditoría no se puede modificar")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("La bitácora de auditoría no se puede borrar")


class UserMFA(models.Model):
    """Segundo factor TOTP (Google Authenticator / Authy) para administradores."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="mfa")
    secret = models.CharField(max_length=255)  # semilla TOTP cifrada (Fernet)
    enabled = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)


# ==========================================================================
# Cuentas registradas desde el login y biometría del panel
# ==========================================================================
class UserProfile(models.Model):
    """Estado de una cuenta creada desde "Regístrese". Las cuentas sin perfil (creadas por
    comando o por un administrador) se consideran activas."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pendiente de aprobación"
        ACTIVE = "active", "Activa"
        REJECTED = "rejected", "Rechazada"
        SUSPENDED = "suspended", "Suspendida"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    full_name = models.CharField("nombre completo", max_length=120)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    registered_via = models.CharField(max_length=20, default="terminal")
    consent_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.full_name} ({self.get_status_display()})"


def account_status(user) -> str:
    profile = getattr(user, "profile", None) if user else None
    try:
        return profile.status if profile else UserProfile.Status.ACTIVE
    except UserProfile.DoesNotExist:
        return UserProfile.Status.ACTIVE


class BiometricLoginRequest(models.Model):
    """Solicitud que el panel le hace a la terminal: login, registro, re-enrolamiento o autorizar un retiro."""

    class Purpose(models.TextChoices):
        LOGIN = "login", "Inicio de sesión"
        REGISTER = "register", "Registro"
        ENROLL = "enroll", "Registrar rostro"
        WITHDRAW = "withdraw", "Autorizar retiro"

    class Status(models.TextChoices):
        WAITING_TERMINAL = "waiting_terminal", "Esperando la terminal"
        CONFIRMED = "confirmed", "Código confirmado"
        CAPTURING = "capturing", "Capturando"
        APPROVED = "approved", "Aprobada"
        REGISTERED_PENDING = "registered_pending", "Registrada, pendiente de aprobación"
        REJECTED = "rejected", "Rechazada"
        EXPIRED = "expired", "Vencida"
        COMPLETED = "completed", "Sesión entregada"

    ACTIVE = (Status.WAITING_TERMINAL, Status.CONFIRMED, Status.CAPTURING)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    purpose = models.CharField(max_length=10, choices=Purpose.choices)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE,
                             related_name="biometric_requests")
    employee = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.CASCADE,
                                 related_name="biometric_requests")
    email = models.EmailField()
    terminal = models.ForeignKey(Terminal, on_delete=models.PROTECT, related_name="biometric_requests")
    # Retiro pedido desde el panel: se ejecuta solo si el rostro de quien lo pidió coincide (1:1).
    movement = models.ForeignKey("CashMovement", null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="biometric_requests")
    code_hash = models.CharField(max_length=64)  # SHA-256 del código de 2 dígitos
    code_attempts = models.PositiveSmallIntegerField(default=0)
    poll_token_hash = models.CharField(max_length=64)
    steps = models.JSONField(default=list)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.WAITING_TERMINAL, db_index=True)
    reason = models.CharField(max_length=40, blank=True)
    similarity = models.JSONField(default=dict, blank=True)
    pending_data = models.JSONField(default=dict, blank=True)  # registro: nombre, correo y contraseña YA hasheada
    ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    terminal_seen_at = models.DateTimeField(null=True, blank=True)  # el ESP32 ya recibió la solicitud en next/
    decided_at = models.DateTimeField(null=True, blank=True)  # aprobada, rechazada o vencida (análisis de tiempos)

    class Meta:
        ordering = ["created_at"]

    @property
    def is_active(self):
        return self.status in self.ACTIVE

    def expire_if_needed(self):
        if self.is_active and timezone.now() >= self.expires_at:
            self.status, self.reason = self.Status.EXPIRED, "timeout"
            self.decided_at = timezone.now()
            if self.purpose == self.Purpose.REGISTER:
                self.pending_data = {"full_name": self.pending_data.get("full_name", "")}
            self.save(update_fields=["status", "reason", "pending_data", "decided_at"])
            if self.movement_id:
                self.movement.expire_if_needed()
        return self


class CaptureOrder(models.Model):
    """Orden de disparo emitida por el ESP32 (firmada). El navegador solo puede subir un
    cuadro si responde a una orden abierta, de un solo uso, que vence a los pocos segundos."""

    class Status(models.TextChoices):
        WAITING_FRAME = "waiting_frame", "Esperando cuadro"
        PROCESSING = "processing", "Analizando"
        DONE = "done", "Lista"
        EXPIRED = "expired", "Vencida"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    terminal = models.ForeignKey(Terminal, on_delete=models.CASCADE, related_name="capture_orders")
    biometric_request = models.ForeignKey(BiometricLoginRequest, null=True, blank=True, on_delete=models.CASCADE,
                                          related_name="capture_orders")
    movement = models.ForeignKey(CashMovement, null=True, blank=True, on_delete=models.CASCADE,
                                 related_name="capture_orders")
    count_session = models.ForeignKey("CountSession", null=True, blank=True, on_delete=models.CASCADE,
                                      related_name="capture_orders")
    step = models.CharField(max_length=10, blank=True)  # requester | approver (caja)
    stage = models.CharField(max_length=15)
    seq = models.PositiveSmallIntegerField()
    status = models.CharField(max_length=15, choices=Status.choices, default=Status.WAITING_FRAME, db_index=True)
    result = models.JSONField(default=dict, blank=True)
    frame_sha256 = models.CharField(max_length=64, blank=True)  # solo el hash, nunca la imagen
    terminal_rtt_ms = models.PositiveIntegerField(null=True, blank=True)  # latencia que midió el ESP32
    created_at = models.DateTimeField(auto_now_add=True)
    answered_at = models.DateTimeField(null=True, blank=True)  # el cuadro llegó y se analizó
    expires_at = models.DateTimeField()

    class Meta:
        ordering = ["created_at"]


class BiometricTemplate(models.Model):
    """Plantilla facial de una etapa (frente, perfil izquierdo o derecho), cifrada.

    `ciphertext` = AES-256-GCM del vector ya proyectado; la llave de datos va envuelta
    (`wrapped_key`) con AWS KMS o con la llave maestra local. AAD = dueño|etapa|motor.
    """

    class Stage(models.TextChoices):
        FRONT = "front", "Frente"
        LEFT = "left_profile", "Perfil izquierdo"
        RIGHT = "right_profile", "Perfil derecho"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE,
                             related_name="biometric_templates")
    employee = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.CASCADE,
                                 related_name="biometric_templates")
    stage = models.CharField(max_length=15, choices=Stage.choices)
    engine = models.CharField(max_length=40)
    ciphertext = models.TextField()
    nonce = models.CharField(max_length=32)
    wrapped_key = models.TextField()
    key_source = models.CharField(max_length=10)  # kms | local
    projection_nonce = models.CharField(max_length=32)
    samples = models.PositiveSmallIntegerField()
    dispersion = models.FloatField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "stage"], name="plantilla_usuario_etapa"),
            models.UniqueConstraint(fields=["employee", "stage"], name="plantilla_empleado_etapa"),
            models.CheckConstraint(condition=Q(user__isnull=False) | Q(employee__isnull=False), name="plantilla_con_dueno"),
        ]

    @property
    def owner_type(self):
        return "user" if self.user_id else "employee"

    @property
    def owner_id(self):
        return str(self.user_id or self.employee_id)

    @property
    def object_key(self):
        return f"plantillas/{self.owner_type}/{self.owner_id}/{self.stage}.json"


class CloudSyncTask(models.Model):
    """Patrón outbox: respaldo de plantillas cifradas en S3. Si la nube falla, nada se pierde."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pendiente"
        DONE = "done", "Sincronizado"
        FAILED = "failed", "Falló"

    class Action(models.TextChoices):
        UPSERT = "upsert", "Subir"
        DELETE = "delete", "Borrar"

    template = models.ForeignKey(BiometricTemplate, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="sync_tasks")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="+")
    object_key = models.CharField(max_length=200)
    action = models.CharField(max_length=10, choices=Action.choices, default=Action.UPSERT)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=300, blank=True)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)
    done_at = models.DateTimeField(null=True, blank=True)


class TerminalTelemetry(models.Model):
    """Lo que reporta el ESP32 en cada heartbeat: señal WiFi, temperatura, memoria y latencia."""

    id = models.BigAutoField(primary_key=True)
    terminal = models.ForeignKey(Terminal, on_delete=models.CASCADE, related_name="telemetry")
    rssi = models.IntegerField(null=True, blank=True)
    temperature = models.FloatField(null=True, blank=True)
    free_heap = models.PositiveIntegerField(null=True, blank=True)
    uptime_s = models.PositiveIntegerField(null=True, blank=True)
    rtt_ms = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [models.Index(fields=["terminal", "created_at"])]
