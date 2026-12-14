"""Exporta los movimientos de efectivo a CSV para el análisis de datos (sin datos biométricos)."""
import csv
import json
import sys

from django.core.management.base import BaseCommand

from core.models import CashMovement

COLUMNS = [
    "id", "created_at", "kind", "status", "reason", "cash_box", "amount", "category", "requester_id",
    "requester_role", "approver_id", "requires_dual", "risk_score", "risk_flags", "latency_ms", "capture_source",
    "direction", "dual_threshold",
]


class Command(BaseCommand):
    help = "Exporta movimientos de efectivo a CSV"

    def add_arguments(self, parser):
        parser.add_argument("--output", default="-")

    def handle(self, *args, **opts):
        out = sys.stdout if opts["output"] == "-" else open(opts["output"], "w", newline="", encoding="utf-8")
        w = csv.writer(out)
        w.writerow(COLUMNS)
        qs = CashMovement.objects.select_related("cash_box", "requester").order_by("created_at")
        for m in qs.iterator():
            w.writerow([
                m.id, m.created_at.isoformat(), m.kind, m.status, m.reason, m.cash_box.name, f"{m.amount:.2f}",
                m.category, m.requester_id or (f"u{m.created_by_user_id}" if m.created_by_user_id and m.kind == "withdrawal" else ""), m.requester.role if m.requester else "", m.approver_id or "",
                int(m.requires_dual), m.risk_score, json.dumps(m.risk_flags, ensure_ascii=False),
                m.latency_ms if m.latency_ms is not None else "", m.capture_source,
                m.direction, f"{m.cash_box.dual_threshold:.2f}",
            ])
        if out is not sys.stdout:
            out.close()
