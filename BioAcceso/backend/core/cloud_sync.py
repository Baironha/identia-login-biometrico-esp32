"""Respaldo de plantillas cifradas en S3 (patrón outbox con reintentos)."""
import logging
import threading
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from . import biometrics
from .models import CloudSyncTask

MAX_ATTEMPTS = 5
log = logging.getLogger(__name__)


def _s3():
    import boto3

    return boto3.client("s3", region_name=settings.AWS_REGION)


def run_pending(limit=50, client=None):
    """Procesa tareas vencidas. Devuelve (hechas, fallidas). Sin bucket configurado no hace nada."""
    if not settings.BIOMETRIC_BUCKET:
        return 0, 0
    s3 = client or _s3()
    done = failed = 0
    tasks = CloudSyncTask.objects.select_related("template").filter(
        status=CloudSyncTask.Status.PENDING, next_attempt_at__lte=timezone.now()).order_by("created_at")[:limit]
    for task in tasks:
        try:
            if task.action == CloudSyncTask.Action.DELETE:
                s3.delete_object(Bucket=settings.BIOMETRIC_BUCKET, Key=task.object_key)
            elif task.template is None:  # la plantilla se borró antes de subirla
                pass
            else:
                extra = {"ServerSideEncryption": "aws:kms"}
                if settings.BIOMETRIC_KMS_KEY_ID:
                    extra["SSEKMSKeyId"] = settings.BIOMETRIC_KMS_KEY_ID
                s3.put_object(Bucket=settings.BIOMETRIC_BUCKET, Key=task.object_key,
                              Body=biometrics.template_record(task.template), ContentType="application/json", **extra)
            task.status, task.done_at, task.last_error = CloudSyncTask.Status.DONE, timezone.now(), ""
            done += 1
        except Exception as exc:  # noqa: BLE001 — cualquier error de red/AWS se reintenta
            task.attempts += 1
            task.last_error = str(exc)[:300]
            if task.attempts >= MAX_ATTEMPTS:
                task.status = CloudSyncTask.Status.FAILED
                failed += 1
            else:
                task.next_attempt_at = timezone.now() + timedelta(minutes=2 ** task.attempts)
        task.save()
    return done, failed


def sync_soon():
    """Sube a S3 en segundo plano en cuanto se confirma la transacción (registro/enrolamiento).

    Si AWS no responde, las tareas quedan pendientes y `python manage.py sync_cloud` las reintenta.
    """
    if not (settings.BIOMETRIC_BUCKET and settings.BIOMETRIC_SYNC_ON_SAVE):
        return
    from django.db import connection, transaction

    def worker():
        try:
            done, failed = run_pending()
            log.info("Respaldo S3: %s subidas, %s fallidas", done, failed)
        except Exception:  # noqa: BLE001
            log.exception("Respaldo S3 falló; queda pendiente para sync_cloud")
        finally:
            connection.close()

    transaction.on_commit(lambda: threading.Thread(target=worker, daemon=True).start())
