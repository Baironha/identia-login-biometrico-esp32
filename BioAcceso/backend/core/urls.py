from django.urls import path
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenRefreshView

from . import views
from . import views_biometric as bio

router = DefaultRouter()
router.register("employees", views.EmployeeViewSet, basename="employee")
router.register("cashboxes", views.CashBoxViewSet, basename="cashbox")
router.register("terminals", views.TerminalViewSet, basename="terminal")
router.register("movements", views.CashMovementViewSet, basename="movement")
router.register("counts", views.CashCountViewSet, basename="count")
router.register("alerts", views.AlertViewSet, basename="alert")
router.register("audit", views.AuditLogViewSet, basename="audit")

urlpatterns = [
    # Autenticación
    path("auth/login/", views.LoginView.as_view()),
    path("auth/refresh/", TokenRefreshView.as_view()),
    path("auth/logout/", views.LogoutView.as_view()),
    path("auth/me/", views.MeView.as_view()),
    path("auth/mfa/setup/", views.MFASetupView.as_view()),
    path("auth/mfa/verify/", views.MFAVerifyView.as_view()),
    path("auth/register/start/", bio.RegisterStartView.as_view()),
    path("terminal-status/", bio.TerminalPresenceView.as_view()),
    # Login y enrolamiento con el rostro (el navegador solo responde a órdenes del ESP32)
    path("auth/biometric/start/", bio.BiometricStartView.as_view()),
    path("auth/biometric/enroll/start/", bio.BiometricEnrollStartView.as_view()),
    path("auth/biometric/templates/", bio.BiometricTemplatesView.as_view()),
    path("movements/withdraw/start/", bio.WithdrawalStartView.as_view()),
    path("auth/biometric/<uuid:pk>/status/", bio.BiometricStatusView.as_view()),
    path("auth/biometric/<uuid:pk>/capture-orders/", bio.BiometricCaptureOrdersView.as_view()),
    path("auth/biometric/<uuid:pk>/frames/", bio.BiometricFramesView.as_view()),
    path("auth/biometric/<uuid:pk>/complete/", bio.BiometricCompleteView.as_view()),
    path("auth/biometric/<uuid:pk>/cancel/", bio.BiometricCancelView.as_view()),
    # Panel
    path("stats/", views.stats),
    path("analysis/", views.analysis_view),
    path("ledger/verify/", views.ledger_verify),
    path("users/", bio.UsersView.as_view()),
    path("users/counts/", bio.UserCountsView.as_view()),
    path("users/<int:pk>/approve/", bio.UserActionView.as_view(action="approve")),
    path("users/<int:pk>/reject/", bio.UserActionView.as_view(action="reject")),
    path("users/<int:pk>/suspend/", bio.UserActionView.as_view(action="suspend")),
    path("cloud-sync/", bio.CloudSyncSummaryView.as_view()),
    # Terminales ESP32 (firma HMAC)
    path("terminal/heartbeat/", views.TerminalHeartbeatView.as_view()),
    path("terminal/movements/", views.TerminalMovementCreateView.as_view()),
    path("terminal/movements/<uuid:pk>/", views.TerminalMovementStatusView.as_view()),
    path("terminal/movements/<uuid:pk>/capture/", views.TerminalMovementCaptureView.as_view()),
    path("terminal/movements/<uuid:pk>/cancel/", views.TerminalMovementCancelView.as_view()),
    path("terminal/counts/", views.TerminalCountStartView.as_view()),
    path("terminal/counts/<uuid:pk>/capture/", views.TerminalCountCaptureView.as_view()),
    path("camera/orders/", views.CameraOrdersView.as_view()),
    path("camera/frames/", views.CameraFramesView.as_view()),
    path("camera/state/", views.CameraStateView.as_view()),
    path("camera/counts/", views.CameraCountStartView.as_view()),
    path("terminal/biometric-login/next/", bio.TerminalBiometricNextView.as_view()),
    path("terminal/biometric-login/<uuid:pk>/", bio.TerminalBiometricStatusView.as_view()),
    path("terminal/biometric-login/<uuid:pk>/confirm/", bio.TerminalBiometricConfirmView.as_view()),
    path("terminal/biometric-login/<uuid:pk>/deny/", bio.TerminalBiometricDenyView.as_view()),
    path("terminal/biometric-login/<uuid:pk>/capture/", bio.TerminalBiometricCaptureView.as_view()),
] + router.urls
