"""Libro inalterable: cadena de hashes HMAC-SHA256 sobre los movimientos aprobados.

Cada movimiento aprobado recibe un número de secuencia, el hash del anterior y
su propio hash. Si alguien cambia un monto directamente en MySQL, la cadena se
rompe en ese eslabón y verify() lo detecta. Como el hash usa una llave guardada
en Secrets Manager, tampoco basta con recalcular los hashes en la base de datos.
"""
from datetime import timezone as dt_timezone

from .security import ledger_hash

GENESIS = "0" * 64


def _money(v):
    return f"{v:.2f}" if v is not None else ""


def _when(v):
    return v.astimezone(dt_timezone.utc).isoformat() if v else ""


def canonical(m) -> str:
    """Texto estable que se firma; incluye el hash anterior para encadenar."""
    return "|".join([
        str(m.sequence), str(m.id), m.kind, m.direction, str(m.cash_box_id), _money(m.amount),
        str(m.requester_id or ""), str(m.approver_id or ""),
        _money(m.balance_before), _money(m.balance_after),
        _when(m.decided_at), m.prev_hash,
    ])


def seal(m):
    """Asigna sequence, prev_hash y hash. Llamar dentro de transaction.atomic()."""
    from .models import CashMovement

    last = (
        CashMovement.objects.select_for_update()
        .filter(sequence__isnull=False)
        .order_by("-sequence")
        .only("sequence", "hash")
        .first()
    )
    m.sequence = (last.sequence + 1) if last else 1
    m.prev_hash = last.hash if last else GENESIS
    m.hash = ledger_hash(canonical(m))
    return m


def verify():
    """Recorre el libro en orden y devuelve el primer eslabón roto (si existe)."""
    from .models import CashMovement

    prev, expected_seq, checked = GENESIS, 1, 0
    for m in CashMovement.objects.filter(sequence__isnull=False).order_by("sequence").iterator():
        if m.sequence != expected_seq or m.prev_hash != prev or ledger_hash(canonical(m)) != m.hash:
            return {"ok": False, "checked": checked, "broken_at": m.sequence, "movement": str(m.id)}
        prev, expected_seq, checked = m.hash, expected_seq + 1, checked + 1
    return {"ok": True, "checked": checked, "broken_at": None}
