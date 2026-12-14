"""Pruebas automáticas: python manage.py test core"""
import base64
import csv
import hashlib
import io
import json
import os
import tempfile
import threading
import time
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest import mock

import numpy as np
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.utils import timezone
from PIL import Image, ImageDraw
from rest_framework.test import APIClient

from . import biometric_flow as flow
from . import biometrics, cash_capture, ledger, risk, services
from .models import AuditLog, BiometricTemplate, CashBox, CashMovement, CountSession, Employee, Terminal
from .security import sign, terminal_secret

PWD = "Clave-Segura-2026!"
ADMIN_EMAIL = "admin@identia.test"
AUDITOR_EMAIL = "auditor@identia.test"

TEST_SETTINGS = dict(
    BUSINESS_HOURS=(0, 24), WEEKEND_DAYS=(), CLOUDWATCH_METRICS=False,
)


def make_image(seed=0, fmt="JPEG", size=320):
    """Imagen sintética distinta para cada 'persona' (sirve con el motor local)."""
    img = Image.new("RGB", (size, size), (120, 120, 120))
    d = ImageDraw.Draw(img)
    for i in range(8):
        x = (seed * 37 + i * 53) % size
        d.rectangle([x, (i * 40) % size, x + 60, (i * 40) % size + 30], fill=((seed * 80) % 255, i * 30, 200 - i * 20))
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return base64.b64encode(buf.getvalue()).decode()


def raw_image(seed):
    return base64.b64decode(make_image(seed))


def person_vector(seed):
    return biometrics.normalize(np.random.default_rng(seed).standard_normal(128))


def enroll(employee, seed):
    """Tres plantillas cifradas (frente y perfiles) del mismo rostro. No se guarda ninguna foto."""
    vec = person_vector(seed)
    nonce = biometrics.new_projection_nonce()
    for stage in ("left_profile", "right_profile", "front"):
        fields = biometrics.seal_template("employee", str(employee.pk), stage, vec, 0.01, 8, nonce)
        BiometricTemplate.objects.create(employee=employee, **fields)
    employee.consent_accepted = True
    employee.enrolled_at = timezone.now()
    employee.save()
    return employee


@override_settings(**TEST_SETTINGS)
class BaseTest(TestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.admin = User.objects.create_user(ADMIN_EMAIL, email=ADMIN_EMAIL, password=PWD, is_staff=True)
        self.auditor = User.objects.create_user(AUDITOR_EMAIL, email=AUDITOR_EMAIL, password=PWD)
        self.auditor.groups.add(Group.objects.create(name="auditor"))
        self.box = CashBox.objects.create(name="Caja principal", branch="Sucursal Escazú", dual_threshold=30000)
        services.replenish(self.box, Decimal("200000"), "Fondo inicial")
        self.terminal = Terminal.objects.create(
            name="Caja principal - Terminal 1", cash_box=self.box, last_seen=timezone.now())
        self.client = APIClient()
        self.person = 1
        self.frame_seed = 1
        self.analyze_mode = "ok"
        for target, name, fn in (
            (biometrics, "analyze_frame", self._analyze),
            (flow, "wait_for_frame", self._answer_order),
            (cash_capture, "wait_for_frame", self._answer_order),
        ):
            patch = mock.patch.object(target, name, fn)
            patch.start()
            self.addCleanup(patch.stop)

    def _analyze(self, jpeg, stage):
        self.frame_seed += 1
        sha = hashlib.sha256(jpeg + str(self.frame_seed).encode()).hexdigest()
        if self.analyze_mode == "no_face":
            return biometrics.FrameResult(False, biometrics.MSG_NO_FACE, sha256=sha, code="no_face")
        noise = np.random.default_rng(self.frame_seed).standard_normal(128) * 0.03
        yaw = {"left_profile": -35.0, "right_profile": 35.0}.get(stage, 0.0)
        return biometrics.FrameResult(
            True, "", yaw=yaw, quality=80, sha256=sha,
            vector=biometrics.normalize(person_vector(self.person) + noise),
        )

    def _answer_order(self, order, timeout):
        """La webcam de la caja responde la orden al instante (en producción es un long-poll)."""
        image = make_image(self.frame_seed)
        if order.movement_id:
            cash_capture.submit_movement_frame(order, image, None)
        elif order.count_session_id:
            cash_capture.submit_count_frame(order, image, None)
        elif order.biometric_request_id:
            flow.submit_frame(order.biometric_request, order, image, None)
        order.refresh_from_db()
        return order

    def run_stages(self, path, stages, extra):
        last = None
        for stage in stages:
            for seq in range(1, 12):
                last = self.terminal_call("POST", path, {**extra, "stage": stage, "seq": seq})
                self.assertIn(last.status_code, (200, 504), last.content)
                if last.status_code == 200 and last.json().get("stage_done"):
                    break
            else:
                self.fail(f"la etapa {stage} no cerró")
        return last

    def capture_withdrawal(self, movement_id, person, step="requester"):
        self.person = person
        status = self.terminal_call("GET", f"/api/terminal/movements/{movement_id}/").json()
        stages = status.get("stages") or ["front"]
        self.run_stages(f"/api/terminal/movements/{movement_id}/capture/", stages, {"step": step})
        return self.terminal_call("GET", f"/api/terminal/movements/{movement_id}/")

    def login(self, email=ADMIN_EMAIL):
        r = self.client.post("/api/auth/login/", {"email": email, "password": PWD}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {r.json()['access']}")
        return r

    def terminal_call(self, method, path, payload=None, *, secret=None, ts=None, nonce=None, raw=None, signed_path=None):
        body = raw if raw is not None else (json.dumps(payload).encode() if payload is not None else b"")
        ts = str(ts or int(time.time()))
        nonce = nonce or uuid.uuid4().hex
        sig = sign(secret or terminal_secret(self.terminal), method, signed_path or path, ts, nonce, body)
        c = APIClient()
        headers = dict(HTTP_X_DEVICE_ID=str(self.terminal.id), HTTP_X_TIMESTAMP=ts, HTTP_X_NONCE=nonce, HTTP_X_SIGNATURE=sig)
        ctype = "application/json" if raw is None else "image/jpeg"
        if method == "GET":
            return c.get(path, **headers)
        return c.generic(method, path, body, content_type=ctype, **headers)

    def balance(self):
        self.box.refresh_from_db()
        return self.box.balance


class AuthTests(BaseTest):
    def test_login_ok_returns_jwt_and_audits(self):
        r = self.login()
        self.assertIn("refresh", r.json())
        self.assertEqual(r.json()["user"]["role"], "admin")
        self.assertTrue(AuditLog.objects.filter(action="auth.login").exists())

    def test_lockout_after_failures(self):
        for _ in range(5):
            self.client.post("/api/auth/login/", {"email": ADMIN_EMAIL, "password": "mala"}, format="json")
        r = self.client.post("/api/auth/login/", {"email": ADMIN_EMAIL, "password": PWD}, format="json")
        self.assertEqual(r.status_code, 429)

    def test_login_requires_email(self):
        r = self.client.post("/api/auth/login/", {"username": self.admin.username, "password": PWD}, format="json")
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/api/auth/login/", {"email": "ADMIN@Identia.test", "password": PWD}, format="json")
        self.assertEqual(r.status_code, 200)
        r = self.client.post("/api/auth/login/", {"email": "nadie@identia.test", "password": PWD}, format="json")
        self.assertEqual(r.status_code, 401)

    def test_endpoints_require_auth(self):
        self.assertEqual(self.client.get("/api/employees/").status_code, 401)
        self.assertEqual(self.client.get("/api/movements/").status_code, 401)

    def test_mfa_flow(self):
        import pyotp

        self.login()
        secret = self.client.post("/api/auth/mfa/setup/").json()["secret"]
        self.assertEqual(self.client.post("/api/auth/mfa/verify/", {"otp": pyotp.TOTP(secret).now()}).status_code, 200)
        c = APIClient()
        r = c.post("/api/auth/login/", {"email": ADMIN_EMAIL, "password": PWD}, format="json")
        self.assertTrue(r.json().get("mfa_required"))
        r = c.post("/api/auth/login/", {"email": ADMIN_EMAIL, "password": PWD, "otp": pyotp.TOTP(secret).now()}, format="json")
        self.assertIn("access", r.json())

    def test_auditor_is_read_only(self):
        r = self.login(AUDITOR_EMAIL)
        self.assertEqual(r.json()["user"]["role"], "auditor")
        self.assertEqual(self.client.get("/api/movements/").status_code, 200)
        self.assertEqual(self.client.get("/api/cashboxes/").status_code, 200)
        self.assertEqual(self.client.get("/api/stats/").status_code, 200)
        self.assertEqual(self.client.get("/api/ledger/verify/").status_code, 200)
        self.assertEqual(self.client.get("/api/audit/").status_code, 200)
        self.assertEqual(self.client.get("/api/employees/").status_code, 403)
        r = self.client.post("/api/employees/", {"full_name": "Nuevo", "document_id": "9"}, format="json")
        self.assertEqual(r.status_code, 403)
        r = self.client.post(f"/api/cashboxes/{self.box.id}/replenish/", {"amount": "1000"}, format="json")
        self.assertEqual(r.status_code, 403)
        r = self.client.post(f"/api/cashboxes/{self.box.id}/counts/", {"counted": "1000"}, format="json")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.client.post("/api/terminals/", {"name": "x", "cash_box": str(self.box.id)}).status_code, 403)


class TerminalSecurityTests(BaseTest):
    def test_valid_signature_and_heartbeat(self):
        r = self.terminal_call("POST", "/api/terminal/heartbeat/", {"rssi": -60, "temperature": 41.5})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["cash_box"]["balance"], "200000.00")
        self.terminal.refresh_from_db()
        self.assertEqual(self.terminal.last_rssi, -60)

    def test_bad_signature(self):
        r = self.terminal_call("POST", "/api/terminal/heartbeat/", {"rssi": -60}, secret="otro-secreto")
        self.assertEqual(r.status_code, 401)

    def test_replay_is_rejected(self):
        nonce = uuid.uuid4().hex
        self.assertEqual(self.terminal_call("POST", "/api/terminal/heartbeat/", {}, nonce=nonce).status_code, 200)
        self.assertEqual(self.terminal_call("POST", "/api/terminal/heartbeat/", {}, nonce=nonce).status_code, 401)

    def test_old_timestamp_is_rejected(self):
        r = self.terminal_call("POST", "/api/terminal/heartbeat/", {}, ts=int(time.time()) - 3600)
        self.assertEqual(r.status_code, 401)

    def test_rotated_secret_invalidates_old_one(self):
        old = terminal_secret(self.terminal)
        self.terminal.key_version += 1
        self.terminal.save()
        self.assertEqual(self.terminal_call("POST", "/api/terminal/heartbeat/", {}, secret=old).status_code, 401)

    def test_inactive_terminal(self):
        self.terminal.is_active = False
        self.terminal.save()
        self.assertEqual(self.terminal_call("POST", "/api/terminal/heartbeat/", {}).status_code, 401)

    def test_query_string_is_signed(self):
        """Cambiar el query string sin volver a firmar invalida la petición."""
        r = self.terminal_call("POST", "/api/terminal/heartbeat/?x=1", {}, signed_path="/api/terminal/heartbeat/?x=2")
        self.assertEqual(r.status_code, 401)


class DatabaseConstraintTests(BaseTest):
    def test_amount_must_be_positive(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            CashMovement.objects.create(cash_box=self.box, amount=0, expires_at=timezone.now())

    def test_balance_cannot_be_negative(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            CashBox.objects.filter(pk=self.box.pk).update(balance=-1)


class MovementFlowTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.ana = enroll(Employee.objects.create(full_name="Ana Rodríguez", document_id="101",
                                                  single_limit=40000, daily_limit=100000), seed=1)
        self.sup = enroll(Employee.objects.create(full_name="Gabriela Fallas", document_id="102", role="supervisor",
                                                  can_approve=True, single_limit=100000, daily_limit=300000), seed=2)
        self.carlos = enroll(Employee.objects.create(full_name="Carlos Méndez", document_id="103"), seed=3)

    def open(self, amount, category="petty"):
        r = self.terminal_call("POST", "/api/terminal/movements/", {"amount": str(amount), "category": category})
        self.assertEqual(r.status_code, 201, r.content)
        return r.json()

    def face(self, movement_id, seed, step="requester"):
        return self.capture_withdrawal(movement_id, seed, step)

    def withdraw(self, amount, seed=1):
        m = self.open(amount)
        if str(m["status"]).startswith("pending"):
            return self.face(m["id"], seed).json()
        return m

    def test_withdrawal_under_threshold_is_approved_and_sealed(self):
        m = self.open("15000.00")
        self.assertEqual(m["status"], "pending_requester")
        self.assertIn(m["expires_in"], (89, 90))  # puede pasar un segundo entre crear y responder
        self.assertEqual(m["stages"][0], "front")
        self.assertEqual(len(m["stages"]), 2)
        self.assertIn(m["stages"][1], ("left_profile", "right_profile"))
        r = self.face(m["id"], 1).json()
        self.assertEqual(r["status"], "approved", r)
        self.assertEqual(r["name"], "Ana")
        self.assertEqual(self.balance(), Decimal("185000.00"))
        mv = CashMovement.objects.get(pk=m["id"])
        self.assertEqual(mv.requester, self.ana)
        self.assertEqual(mv.balance_before, Decimal("200000.00"))
        self.assertEqual(mv.balance_after, Decimal("185000.00"))
        self.assertEqual(mv.sequence, 2)  # el fondo inicial es el 1
        self.assertEqual(len(mv.hash), 64)
        self.assertEqual(mv.verifications.count(), 1)
        self.assertTrue(AuditLog.objects.filter(action="movement.approved", target=f"movement:{mv.id}").exists())

    def test_dual_authorization(self):
        m = self.open("35000.00", "suppliers")
        self.assertTrue(m["requires_dual_hint"])
        r = self.face(m["id"], 1).json()
        self.assertEqual(r["status"], "pending_approver")
        self.assertEqual(r["next_step"], "approver")
        self.assertEqual(r["stages"][0], "front")
        self.assertEqual(len(r["stages"]), 2)
        self.assertIsNone(r["name"])
        self.assertEqual(self.balance(), Decimal("200000.00"))
        r = self.face(m["id"], 2, "approver").json()
        self.assertEqual(r["status"], "approved", r)
        mv = CashMovement.objects.get(pk=m["id"])
        self.assertEqual(mv.approver, self.sup)
        self.assertEqual(self.balance(), Decimal("165000.00"))

    def test_supervisor_cannot_be_requester(self):
        m = self.open("35000.00")
        self.face(m["id"], 1)
        r = self.face(m["id"], 1, "approver").json()
        self.assertEqual((r["status"], r["reason"]), ("rejected", "same_person"))
        self.assertEqual(self.balance(), Decimal("200000.00"))

    def test_approver_without_permission(self):
        m = self.open("35000.00")
        self.face(m["id"], 1)
        r = self.face(m["id"], 3, "approver").json()
        self.assertEqual((r["status"], r["reason"]), ("rejected", "not_approver"))

    def test_wrong_step_closes_the_stage_without_changing_status(self):
        m = self.open("5000")
        r = self.terminal_call("POST", f"/api/terminal/movements/{m['id']}/capture/",
                               {"step": "approver", "stage": "front", "seq": 1})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["stage_done"])
        self.assertEqual(self.terminal_call("GET", f"/api/terminal/movements/{m['id']}/").json()["status"],
                         "pending_requester")
        self.assertEqual(self.terminal_call(
            "POST", f"/api/terminal/movements/{m['id']}/capture/", {"step": "x", "stage": "front", "seq": 1},
        ).status_code, 400)

    def test_single_limit(self):
        r = self.withdraw("45000")
        self.assertEqual((r["status"], r["reason"]), ("rejected", "single_limit"))

    def test_daily_limit_accumulates(self):
        self.ana.daily_limit = 30000
        self.ana.save()
        self.assertEqual(self.withdraw("20000")["status"], "approved")
        r = self.withdraw("15000")
        self.assertEqual((r["status"], r["reason"]), ("rejected", "daily_limit"))

    def test_insufficient_balance(self):
        m = self.open("250000")
        self.assertEqual((m["status"], m["reason"]), ("rejected", "insufficient"))
        self.assertEqual(self.balance(), Decimal("200000.00"))

    def test_insufficient_at_approval_time(self):
        m = self.open("20000")
        CashBox.objects.filter(pk=self.box.pk).update(balance=Decimal("10000"))
        r = self.face(m["id"], 1).json()
        self.assertEqual((r["status"], r["reason"]), ("rejected", "insufficient"))
        self.assertEqual(self.balance(), Decimal("10000.00"))

    def test_unknown_face_is_rejected_once(self):
        m = self.open("5000")
        r = self.face(m["id"], 7).json()
        self.assertEqual((r["status"], r["reason"]), ("rejected", "no_match"))
        self.assertIsNone(r["name"])
        self.assertEqual(CashMovement.objects.get(pk=m["id"]).verifications.filter(matched=False).count(), 1)

    def test_unknown_face_then_valid_face(self):
        m = self.open("5000")
        self.assertEqual(self.face(m["id"], 7).json()["status"], "rejected")
        self.assertEqual(self.withdraw("5000")["status"], "approved")

    def test_invalid_frame_does_not_fill_or_reject(self):
        m = self.open("5000")
        self.analyze_mode = "no_face"
        r = self.terminal_call("POST", f"/api/terminal/movements/{m['id']}/capture/",
                               {"step": "requester", "stage": m["stages"][0], "seq": 1})
        self.analyze_mode = "ok"
        self.assertEqual(r.status_code, 200, r.content)
        self.assertFalse(r.json()["valid"])
        self.assertEqual(r.json()["filled"], 0)
        self.assertFalse(r.json()["stage_done"])
        self.assertEqual(self.terminal_call("GET", f"/api/terminal/movements/{m['id']}/").json()["status"],
                         "pending_requester")

    def test_two_employees_within_margin_are_ambiguous(self):
        enroll(Employee.objects.create(full_name="Ana Dos", document_id="109"), seed=1)
        r = self.withdraw("5000")
        self.assertEqual((r["status"], r["reason"]), ("rejected", "ambiguous"))

    def test_expired_movement(self):
        m = self.open("5000")
        CashMovement.objects.filter(pk=m["id"]).update(expires_at="2000-01-01T00:00:00Z")
        self.assertEqual(self.terminal_call("GET", f"/api/terminal/movements/{m['id']}/").json()["status"], "expired")
        r = self.terminal_call("POST", f"/api/terminal/movements/{m['id']}/capture/",
                               {"step": "requester", "stage": "front", "seq": 1})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["stage_done"])

    def test_cancelled_movement(self):
        m = self.open("5000")
        r = self.terminal_call("POST", f"/api/terminal/movements/{m['id']}/cancel/", {})
        self.assertEqual(r.json()["status"], "cancelled")
        cap = self.terminal_call("POST", f"/api/terminal/movements/{m['id']}/capture/",
                                 {"step": "requester", "stage": "front", "seq": 1})
        self.assertEqual(cap.status_code, 200)
        self.assertTrue(cap.json()["stage_done"])

    def test_only_one_pending_per_terminal(self):
        first = self.open("5000")
        self.open("6000")
        self.assertEqual(CashMovement.objects.get(pk=first["id"]).status, "cancelled")

    def test_invalid_amount(self):
        for amount in ("0", "-5", "10.123", "abc"):
            r = self.terminal_call("POST", "/api/terminal/movements/", {"amount": amount})
            self.assertEqual(r.status_code, 400, amount)

    def test_fraccionamiento_requires_supervisor(self):
        self.assertEqual(self.withdraw("28000")["status"], "approved")
        self.assertEqual(self.withdraw("28000")["status"], "approved")
        r = self.withdraw("28000")
        self.assertEqual(r["status"], "pending_approver")
        mv = CashMovement.objects.order_by("-created_at").first()
        self.assertIn("fraccionamiento", mv.risk_flags)
        self.assertGreaterEqual(mv.risk_score, 40)
        self.assertTrue(mv.requires_dual)
        self.assertTrue(AuditLog.objects.filter(action="risk.alert").exists())

    def test_high_risk_is_blocked(self):
        with self.settings(RISK_BLOCK=40):
            self.withdraw("28000")
            self.withdraw("28000")
            r = self.withdraw("28000")
        self.assertEqual((r["status"], r["reason"]), ("rejected", "high_risk"))

    @override_settings(BUSINESS_HOURS=(6, 20))
    def test_out_of_hours_adds_risk(self):
        night = timezone.localtime().replace(hour=23, minute=0)
        mv = CashMovement(cash_box=self.box, amount=Decimal("5000"), created_at=night, expires_at=night)
        score, flags = risk.score(mv, self.ana)
        self.assertIn("fuera_de_horario", flags)
        self.assertGreaterEqual(score, 25)
        day = night.replace(hour=10)
        score, flags = risk.score(CashMovement(cash_box=self.box, amount=Decimal("5000"), created_at=day, expires_at=day), self.ana)
        self.assertNotIn("fuera_de_horario", flags)

    def test_sequential_approvals_never_go_negative(self):
        CashBox.objects.filter(pk=self.box.pk).update(balance=Decimal("30000"))
        a = CashMovement.objects.create(cash_box=self.box, amount=20000, requester=self.ana, expires_at=timezone.now())
        b = CashMovement.objects.create(cash_box=self.box, amount=20000, requester=self.carlos, expires_at=timezone.now())
        self.assertEqual(services.approve_movement(a).status, "approved")
        self.assertEqual(services.approve_movement(b).reason, "insufficient")
        self.assertEqual(self.balance(), Decimal("10000.00"))

    def test_terminal_count_requires_supervisor_face(self):
        denied = self.terminal_call("POST", "/api/terminal/counts/", {"counted": "195000.00"})
        self.assertEqual(denied.status_code, 201, denied.content)
        self.person = 1
        self.run_stages(f"/api/terminal/counts/{denied.json()['id']}/capture/", denied.json()["stages"], {})
        session = CountSession.objects.get(pk=denied.json()["id"])
        self.assertEqual((session.status, session.reason), ("rejected", "not_approver"))
        ok = self.terminal_call("POST", "/api/terminal/counts/", {"counted": "195000.00"})
        self.person = 2
        self.run_stages(f"/api/terminal/counts/{ok.json()['id']}/capture/", ok.json()["stages"], {})
        self.assertEqual(CountSession.objects.get(pk=ok.json()["id"]).status, "done")
        self.assertEqual(self.balance(), Decimal("195000.00"))


class PanelTests(BaseTest):
    def test_replenish_from_panel(self):
        self.login()
        r = self.client.post(f"/api/cashboxes/{self.box.id}/replenish/", {"amount": "50000", "note": "Banco"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["kind"], "replenishment")
        self.assertIsNotNone(r.json()["sequence"])
        self.assertEqual(self.balance(), Decimal("250000.00"))

    def test_balance_is_not_editable(self):
        self.login()
        r = self.client.patch(f"/api/cashboxes/{self.box.id}/", {"balance": "999999", "name": "Caja 1"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.balance(), Decimal("200000.00"))

    def test_count_with_shortage_creates_adjustment(self):
        self.login()
        r = self.client.post(f"/api/cashboxes/{self.box.id}/counts/", {"counted": "192500.00", "note": "Cierre"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["difference"], "-7500.00")
        adj = CashMovement.objects.get(pk=r.json()["adjustment"])
        self.assertEqual((adj.kind, adj.direction, adj.amount, adj.status), ("adjustment", "out", Decimal("7500.00"), "approved"))
        self.assertEqual(self.balance(), Decimal("192500.00"))
        self.assertEqual(self.client.get("/api/counts/").json()["count"], 1)

    def test_count_without_difference(self):
        self.login()
        r = self.client.post(f"/api/cashboxes/{self.box.id}/counts/", {"counted": "200000"}, format="json")
        self.assertIsNone(r.json()["adjustment"])

    def test_ledger_detects_tampering(self):
        self.login()
        services.replenish(self.box, Decimal("1000"))
        services.replenish(self.box, Decimal("2000"))
        r = self.client.get("/api/ledger/verify/").json()
        self.assertEqual(r, {"ok": True, "checked": 3, "broken_at": None})
        victim = CashMovement.objects.get(sequence=2)
        CashMovement.objects.filter(pk=victim.pk).update(amount=Decimal("9000"))  # alguien edita MySQL a mano
        r = self.client.get("/api/ledger/verify/").json()
        self.assertFalse(r["ok"])
        self.assertEqual(r["broken_at"], 2)
        self.assertEqual(ledger.verify()["checked"], 1)

    def test_ledger_detects_deleted_link(self):
        services.replenish(self.box, Decimal("1000"))
        services.replenish(self.box, Decimal("2000"))
        CashMovement.objects.filter(sequence=2).delete()
        self.assertEqual(ledger.verify()["broken_at"], 3)

    def test_evidence_without_bucket_returns_404(self):
        self.login()
        mv = CashMovement.objects.first()
        self.assertEqual(self.client.get(f"/api/movements/{mv.id}/evidence/").status_code, 404)

    def test_movement_detail_and_filters(self):
        self.login()
        mv = CashMovement.objects.first()
        d = self.client.get(f"/api/movements/{mv.id}/").json()
        self.assertIn("verifications", d)
        self.assertEqual(d["hash"], mv.hash)
        self.assertEqual(self.client.get("/api/movements/?kind=replenishment").json()["count"], 1)
        self.assertEqual(self.client.get("/api/movements/?kind=withdrawal").json()["count"], 0)
        self.assertEqual(self.client.get("/api/movements/?min_amount=300000").json()["count"], 0)

    def test_create_terminal_returns_secret_once(self):
        self.login()
        r = self.client.post("/api/terminals/", {"name": "Terminal 2", "cash_box": str(self.box.id)}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(len(r.json()["device_secret"]), 64)
        self.assertNotIn("device_secret", self.client.get(f"/api/terminals/{r.json()['id']}/").json())

    def test_enroll_requires_consent(self):
        self.login()
        e = self.client.post("/api/employees/", {"full_name": "Sin Consentimiento", "document_id": "1"}, format="json").json()
        self.assertEqual(self.client.post(f"/api/employees/{e['id']}/enroll/start/", {}, format="json").status_code, 400)

    def test_employee_limits_validation(self):
        self.login()
        r = self.client.post("/api/employees/", {"full_name": "Ana Rodríguez", "document_id": "2",
                                                 "single_limit": "60000", "daily_limit": "50000"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_stats_and_alerts(self):
        ana = enroll(Employee.objects.create(full_name="Ana Rodríguez", document_id="101", single_limit=40000,
                                             daily_limit=100000), seed=1)
        for _ in range(3):
            r = self.terminal_call("POST", "/api/terminal/movements/", {"amount": "28000"}).json()
            self.capture_withdrawal(r["id"], 1)
        self.login()
        s = self.client.get("/api/stats/").json()
        self.assertEqual(s["totals"]["approved"], 2)
        self.assertEqual(s["withdrawn_amount"], "56000.00")
        self.assertEqual(s["replenished_amount"], "200000.00")
        self.assertEqual(len(s["by_hour"]), 24)
        self.assertEqual(s["by_employee"][0]["employee"], ana.full_name)
        self.assertIn("fraccionamiento", [f["flag"] for f in s["risk_flags"]])
        # 50 puntos: exige supervisor pero no llega al umbral de alerta (60)
        self.assertEqual(self.client.get("/api/alerts/").json()["count"], 0)


class AccountCommandTests(BaseTest):
    def test_create_admin_and_auditor_by_email(self):
        from unittest import mock

        from django.core.management import call_command

        with mock.patch("getpass.getpass", return_value=PWD):
            call_command("create_admin_user", "Jefa@Comercio.cr", stdout=io.StringIO())
            call_command("create_auditor_user", "revisor@comercio.cr", stdout=io.StringIO())
        self.assertEqual(self.login("jefa@comercio.cr").json()["user"]["role"], "admin")
        self.assertEqual(self.login("revisor@comercio.cr").json()["user"]["role"], "auditor")


class ExportTests(BaseTest):
    def test_export_movements(self):
        from django.core.management import call_command

        enroll(Employee.objects.create(full_name="Ana Rodríguez", document_id="101", single_limit=40000,
                                       daily_limit=100000), seed=1)
        r = self.terminal_call("POST", "/api/terminal/movements/", {"amount": "12000"}).json()
        self.capture_withdrawal(r["id"], 1)

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "movimientos.csv")
            call_command("export_movements", output=path)
            with open(path, encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), CashMovement.objects.count())
        self.assertTrue({"amount", "risk_flags", "direction", "dual_threshold"} <= set(rows[0]))
        self.assertIn("12000.00", [row["amount"] for row in rows])


class AuditTests(BaseTest):
    def test_audit_log_is_immutable(self):
        log = AuditLog.objects.create(action="x")
        log.action = "y"
        with self.assertRaises(ValueError):
            log.save()
        with self.assertRaises(ValueError):
            log.delete()


class OriginVerifyTests(BaseTest):
    @override_settings(ORIGIN_VERIFY_SECRET="s3cr3t")
    def test_direct_access_blocked(self):
        self.assertEqual(self.client.get("/api/auth/me/").status_code, 403)
        self.assertEqual(self.client.get("/health/").status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me/", HTTP_X_ORIGIN_VERIFY="s3cr3t").status_code, 401)


@override_settings(**TEST_SETTINGS)
@skipUnlessDBFeature("has_select_for_update")
class ConcurrencyTests(TransactionTestCase):
    """Dos aprobaciones simultáneas sobre la misma caja no dejan saldo negativo (requiere MySQL)."""

    def test_concurrent_approvals(self):
        box = CashBox.objects.create(name="Caja", balance=Decimal("30000"))
        a = CashMovement.objects.create(cash_box=box, amount=20000, expires_at=timezone.now())
        b = CashMovement.objects.create(cash_box=box, amount=20000, expires_at=timezone.now())
        results, barrier = [], threading.Barrier(2)

        def run(mv):
            try:
                barrier.wait()
                results.append(services.approve_movement(CashMovement.objects.get(pk=mv.pk)).status)
            finally:
                connection.close()

        threads = [threading.Thread(target=run, args=(m,)) for m in (a, b)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        box.refresh_from_db()
        self.assertEqual(sorted(results), ["approved", "rejected"])
        self.assertEqual(box.balance, Decimal("10000.00"))
        self.assertTrue(ledger.verify()["ok"])


class AnalysisTests(BaseTest):
    def test_simulation_feeds_the_cash_analysis_and_keeps_the_ledger_intact(self):
        from django.core.management import call_command
        from . import analysis
        call_command("simulate_movements", days=30, stdout=io.StringIO())
        self.assertTrue(ledger.verify()["ok"])
        d = analysis.build(60)
        self.assertGreater(d["kpis"]["approved_count"], 50)
        self.assertGreater(d["sample"]["simulated"], 0)
        self.assertGreaterEqual(d["kpis"]["split_episodes"], 1)
        self.assertTrue(d["conclusions"])

    def test_heartbeat_stores_esp32_telemetry_for_the_dashboard(self):
        r = self.terminal_call("POST", "/api/terminal/heartbeat/", {
            "rssi": -61, "temperature": 47.5, "firmware": "identia-2.2.0", "free_heap": 182000,
            "uptime_s": 360, "rtt_ms": 420})
        self.assertEqual(r.status_code, 200, r.content)
        self.login(AUDITOR_EMAIL)
        k = self.client.get("/api/analysis/?days=7").json()["kpis"]
        self.assertEqual((k["rssi_avg"], k["temperature_avg"], k["rtt_median_ms"], k["heartbeats"]),
                         (-61, 47.5, 420, 1))
