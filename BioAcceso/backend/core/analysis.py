"""Análisis de datos del proyecto (página "Análisis" del panel).

Pregunta: ¿qué patrones de retiro de efectivo indican robo interno o fraude, y cuánto dinero
representan? Todo se calcula con los movimientos guardados en la base de datos; ninguna
conclusión se escribe a mano. Es la misma lógica que analisis/analisis_movimientos.py
(que genera los gráficos en PNG), pero en vivo y en el panel.
"""
import statistics
from collections import Counter, defaultdict
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .models import CashCount, CashMovement, FaceVerification
from .risk import EXPLANATIONS

M = CashMovement
ALERT_MIN = 60
FRAUD_REASONS = {M.Reason.HIGH_RISK, M.Reason.SAME_PERSON}
SIMULATED = "simulacion"
CASH_FLAG = "faltantes_previos"  # marca a toda la caja, no a la persona: no es una señal de conducta
FLAG_SHORT = {
    "fuera_de_horario": "Fuera de horario", "fin_de_semana": "Fin de semana", "monto_atipico": "Monto atípico",
    "fraccionamiento": "Fraccionamiento", "rafaga": "Ráfaga de retiros", "cerca_limite_diario": "Cerca del límite diario",
    "faltantes_previos": "Faltantes previos en la caja", "monto_redondo_repetido": "Monto repetido",
}
CATEGORY = dict(M.Category.choices)
REASON = dict(M.Reason.choices)


def _f(v):
    return float(v or 0)


def _colones(v):
    return f"₡{v:,.0f}".replace(",", ".")


def _person(m):
    if m.requester_id:
        return m.requester.full_name
    if m.created_by_user_id:
        from .serializers import user_display_name
        return user_display_name(m.created_by_user)
    return "Sin identificar"


def _off_hours(hour):
    open_h, close_h = settings.BUSINESS_HOURS
    return not (open_h <= hour < close_h)


def build(days=60):
    now = timezone.now()
    since = now - timedelta(days=days)
    movements = list(
        M.objects.filter(created_at__gte=since)
        .select_related("requester", "created_by_user", "cash_box").order_by("created_at")
    )
    withdrawals = [m for m in movements if m.kind == M.Kind.WITHDRAWAL]
    approved = [m for m in withdrawals if m.status == M.Status.APPROVED]
    total = sum(_f(m.amount) for m in approved)
    pct = (lambda part: round(part * 100 / total, 1) if total else 0.0)

    # 1) ¿Cuándo sale el dinero?
    by_hour = [{"hour": h, "amount": 0.0, "count": 0, "off_hours": _off_hours(h)} for h in range(24)]
    for m in approved:
        slot = by_hour[timezone.localtime(m.created_at).hour]
        slot["amount"] += _f(m.amount)
        slot["count"] += 1
    off = [m for m in approved if _off_hours(timezone.localtime(m.created_at).hour)]
    off_amount = sum(_f(m.amount) for m in off)
    off_people = Counter(_person(m) for m in off)

    # 2) Montos frente al umbral de doble autorización (fraccionamiento)
    thresholds = [_f(m.cash_box.dual_threshold) for m in withdrawals]
    threshold = statistics.mode(thresholds) if thresholds else 30000.0
    low = threshold * 0.7
    top = max([_f(m.amount) for m in withdrawals] + [threshold * 1.5])
    width = max(1000.0, round(top / 30 / 1000) * 1000)
    bins = defaultdict(int)
    for m in withdrawals:
        bins[int(_f(m.amount) // width)] += 1
    histogram = [{"from": i * width, "to": (i + 1) * width, "count": bins.get(i, 0),
                  "zone": low <= i * width < threshold or low < (i + 1) * width <= threshold}
                 for i in range(int(top // width) + 1)]
    zone = [m for m in withdrawals if low <= _f(m.amount) < threshold]
    flagged = [m for m in zone if "fraccionamiento" in (m.risk_flags or [])]
    episode_ids = set()
    for f in flagged:
        for z in zone:
            if _person(z) == _person(f) and f.created_at - timedelta(minutes=60) <= z.created_at <= f.created_at:
                episode_ids.add(z.id)
    episode = [m for m in zone if m.id in episode_ids]
    episode_out = [m for m in episode if m.status == M.Status.APPROVED]

    # 3) ¿Quién retira más de lo normal?
    per = defaultdict(lambda: {"amount": 0.0, "count": 0, "flags": 0})
    for m in approved:
        p = per[_person(m)]
        p["amount"] += _f(m.amount)
        p["count"] += 1
        p["flags"] += len([f for f in (m.risk_flags or []) if f != CASH_FLAG])
    amounts = [p["amount"] for p in per.values()]
    mean = statistics.mean(amounts) if amounts else 0.0
    std = statistics.pstdev(amounts) if len(amounts) > 1 else 0.0
    people = sorted(({"name": k, **v, "z": round((v["amount"] - mean) / std, 2) if std else 0.0}
                     for k, v in per.items()), key=lambda r: -r["amount"])
    outlier = max(people, key=lambda r: r["z"]) if people else None
    for r in people:
        r["outlier"] = bool(outlier and r["name"] == outlier["name"] and r["z"] >= 1)

    # 4) ¿Qué señal del motor de riesgo toca más dinero? (variable más relevante)
    flag_stats = defaultdict(lambda: {"count": 0, "amount": 0.0})
    for m in approved:
        for f in m.risk_flags or []:
            flag_stats[f]["count"] += 1
            flag_stats[f]["amount"] += _f(m.amount)
    flags = sorted(({"flag": f, "label": FLAG_SHORT.get(f, f), "explanation": EXPLANATIONS.get(f, f),
                     "behavior": f != CASH_FLAG, **v} for f, v in flag_stats.items()), key=lambda r: -r["amount"])
    behavior_flags = [f for f in flags if f["behavior"]]
    risky = [m for m in approved if any(f != CASH_FLAG for f in (m.risk_flags or []))]
    risky_amount = sum(_f(m.amount) for m in risky)

    # 5) Alertas, bloqueos y faltantes en el tiempo
    alerts = [m for m in withdrawals if m.risk_score >= ALERT_MIN or m.reason in FRAUD_REASONS]
    blocked = [m for m in withdrawals if m.status == M.Status.REJECTED and m.reason in FRAUD_REASONS]
    shortages = list(CashCount.objects.filter(created_at__gte=since, difference__lt=0).order_by("created_at"))
    shortage_amount = sum(-_f(c.difference) for c in shortages)
    timeline = (
        [{"at": m.created_at, "amount": _f(m.amount), "type": "alerta", "score": m.risk_score,
          "person": _person(m)} for m in alerts]
        + [{"at": c.created_at, "amount": -_f(c.difference), "type": "faltante", "score": None, "person": None}
           for c in shortages]
    )
    timeline.sort(key=lambda r: r["at"])

    # 6) Experiencia de usuario de la verificación facial
    checks = list(FaceVerification.objects.filter(movement__created_at__gte=since, step="requester")
                  .values_list("matched", "reason"))
    matched = sum(1 for ok, _ in checks if ok)
    face_reasons = Counter(REASON.get(r, r) for ok, r in checks if not ok)
    latencies = sorted(m.latency_ms for m in withdrawals if m.latency_ms)
    p95 = latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))] if latencies else None
    abandoned = sum(1 for m in withdrawals if m.status in (M.Status.EXPIRED, M.Status.CANCELLED))
    rejected = Counter(REASON.get(m.reason, m.reason) for m in withdrawals if m.status == M.Status.REJECTED)
    dual = sum(1 for m in approved if m.approver_id)

    # Categorías (comportamiento)
    cats = Counter()
    for m in approved:
        cats[m.category] += _f(m.amount)
    by_category = [{"category": c, "label": CATEGORY.get(c, c), "amount": a, "pct": pct(a)}
                   for c, a in cats.most_common()]
    peak = max(by_hour, key=lambda h: h["amount"]) if approved else None

    simulated = sum(1 for m in movements if m.capture_source == SIMULATED)
    kpis = {
        "approved_count": len(approved), "approved_amount": total,
        "risky_count": len(risky), "risky_amount": risky_amount, "risky_pct": pct(risky_amount),
        "split_episodes": len(flagged), "split_withdrawals": len(episode),
        "split_amount": sum(_f(m.amount) for m in episode), "split_out": sum(_f(m.amount) for m in episode_out),
        "zone_count": len([m for m in zone if m.status == M.Status.APPROVED]),
        "off_hours_count": len(off), "off_hours_amount": off_amount, "off_hours_pct": pct(off_amount),
        "shortages_count": len(shortages), "shortages_amount": shortage_amount,
        "alerts_count": len(alerts), "blocked_count": len(blocked),
        "dual_rate": round(dual * 100 / len(approved), 1) if approved else 0.0,
    }

    conclusions = []
    if approved:
        conclusions.append(
            f"{_colones(risky_amount)} ({kpis['risky_pct']}% de lo retirado) salieron en {len(risky)} retiros "
            "con al menos una señal de conducta de riesgo.")
    if flagged:
        conclusions.append(
            f"Fraccionamiento: {len(flagged)} episodios en los que se partió un monto grande en {len(episode)} retiros "
            f"justo debajo del umbral de {_colones(threshold)}, por {_colones(kpis['split_amount'])}.")
    if outlier and outlier["z"] >= 1:
        conclusions.append(
            f"{outlier['name']} retiró {_colones(outlier['amount'])} en {outlier['count']} retiros: "
            f"{outlier['z']:+.1f} desviaciones estándar sobre el promedio del equipo ({_colones(mean)}).")
    if off:
        who, n = off_people.most_common(1)[0]
        conclusions.append(
            f"Fuera de horario salieron {_colones(off_amount)} ({kpis['off_hours_pct']}%) en {len(off)} retiros; "
            f"{n} de ellos ({round(n * 100 / len(off))}%) son de {who}.")
    if shortages:
        conclusions.append(f"Los arqueos encontraron {len(shortages)} faltantes por {_colones(shortage_amount)}.")

    reflections = {
        "variable": (f"«{behavior_flags[0]['label']}» es la señal de conducta que más dinero toca "
                     f"({_colones(behavior_flags[0]['amount'])} en {behavior_flags[0]['count']} retiros)."
                     if behavior_flags else "Aún no hay señales de riesgo suficientes."),
        "learned": [t for t in [
            f"La hora con más dinero retirado es {peak['hour']}:00–{peak['hour']}:59 ({_colones(peak['amount'])})."
            if peak else "",
            f"El concepto principal es «{by_category[0]['label']}» ({by_category[0]['pct']}% del dinero)."
            if by_category else "",
            f"La verificación facial acepta al {round(matched * 100 / len(checks))}% de las personas al primer intento"
            + (f" y tarda una mediana de {statistics.median(latencies) / 1000:.1f} s." if latencies else ".")
            if checks else "",
            f"{abandoned} retiros se abandonaron o cancelaron antes de terminar." if abandoned else "",
        ] if t],
        "interface": [
            "Mostrar cuánto le queda del límite diario antes de pedir el rostro.",
            "Si el monto cae entre el 70% y el 100% del umbral, avisar «requiere supervisor» antes de capturar.",
            "Fuera de horario, pedir siempre un segundo rostro (hoy solo suma puntos de riesgo).",
        ],
        "automate": [
            "Bloqueo temporal y aviso (SNS/correo) al acumular dos alertas de fraccionamiento.",
            "Umbral de doble autorización dinámico según los faltantes recientes de la caja.",
            "Arqueo sorpresa sugerido automáticamente después de una alerta alta.",
        ],
    }

    return {
        "question": "¿Qué patrones de retiro de efectivo indican robo interno o fraude, y cuánto dinero representan?",
        "days": days,
        "period": {"from": since, "to": now},
        "sample": {"movements": len(movements), "withdrawals": len(withdrawals), "simulated": simulated,
                   "real": len(movements) - simulated, "people": len(per),
                   "cash_boxes": len({m.cash_box_id for m in movements})},
        "kpis": kpis,
        "threshold": threshold,
        "by_hour": by_hour,
        "histogram": histogram,
        "people": people[:12],
        "people_mean": mean,
        "flags": flags,
        "by_category": by_category,
        "timeline": timeline[-200:],
        "face": {"checks": len(checks), "matched": matched,
                 "success_rate": round(matched * 100 / len(checks), 1) if checks else None,
                 "reasons": [{"label": k, "n": v} for k, v in face_reasons.most_common()],
                 "latency_median_ms": statistics.median(latencies) if latencies else None,
                 "latency_p95_ms": p95, "abandoned": abandoned,
                 "rejected": [{"label": k, "n": v} for k, v in rejected.most_common()]},
        "conclusions": conclusions,
        "reflections": reflections,
    }



# --------------------------------------------------------------------------
# Login biométrico con el ESP32 (registro, login y enrolamiento)
# --------------------------------------------------------------------------
PURPOSE_LABEL = {"login": "Login", "register": "Registro", "enroll": "Registrar rostro", "withdraw": "Autorizar retiro"}
BIO_REASON_LABEL = {
    "no_match": "Rostro no coincide", "timeout": "Se venció el tiempo", "cancelled": "Cancelado por la persona",
    "camera_unavailable": "Cámara sin permiso o apagada", "face_already_registered": "Rostro ya registrado",
    "email_taken": "Correo ya registrado", "replay_suspected": "Imagen repetida (posible foto)",
    "superseded": "Reemplazada por otra solicitud", "unavailable": "Servicio facial no disponible",
    "wrong_code": "Código incorrecto", "denied": "Rechazada en la terminal", "high_risk": "Riesgo alto",
    "insufficient": "Saldo insuficiente",
    "kms_unavailable": "Llave de cifrado en AWS no disponible",
}


STAGE_LABEL = {"left_profile": "Perfil izquierdo", "right_profile": "Perfil derecho", "front": "Frente"}


def _median(values):
    return round(statistics.median(values), 1) if values else None


def _seconds(a, b):
    return (b - a).total_seconds() if a and b else None


def build_esp32(days=60):
    """Datos que recolecta el ESP32: intentos, aciertos y fallos, tiempos, capturas y telemetría."""
    from .models import BiometricLoginRequest as Req, CaptureOrder, TerminalTelemetry

    now = timezone.now()
    since = now - timedelta(days=days)
    reqs = list(Req.objects.filter(created_at__gte=since).exclude(status__in=Req.ACTIVE).order_by("created_at"))
    ok_status = {Req.Status.APPROVED, Req.Status.COMPLETED, Req.Status.REGISTERED_PENDING}
    orders = list(CaptureOrder.objects.filter(biometric_request__in=[r.id for r in reqs]).values(
        "biometric_request_id", "created_at", "answered_at", "status", "result", "stage", "terminal_rtt_ms"))
    by_req = defaultdict(list)
    for o in orders:
        by_req[o["biometric_request_id"]].append(o)

    days_map, by_hour = {}, [{"hour": h, "ok": 0, "fail": 0} for h in range(24)]
    by_purpose = defaultdict(lambda: {"ok": 0, "fail": 0})
    reasons, attempts, totals, pickups = Counter(), [], [], []
    for i, r in enumerate(reqs, 1):
        good = r.status in ok_status
        key = "ok" if good else "fail"
        local = timezone.localtime(r.created_at)
        day = days_map.setdefault(local.date(), {"day": local.strftime("%d/%m"), "ok": 0, "fail": 0})
        day[key] += 1
        by_hour[local.hour][key] += 1
        by_purpose[r.purpose][key] += 1
        if not good:
            reasons[BIO_REASON_LABEL.get(r.reason, r.reason or "Otro")] += 1
        end = r.decided_at or max((o["answered_at"] or o["created_at"] for o in by_req.get(r.id, [])), default=None)
        total = _seconds(r.created_at, end)
        pickup = _seconds(r.created_at, r.terminal_seen_at)
        if total is not None and total >= 0:
            totals.append(total)
            attempts.append({"n": i, "seconds": round(total, 1), "ok": good,
                             "label": PURPOSE_LABEL.get(r.purpose, r.purpose)})
        if pickup is not None and pickup >= 0:
            pickups.append(pickup)

    stage = defaultdict(lambda: {"valid": 0, "invalid": 0})
    corrections, capture_times, rtts = Counter(), [], []
    expired = 0
    for o in orders:
        res = o["result"] or {}
        if o["status"] == CaptureOrder.Status.EXPIRED:
            expired += 1
            continue
        if o["status"] != CaptureOrder.Status.DONE:
            continue
        st = stage[o["stage"]]
        if res.get("valid"):
            st["valid"] += 1
        else:
            st["invalid"] += 1
            corrections[res.get("message") or "Imagen no válida"] += 1
        t = _seconds(o["created_at"], o["answered_at"])
        if t is not None and t >= 0:
            capture_times.append(t)
        if o["terminal_rtt_ms"]:
            rtts.append(o["terminal_rtt_ms"])

    tele = list(TerminalTelemetry.objects.filter(created_at__gte=since).order_by("created_at")
                .values("created_at", "rssi", "temperature", "rtt_ms", "free_heap"))
    rtts += [t["rtt_ms"] for t in tele if t["rtt_ms"]]
    rssi = [t["rssi"] for t in tele if t["rssi"] is not None]
    temps = [t["temperature"] for t in tele if t["temperature"] is not None]
    step = max(1, len(tele) // 200)
    telemetry = [{"t": timezone.localtime(t["created_at"]).strftime("%d/%m %H:%M"), "rssi": t["rssi"],
                  "temperature": t["temperature"], "rtt_ms": t["rtt_ms"]} for t in tele[::step]]

    total_n = len(reqs)
    ok = sum(v["ok"] for v in by_purpose.values())
    valid = sum(v["valid"] for v in stage.values())
    invalid = sum(v["invalid"] for v in stage.values())
    return {
        "question": "¿Qué tan rápido y confiable es el acceso guiado por el ESP32, y por qué falla?",
        "days": days,
        "kpis": {
            "attempts": total_n, "ok": ok, "fail": total_n - ok,
            "success_rate": round(ok * 100 / total_n, 1) if total_n else None,
            "median_total_s": _median(totals), "median_pickup_s": _median(pickups),
            "median_capture_s": _median(capture_times),
            "captures": valid + invalid + expired, "captures_valid": valid, "captures_invalid": invalid,
            "captures_expired": expired,
            "first_try_rate": round(valid * 100 / (valid + invalid), 1) if valid + invalid else None,
            "rssi_avg": round(statistics.mean(rssi)) if rssi else None,
            "temperature_avg": round(statistics.mean(temps), 1) if temps else None,
            "rtt_median_ms": round(statistics.median(rtts)) if rtts else None,
            "heartbeats": len(tele),
        },
        "by_day": [days_map[d] for d in sorted(days_map)],
        "by_hour": by_hour,
        "by_purpose": [{"label": PURPOSE_LABEL.get(k, k), **v} for k, v in by_purpose.items()],
        "attempts": attempts[-60:],
        "reasons": [{"label": k, "n": v} for k, v in reasons.most_common()],
        "corrections": [{"label": k, "n": v} for k, v in corrections.most_common(8)],
        "by_stage": [{"label": STAGE_LABEL.get(k, k), **stage[k]} for k in ("left_profile", "right_profile", "front")
                     if k in stage],
        "telemetry": telemetry,
    }
