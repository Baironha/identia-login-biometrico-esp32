"""Registro y login biométrico del panel guiados por el ESP32.

El ESP32 se simula con peticiones firmadas (HMAC real) y el navegador con un cliente que solo
responde a las órdenes de captura abiertas. YuNet/SFace se reemplazan por un motor falso que
devuelve vectores de una "persona" con ruido; el resto (órdenes, progreso, cifrado, plantillas,
bloqueo, auditoría) es el código real.
"""
import hashlib
import io
from unittest import mock

import numpy as np
import pyotp
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import override_settings
from rest_framework.test import APIClient

from . import biometric_flow as flow
from . import biometrics
from .models import (AuditLog, BiometricLoginRequest, BiometricTemplate, CaptureOrder, CloudSyncTask, Employee,
                     UserMFA, UserProfile)
from .security import encrypt
from .tests import ADMIN_EMAIL, AUDITOR_EMAIL, PWD, BaseTest, make_image

NEW_EMAIL = "nueva@identia.test"
REAL_ANALYZE = biometrics.analyze_frame


class FakeEngine:
    """Sustituye a analyze_frame: `person` elige el rostro y `mode` el problema del cuadro."""

    MESSAGES = {"no_face": biometrics.MSG_NO_FACE, "many": biometrics.MSG_MANY, "dark": biometrics.MSG_LIGHT,
                "far": biometrics.MSG_CLOSER}

    def __init__(self):
        self.person, self.mode, self.calls = 1, "ok", 0

    def base(self, person):
        return biometrics.normalize(np.random.default_rng(person).standard_normal(128))

    def __call__(self, jpeg, stage):
        self.calls += 1
        sha = hashlib.sha256(jpeg).hexdigest()
        if self.mode == "bad_angle":
            yaw = 0.0 if stage != "front" else 30.0
            return biometrics.FrameResult(False, biometrics.angle_message(stage, yaw), yaw=yaw, sha256=sha)
        if self.mode in self.MESSAGES:
            return biometrics.FrameResult(False, self.MESSAGES[self.mode], sha256=sha, code=self.mode)
        noise = np.random.default_rng(10_000 + self.calls).standard_normal(128) * 0.03
        yaw = {"left_profile": -35.0, "right_profile": 35.0, "front": 0.0}[stage]
        return biometrics.FrameResult(True, biometrics.MSG_OK, yaw=yaw, quality=80,
                                      vector=biometrics.normalize(self.base(self.person) + noise), sha256=sha)


class BiometricBase(BaseTest):
    def setUp(self):
        super().setUp()
        # El .env puede fijar una terminal real; las pruebas usan la que acaban de crear.
        # Las pruebas fijan los conteos originales para ejercitar el anillo de varias capturas.
        pinned = override_settings(BIOMETRIC_LOGIN_TERMINAL_ID="",
                                   BIOMETRIC_SAMPLES={"register": 8, "enroll": 8, "login": 4, "withdraw": 4},
                                   BIOMETRIC_REQUIRE_CODE=True, REGISTRATION_AUTO_APPROVE=False)
        pinned.enable()
        self.addCleanup(pinned.disable)
        self.engine = FakeEngine()
        self.browser = APIClient()
        self.poll_token = None
        self.camera_on = True
        self.seed = 100
        self.same_image = False
        patches = [mock.patch.object(biometrics, "analyze_frame", self.engine),
                   mock.patch.object(flow, "wait_for_frame", self.browser_answers)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    # ---- navegador -------------------------------------------------------
    def bio_path(self, req_id, action):
        return f"/api/auth/biometric/{req_id}/{action}/"

    def poll(self, method, req_id, action, data=None):
        fn = getattr(self.browser, method)
        kwargs = {"HTTP_X_POLL_TOKEN": self.poll_token}
        if data is not None:
            return fn(self.bio_path(req_id, action), data, format="json", **kwargs)
        return fn(self.bio_path(req_id, action), **kwargs)

    def browser_answers(self, order, timeout):
        """Lo que hace useTerminalCamera: ve la orden abierta y sube un cuadro."""
        if self.camera_on:
            req_id = order.biometric_request_id
            r = self.poll("get", req_id, "capture-orders")
            assert r.status_code == 200 and r.json()["order_id"] == str(order.id), r.content
            if not self.same_image:
                self.seed += 1
            r = self.poll("post", req_id, "frames", {"order_id": str(order.id), "image": make_image(self.seed)})
            assert r.status_code == 200, r.content
        order.refresh_from_db()
        return order

    # ---- terminal ----------------------------------------------------------
    def term(self, req_id, action="", payload=None, method="POST"):
        path = f"/api/terminal/biometric-login/{req_id}/" + (f"{action}/" if action else "")
        return self.terminal_call(method, path, payload if method == "POST" else None)

    def start_login(self, email):
        r = self.browser.post("/api/auth/biometric/start/", {"email": email}, format="json")
        if r.status_code == 201:
            self.poll_token = r.json()["poll_token"]
        return r

    def start_register(self, email=NEW_EMAIL, **extra):
        data = {"full_name": "Ana María Solís", "email": email, "password": PWD, "consent": True, **extra}
        r = self.browser.post("/api/auth/register/start/", data, format="json")
        if r.status_code == 201:
            self.poll_token = r.json()["poll_token"]
        return r

    def run_terminal(self, start, *, max_captures=40):
        """El firmware: next → confirm → etapas hasta stage_done → estado final."""
        body = start.json()
        nxt = self.terminal_call("GET", "/api/terminal/biometric-login/next/")
        self.assertEqual(nxt.status_code, 200, nxt.content)
        self.assertEqual(nxt.json()["request_id"], body["request_id"])
        rid = body["request_id"]
        self.assertTrue(self.term(rid, "confirm", {"code": body["code"]}).json()["ok"])
        for stage in nxt.json()["steps"]:
            for seq in range(1, max_captures):
                r = self.term(rid, "capture", {"stage": stage, "seq": seq})
                self.assertEqual(r.status_code, 200, r.content)
                if r.json()["stage_done"]:
                    break
        return self.term(rid, method="GET").json()

    def enroll_user(self, user, person):
        """Plantillas de `user` con el rostro `person` (flujo enroll real)."""
        self.engine.person = person
        client = APIClient()
        client.force_authenticate(user)
        r = client.post("/api/auth/biometric/enroll/start/", {"password": PWD, "consent": True}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.poll_token = r.json()["poll_token"]
        self.assertEqual(self.run_terminal(r)["status"], "approved")


class EmployeeEnrollTests(BiometricBase):
    def test_three_stages_save_templates_and_a_second_employee_cannot_reuse_the_face(self):
        self.login()
        first = self.client.post("/api/employees/", {
            "full_name": "Ana Solis", "document_id": "501", "consent_accepted": True,
        }, format="json")
        self.assertEqual(first.status_code, 201, first.content)
        started = self.client.post(f"/api/employees/{first.json()['id']}/enroll/start/", {}, format="json")
        self.assertEqual(started.status_code, 201, started.content)
        self.assertEqual(started.json()["steps"], ["left_profile", "right_profile", "front"])
        self.poll_token = started.json()["poll_token"]
        self.engine.person = 4
        done = self.run_terminal(started)
        self.assertEqual(done["status"], "approved")
        self.assertEqual(done["name"], "Ana")
        employee = Employee.objects.get(pk=first.json()["id"])
        self.assertEqual(employee.biometric_templates.count(), 3)
        self.assertIsNotNone(employee.enrolled_at)

        second = self.client.post("/api/employees/", {
            "full_name": "Otra Persona", "document_id": "502", "consent_accepted": True,
        }, format="json").json()
        again = self.client.post(f"/api/employees/{second['id']}/enroll/start/", {}, format="json")
        self.poll_token = again.json()["poll_token"]
        self.engine.person = 4
        self.assertEqual(self.run_terminal(again)["status"], "rejected")
        self.assertEqual(Employee.objects.get(pk=second["id"]).biometric_templates.count(), 0)


class RegistrationTests(BiometricBase):
    def test_register_three_stages_creates_pending_account_with_encrypted_templates(self):
        r = self.start_register()
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(set(r.json()), {"request_id", "poll_token", "code", "steps", "expires_in", "terminal",
                                         "code_required"})
        self.assertEqual(r.json()["steps"], ["left_profile", "right_profile", "front"])
        self.assertEqual(len(r.json()["code"]), 2)

        nxt = self.terminal_call("GET", "/api/terminal/biometric-login/next/").json()
        self.assertEqual(nxt["purpose"], "register")
        rid = nxt["request_id"]
        self.assertTrue(self.term(rid, "confirm", {"code": r.json()["code"]}).json()["ok"])
        for stage in nxt["steps"]:
            fills = [self.term(rid, "capture", {"stage": stage, "seq": i}).json() for i in range(1, 9)]
            self.assertEqual([f["filled"] for f in fills], list(range(1, 9)))
            self.assertTrue(all(f["required"] == 8 and f["valid"] for f in fills))
            self.assertEqual([f["stage_done"] for f in fills], [False] * 7 + [True])

        final = self.term(rid, method="GET").json()
        self.assertEqual(final, {"status": "registered_pending", "message": "Espere aprobacion", "name": "Ana"})
        status = self.poll("get", rid, "status").json()
        self.assertEqual(status["status"], "registered_pending")
        self.assertEqual(status["message"], "Su cuenta está pendiente de aprobación")
        self.assertEqual(status["stages_done"], ["left_profile", "right_profile", "front"])

        user = get_user_model().objects.get(email=NEW_EMAIL)
        self.assertTrue(user.check_password(PWD))
        self.assertEqual(user.profile.status, UserProfile.Status.PENDING)
        self.assertEqual(user.profile.full_name, "Ana María Solís")
        templates = BiometricTemplate.objects.filter(user=user)
        self.assertEqual(sorted(t.stage for t in templates), ["front", "left_profile", "right_profile"])
        raw_front = self.engine.base(self.engine.person)
        for t in templates:
            self.assertEqual((t.engine, t.key_source, t.samples), (biometrics.ENGINE, "local", 8))
            stored = biometrics.open_template(t)  # proyectado: no es el vector SFace original
            self.assertLess(abs(biometrics.cosine(stored, raw_front)), 0.5)
        self.assertEqual(CloudSyncTask.objects.filter(user=user, action="upsert").count(), 3)
        req = BiometricLoginRequest.objects.get(pk=rid)
        self.assertNotIn("password_hash", req.pending_data)
        self.assertEqual(CaptureOrder.objects.filter(biometric_request=req).exclude(frame_sha256="").count(), 24)
        self.assertFalse(any(f.name in ("image", "photo", "frame") for f in CaptureOrder._meta.fields))

    def test_pending_account_cannot_log_in_until_approved(self):
        self.run_terminal(self.start_register())
        r = self.client.post("/api/auth/login/", {"email": NEW_EMAIL, "password": PWD}, format="json")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["detail"], "Su cuenta está pendiente de aprobación")

        self.login()
        users = self.client.get("/api/users/?status=pending").json()
        self.assertEqual([u["email"] for u in users], [NEW_EMAIL])
        self.assertEqual(users[0]["templates"], ["front", "left_profile", "right_profile"])
        self.assertEqual(self.client.get("/api/users/counts/").json(), {"pending": 1})
        r = self.client.post(f"/api/users/{users[0]['id']}/approve/", {"role": "auditor"}, format="json")
        self.assertEqual(r.json()["status"], "active")
        r = APIClient().post("/api/auth/login/", {"email": NEW_EMAIL, "password": PWD}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["user"]["role"], "auditor")
        self.assertTrue(r.json()["user"]["face_login_enabled"])

    def test_open_registration_activates_account_immediately(self):
        with override_settings(REGISTRATION_AUTO_APPROVE=True, REGISTER_DEFAULT_ROLE="auditor"):
            self.run_terminal(self.start_register())
            user = get_user_model().objects.get(email=NEW_EMAIL)
            self.assertEqual(user.profile.status, UserProfile.Status.ACTIVE)
            self.assertFalse(user.is_staff)
            req = BiometricLoginRequest.objects.filter(email__iexact=NEW_EMAIL).latest("created_at")
            self.assertEqual(req.status, BiometricLoginRequest.Status.APPROVED)
            r = APIClient().post("/api/auth/login/", {"email": NEW_EMAIL, "password": PWD}, format="json")
            self.assertEqual(r.status_code, 200, r.content)
            self.assertEqual(r.json()["user"]["role"], "auditor")

    def test_suspended_account_loses_access_immediately(self):
        self.login(AUDITOR_EMAIL)
        self.assertEqual(self.client.get("/api/auth/me/").status_code, 200)
        admin = APIClient()
        admin.force_authenticate(self.admin)
        self.assertEqual(admin.post(f"/api/users/{self.auditor.id}/suspend/").status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me/").status_code, 401)

    def test_register_validation_and_generic_duplicate(self):
        self.assertEqual(self.start_register(consent=False).status_code, 400)
        self.assertIn("password", self.start_register(password="corta").json())
        r = self.start_register(email=AUDITOR_EMAIL)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json(), {"detail": "No se pudo iniciar el registro con esos datos"})

    def test_face_already_registered_is_rejected(self):
        self.enroll_user(self.auditor, person=7)
        self.engine.person = 7
        final = self.run_terminal(self.start_register())
        self.assertEqual(final["status"], "rejected")
        self.assertEqual(final["message"], "Rostro ya registrado")
        self.assertFalse(get_user_model().objects.filter(email=NEW_EMAIL).exists())

    def test_wrong_angle_does_not_fill_the_ring(self):
        r = self.start_register()
        rid = r.json()["request_id"]
        self.term(rid, "confirm", {"code": r.json()["code"]})
        self.engine.mode = "bad_angle"
        body = self.term(rid, "capture", {"stage": "left_profile", "seq": 1}).json()
        self.assertEqual(body, {"valid": False, "filled": 0, "required": 8, "stage_done": False,
                                "message": "<- Gire mas", "yaw": 0.0})
        self.assertEqual(self.poll("get", rid, "status").json()["message"], "← Gire más")
        for mode, text in (("no_face", "No veo su rostro"), ("many", "Solo una persona"), ("dark", "Mas luz"),
                           ("far", "Acerquese")):
            self.engine.mode = mode
            body = self.term(rid, "capture", {"stage": "left_profile", "seq": 2}).json()
            self.assertEqual((body["valid"], body["filled"], body["message"]), (False, 0, text))
            self.assertLessEqual(len(body["message"]), 21)

    def test_frames_need_an_open_order(self):
        r = self.start_register()
        rid = r.json()["request_id"]
        self.term(rid, "confirm", {"code": r.json()["code"]})
        frame = {"order_id": "00000000-0000-0000-0000-000000000000", "image": make_image(1)}
        self.assertEqual(self.poll("post", rid, "frames", frame).status_code, 409)
        self.assertEqual(self.poll("get", rid, "capture-orders").status_code, 204)
        self.camera_on = False
        self.term(rid, "capture", {"stage": "left_profile", "seq": 1})
        order = CaptureOrder.objects.get(biometric_request_id=rid)
        self.assertEqual(order.status, CaptureOrder.Status.WAITING_FRAME)
        CaptureOrder.objects.filter(pk=order.pk).update(expires_at=order.created_at)
        frame["order_id"] = str(order.id)
        self.assertEqual(self.poll("post", rid, "frames", frame).status_code, 409)
        self.browser.credentials()
        self.assertEqual(self.browser.get(self.bio_path(rid, "status"), HTTP_X_POLL_TOKEN="otro").status_code, 404)

    def test_browser_without_camera_cancels_after_five_attempts(self):
        r = self.start_register()
        rid = r.json()["request_id"]
        self.term(rid, "confirm", {"code": r.json()["code"]})
        self.camera_on = False
        for seq in range(1, 6):
            resp = self.term(rid, "capture", {"stage": "left_profile", "seq": seq})
            self.assertEqual(resp.status_code, 504)
            self.assertEqual(resp.json()["message"], "Camara no disponible")
        req = BiometricLoginRequest.objects.get(pk=rid)
        self.assertEqual((req.status, req.reason), ("rejected", "camera_unavailable"))

    def test_repeated_frame_is_rejected_as_replay(self):
        r = self.start_register()
        rid = r.json()["request_id"]
        self.term(rid, "confirm", {"code": r.json()["code"]})
        self.same_image = True
        self.term(rid, "capture", {"stage": "left_profile", "seq": 1})
        body = self.term(rid, "capture", {"stage": "left_profile", "seq": 2}).json()
        self.assertTrue(body["stage_done"])
        req = BiometricLoginRequest.objects.get(pk=rid)
        self.assertEqual((req.status, req.reason), ("rejected", "replay_suspected"))


class BiometricLoginTests(BiometricBase):
    def setUp(self):
        super().setUp()
        self.enroll_user(self.auditor, person=3)

    def test_same_person_logs_in_once(self):
        self.engine.person = 3
        r = self.start_login(AUDITOR_EMAIL)
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["steps"][0], "front")
        self.assertIn(r.json()["steps"][1], ("left_profile", "right_profile"))
        final = self.run_terminal(r)
        self.assertEqual(final["status"], "approved")
        rid = r.json()["request_id"]
        status = self.poll("get", rid, "status").json()
        self.assertEqual((status["status"], status["required"]), ("approved", 4))
        self.assertNotIn("access", status)
        done = self.poll("post", rid, "complete", {})
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual(set(done.json()), {"access", "refresh", "user"})
        self.assertEqual(done.json()["user"]["email"], AUDITOR_EMAIL)
        self.assertEqual(self.poll("post", rid, "complete", {}).status_code, 409)
        self.assertEqual(self.poll("get", rid, "status").json()["status"], "completed")
        self.assertTrue(AuditLog.objects.filter(action="auth.biometric_login", target=AUDITOR_EMAIL).exists())

    def test_different_person_is_rejected_and_counts_for_lockout(self):
        self.engine.person = 99
        r = self.start_login(AUDITOR_EMAIL)
        final = self.run_terminal(r)
        self.assertEqual(final, {"status": "rejected", "message": "No se pudo verificar", "name": ""})
        status = self.poll("get", r.json()["request_id"], "status").json()
        self.assertEqual(status["message"], "No se pudo verificar. Use su contraseña.")
        self.assertEqual(self.poll("post", r.json()["request_id"], "complete", {}).status_code, 409)
        self.assertTrue(AuditLog.objects.filter(action="auth.biometric_failed", details__reason="no_match").exists())

    def test_unknown_email_looks_the_same_and_ends_generic(self):
        self.engine.person = 3
        r = self.start_login("nadie@identia.test")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(set(r.json()), {"request_id", "poll_token", "code", "steps", "expires_in", "terminal",
                                         "code_required"})
        self.assertEqual(self.run_terminal(r)["status"], "rejected")
        status = self.poll("get", r.json()["request_id"], "status").json()
        self.assertEqual(status["message"], "No se pudo verificar. Use su contraseña.")

    def test_mfa_is_required_after_the_face(self):
        secret = pyotp.random_base32()
        UserMFA.objects.create(user=self.auditor, secret=encrypt(secret), enabled=True)
        self.engine.person = 3
        r = self.start_login(AUDITOR_EMAIL)
        self.run_terminal(r)
        rid = r.json()["request_id"]
        self.assertTrue(self.poll("post", rid, "complete", {}).json()["mfa_required"])
        self.assertEqual(self.poll("post", rid, "complete", {"otp": "000000"}).status_code, 401)
        ok = self.poll("post", rid, "complete", {"otp": pyotp.TOTP(secret).now()})
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertIn("access", ok.json())

    def test_wrong_code_three_times_and_deny(self):
        r = self.start_login(AUDITOR_EMAIL)
        rid = r.json()["request_id"]
        wrong = "00" if r.json()["code"] != "00" else "11"
        self.assertEqual(self.term(rid, "confirm", {"code": wrong}).json(), {"ok": False, "message": "Le quedan 2 intentos"})
        self.term(rid, "confirm", {"code": wrong})
        self.assertEqual(self.term(rid, "confirm", {"code": wrong}).json()["status"], "rejected")
        self.assertEqual(BiometricLoginRequest.objects.get(pk=rid).reason, "wrong_code")

        r = self.start_login(AUDITOR_EMAIL)
        rid = r.json()["request_id"]
        self.assertEqual(self.term(rid, "deny").json(), {"status": "rejected"})
        self.assertEqual(self.poll("get", rid, "status").json()["status"], "rejected")
        self.assertTrue(AuditLog.objects.filter(action="auth.biometric_denied", target=AUDITOR_EMAIL).exists())
        self.assertEqual(self.terminal_call("GET", "/api/terminal/biometric-login/next/").status_code, 204)

    def test_lockout_is_shared_with_the_password(self):
        for _ in range(4):
            self.client.post("/api/auth/login/", {"email": AUDITOR_EMAIL, "password": "mala"}, format="json")
        r = self.start_login(AUDITOR_EMAIL)
        self.term(r.json()["request_id"], "deny")
        self.assertEqual(self.start_login(AUDITOR_EMAIL).status_code, 429)
        r = self.client.post("/api/auth/login/", {"email": AUDITOR_EMAIL, "password": PWD}, format="json")
        self.assertEqual(r.status_code, 429)

    def test_cancel_from_the_panel(self):
        r = self.start_login(AUDITOR_EMAIL)
        rid = r.json()["request_id"]
        self.assertEqual(self.poll("post", rid, "cancel", {}).json(), {"status": "rejected"})
        self.assertEqual(self.terminal_call("GET", "/api/terminal/biometric-login/next/").status_code, 204)

    def test_enroll_and_remove_face(self):
        client = APIClient()
        client.force_authenticate(self.auditor)
        self.assertTrue(client.get("/api/auth/me/").json()["face_login_enabled"])
        bad = client.post("/api/auth/biometric/enroll/start/", {"password": "mala", "consent": True}, format="json")
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(client.delete("/api/auth/biometric/templates/").status_code, 204)
        self.assertFalse(client.get("/api/auth/me/").json()["face_login_enabled"])
        self.assertEqual(CloudSyncTask.objects.filter(user=self.auditor, action="delete").count(), 3)
        self.assertTrue(AuditLog.objects.filter(action="auth.biometric_removed").exists())


class TerminalSelectionTests(BiometricBase):
    def test_no_terminal_available(self):
        self.terminal.is_active = False
        self.terminal.save()
        r = self.start_login(ADMIN_EMAIL)
        self.assertEqual(r.status_code, 409)

    def test_other_terminal_does_not_receive_the_request(self):
        from .models import Terminal

        from django.utils import timezone

        other = Terminal.objects.create(name="Otra", cash_box=self.box, last_seen=timezone.now())
        with override_settings(BIOMETRIC_LOGIN_TERMINAL_ID=str(other.id)):
            self.assertEqual(self.start_login(ADMIN_EMAIL).status_code, 201)
        self.assertEqual(self.terminal_call("GET", "/api/terminal/biometric-login/next/").status_code, 204)


class TerminalPresenceTests(BiometricBase):
    def test_offline_terminal_blocks_login_and_register(self):
        from datetime import timedelta

        from django.utils import timezone

        self.terminal.last_seen = timezone.now() - timedelta(minutes=5)
        self.terminal.save(update_fields=["last_seen"])
        login = self.start_login(AUDITOR_EMAIL)
        self.assertEqual(login.status_code, 409)
        self.assertEqual(login.json()["code"], "terminal_offline")
        self.assertIn("Wokwi", login.json()["detail"])
        reg = self.start_register()
        self.assertEqual(reg.status_code, 409)
        self.assertEqual(reg.json()["code"], "terminal_offline")

    def test_phase_before_and_after_the_terminal_takes_the_request(self):
        r = self.start_login(AUDITOR_EMAIL)
        self.assertEqual(r.status_code, 201, r.content)
        rid = r.json()["request_id"]
        before = self.poll("get", rid, "status").json()
        self.assertEqual(before["phase"], "waiting_terminal")
        self.assertGreater(before["seconds_left"], 0)
        self.assertTrue(before["terminal"]["online"])
        self.assertEqual(before["terminal"]["name"], self.terminal.name)
        self.assertNotIn("id", before["terminal"])
        nxt = self.terminal_call("GET", "/api/terminal/biometric-login/next/")
        self.assertEqual(nxt.status_code, 200)
        self.assertEqual(set(nxt.json()), {"request_id", "purpose", "steps", "expires_in", "confirmed"})
        self.assertFalse(nxt.json()["confirmed"])
        after = self.poll("get", rid, "status").json()
        self.assertEqual(after["phase"], "waiting_code")
        self.assertFalse(BiometricLoginRequest.objects.get(pk=rid).terminal_seen_at is None)

    def test_terminal_without_keypad_confirms_on_pickup(self):
        with override_settings(BIOMETRIC_REQUIRE_CODE=False):
            r = self.start_login(AUDITOR_EMAIL)
            self.assertEqual(r.status_code, 201, r.content)
            self.assertFalse(r.json()["code_required"])
            rid = r.json()["request_id"]
            nxt = self.terminal_call("GET", "/api/terminal/biometric-login/next/")
            self.assertEqual(nxt.status_code, 200)
            self.assertTrue(nxt.json()["confirmed"])
            self.assertEqual(BiometricLoginRequest.objects.get(pk=rid).status, BiometricLoginRequest.Status.CONFIRMED)
            self.assertEqual(self.poll("get", rid, "status").json()["phase"], "capturing")
            # Ya no aparece como pendiente para la terminal
            self.assertEqual(self.terminal_call("GET", "/api/terminal/biometric-login/next/").status_code, 204)

    def test_public_terminal_status_hides_ids_and_secrets(self):
        r = self.browser.get("/api/terminal-status/")
        self.assertEqual(r.status_code, 200, r.content)
        body = r.json()
        self.assertEqual(set(body), {"online", "name", "last_seen_seconds"})
        self.assertTrue(body["online"])
        self.assertEqual(body["name"], self.terminal.name)
        self.assertIsInstance(body["last_seen_seconds"], int)
        self.assertLess(body["last_seen_seconds"], 120)
        raw = r.content.decode()
        self.assertNotIn(str(self.terminal.id), raw)
        self.terminal.last_seen = None
        self.terminal.save(update_fields=["last_seen"])
        off = self.browser.get("/api/terminal-status/").json()
        self.assertFalse(off["online"])
        self.assertIsNone(off["last_seen_seconds"])


class CloudSyncTests(BiometricBase):
    def test_sync_uploads_encrypted_record_and_retries(self):
        self.enroll_user(self.auditor, person=5)
        s3 = mock.Mock()
        with override_settings(BIOMETRIC_BUCKET="identia-biometria"):
            from .cloud_sync import run_pending

            self.assertEqual(run_pending(client=s3), (3, 0))
            body = s3.put_object.call_args.kwargs["Body"].decode()
            self.assertIn("ciphertext", body)
            self.assertEqual(s3.put_object.call_args.kwargs["ServerSideEncryption"], "aws:kms")
            self.assertTrue(s3.put_object.call_args.kwargs["Key"].startswith("plantillas/user/"))

            BiometricTemplate.objects.filter(user=self.auditor).delete()
            CloudSyncTask.objects.create(user=self.auditor, object_key="plantillas/x.json", action="delete")
            s3.delete_object.side_effect = RuntimeError("sin red")
            self.assertEqual(run_pending(client=s3), (0, 0))
            task = CloudSyncTask.objects.get(object_key="plantillas/x.json")
            self.assertEqual((task.status, task.attempts), ("pending", 1))

    def test_command_without_bucket(self):
        out = io.StringIO()
        call_command("sync_cloud", stdout=out)
        self.assertIn("BIOMETRIC_BUCKET", out.getvalue())


class FaceGeometryTests(BiometricBase):
    def test_yaw_sign_and_corrections(self):
        # Imagen sin espejo: si la nariz queda a la derecha del centro de los ojos, la persona giró a SU izquierda.
        left = [100, 100, 160, 100, 150, 130, 0, 0, 0, 0]
        self.assertLess(biometrics.estimate_yaw(left), -20)
        self.assertEqual(biometrics.angle_message("left_profile", 0), "← Gire más")
        self.assertEqual(biometrics.angle_message("left_profile", -55), "Gire menos →")
        self.assertEqual(biometrics.angle_message("left_profile", -30), "")
        self.assertEqual(biometrics.angle_message("front", 25), "Mire de frente")
        self.assertEqual(biometrics.to_terminal_text("Gire menos →"), "Gire menos ->")

    def test_projection_keeps_similarity_but_changes_the_vector(self):
        v = np.random.default_rng(1).standard_normal(128)
        a = biometrics.project(v, "user", "1", "n1")
        b = biometrics.project(v, "user", "1", "n2")
        self.assertAlmostEqual(float(np.linalg.norm(a)), 1.0, places=6)
        self.assertLess(abs(biometrics.cosine(a, b)), 0.5)

    def test_real_detector_reports_no_face(self):
        if not biometrics.model_path("yunet").exists():
            self.skipTest("modelos no descargados")
        jpeg = biometrics.decode_frame(make_image(3))
        self.assertEqual(REAL_ANALYZE(jpeg, "front").message, "No veo su rostro")


class PanelWithdrawalTests(BiometricBase):
    """Retiro pedido en el panel: solo se ejecuta si la terminal verifica el rostro de quien lo pidió."""

    def start_withdrawal(self, amount="15000", category="petty", user=None):
        client = APIClient()
        client.force_authenticate(user or self.admin)
        r = client.post("/api/movements/withdraw/start/", {"amount": amount, "category": category,
                                                           "note": "Compra de café"}, format="json")
        if r.status_code == 201:
            self.poll_token = r.json()["poll_token"]
        return r

    def test_matching_face_approves_debits_balance_and_opens_drawer(self):
        from .models import CashMovement, FaceVerification
        self.enroll_user(self.admin, person=7)
        self.box.refresh_from_db()
        before = self.box.balance
        r = self.start_withdrawal()
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["movement"]["status"], "pending_requester")
        nxt = self.terminal_call("GET", "/api/terminal/biometric-login/next/").json()
        self.assertEqual((nxt["purpose"], nxt["amount"]), ("withdraw", "15000"))
        self.assertEqual(nxt["steps"][0], "front")
        final = self.run_terminal(r)
        self.assertEqual(final["status"], "approved")
        self.assertTrue(final["open_drawer"])
        self.assertEqual(final["amount"], "15000")
        movement = CashMovement.objects.get(pk=r.json()["movement"]["id"])
        self.assertEqual(movement.status, "approved")
        self.assertEqual(movement.created_by_user, self.admin)
        self.assertIsNotNone(movement.sequence)
        self.box.refresh_from_db()
        self.assertEqual(self.box.balance, before - 15000)
        fv = FaceVerification.objects.get(movement=movement)
        self.assertTrue(fv.matched)
        self.assertEqual(fv.user, self.admin)
        status = self.poll("get", r.json()["request_id"], "status").json()
        self.assertEqual(status["movement"]["status"], "approved")
        self.assertIn("Retiro autorizado", status["message"])
        listed = APIClient()
        listed.force_authenticate(self.admin)
        row = listed.get("/api/movements/").json()["results"][0]
        self.assertEqual(row["id"], str(movement.id))
        self.assertTrue(row["requester_name"])

    def test_other_face_rejects_and_balance_does_not_change(self):
        from .models import CashMovement
        self.enroll_user(self.admin, person=7)
        self.box.refresh_from_db()
        before = self.box.balance
        r = self.start_withdrawal()
        self.engine.person = 99
        final = self.run_terminal(r)
        self.assertEqual(final["status"], "rejected")
        self.assertFalse(final["open_drawer"])
        movement = CashMovement.objects.get(pk=r.json()["movement"]["id"])
        self.assertEqual((movement.status, movement.reason), ("rejected", "no_match"))
        self.assertIsNone(movement.sequence)
        self.box.refresh_from_db()
        self.assertEqual(self.box.balance, before)
        self.assertIn("no coincidió", self.poll("get", r.json()["request_id"], "status").json()["message"])

    def test_requires_registered_face_admin_role_and_balance(self):
        self.assertEqual(self.start_withdrawal().json()["code"], "no_face")
        self.assertEqual(self.start_withdrawal(user=self.auditor).status_code, 403)
        self.enroll_user(self.admin, person=7)
        self.assertEqual(self.start_withdrawal(amount="999999").json()["code"], "insufficient")
        self.assertEqual(self.start_withdrawal(amount="-5").status_code, 400)
        self.assertEqual(self.start_withdrawal(category="nada").status_code, 400)

    def test_cancel_in_panel_cancels_the_movement(self):
        from .models import CashMovement
        self.enroll_user(self.admin, person=7)
        r = self.start_withdrawal()
        self.poll("post", r.json()["request_id"], "cancel", {})
        movement = CashMovement.objects.get(pk=r.json()["movement"]["id"])
        self.assertEqual((movement.status, movement.reason), ("rejected", "cancelled"))


class BiometricAnalysisTests(BiometricBase):
    def test_dashboard_reports_attempts_times_and_captures(self):
        self.enroll_user(self.admin, person=7)
        r = self.start_login(self.admin.email)
        self.engine.person = 99  # otra cara: el login falla
        self.run_terminal(r)
        client = APIClient()
        client.force_authenticate(self.admin)
        d = client.get("/api/analysis/?days=30").json()
        k = d["kpis"]
        self.assertEqual((k["attempts"], k["ok"], k["fail"]), (2, 1, 1))
        self.assertEqual(d["reasons"][0]["label"], "Rostro no coincide")
        self.assertIsNotNone(k["median_total_s"])
        self.assertIsNotNone(k["median_capture_s"])
        self.assertGreater(k["captures_valid"], 0)
        self.assertEqual(len(d["attempts"]), 2)
        self.assertTrue(d["by_stage"])
        self.assertIsNotNone(BiometricLoginRequest.objects.get(pk=r.json()["request_id"]).decided_at)


class KmsOutageTests(BiometricBase):
    """Si vence la sesión de AWS, el registro no se queda verificando y la terminal no repite las etapas."""

    def _broken_kms(self):
        class Broken:
            def generate_data_key(self, **kw):
                raise RuntimeError("LoginRefreshRequired")

            def decrypt(self, **kw):
                raise RuntimeError("LoginRefreshRequired")
        return mock.patch.object(biometrics, "_kms", lambda: Broken())

    @override_settings(BIOMETRIC_KMS_KEY_ID="arn:aws:kms:us-east-1:000000000000:key/test", BIOMETRIC_KMS_FALLBACK=True)
    def test_register_falls_back_to_local_key_when_kms_is_down(self):
        with self._broken_kms():
            r = self.start_register()
            final = self.run_terminal(r)
        self.assertEqual(final["status"], "registered_pending")
        user = get_user_model().objects.get(email=NEW_EMAIL)
        self.assertEqual(set(BiometricTemplate.objects.filter(user=user).values_list("key_source", flat=True)),
                         {"local"})

    @override_settings(BIOMETRIC_KMS_KEY_ID="arn:aws:kms:us-east-1:000000000000:key/test", BIOMETRIC_KMS_FALLBACK=False)
    def test_without_fallback_the_request_is_rejected_with_a_clear_reason(self):
        with self._broken_kms():
            r = self.start_register()
            final = self.run_terminal(r)
        self.assertEqual(final["status"], "rejected")
        self.assertEqual(final["message"], "Nube no disponible")
        status = self.poll("get", r.json()["request_id"], "status").json()
        self.assertEqual(status["reason"], "kms_unavailable")
        self.assertEqual(status["phase"], "done")
        self.assertFalse(get_user_model().objects.filter(email=NEW_EMAIL).exists())
