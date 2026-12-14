import { useEffect, useState } from 'react'
import { Copy } from 'lucide-react'
import { api } from '../lib/api'
import { fmtDate, fmtMoney, fmtNumber, shortHash } from '../lib/format'
import { Alert, Badge, Drawer, FlagBadge, Loading, RiskBadge } from './ui'

function Row({ label, children }) {
  return (
    <>
      <dt className="text-slate-500">{label}</dt>
      <dd className="text-slate-900">{children}</dd>
    </>
  )
}

export default function MovementDetail({ id, onClose }) {
  const [m, setM] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    api(`/movements/${id}/`).then(setM).catch((e) => setError(e.message))
  }, [id])

  return (
    <Drawer open title="Detalle del movimiento" onClose={onClose}>
      {error && <Alert>{error}</Alert>}
      {!m && !error && <Loading />}
      {m && (
        <div className="space-y-6 text-sm">
          <div className="flex items-start justify-between gap-4">
            <div>
              <p className="text-3xl font-semibold text-slate-900">{fmtMoney(m.amount, true)}</p>
              <p className="text-slate-500">{m.kind_label}{m.kind === 'withdrawal' ? ` · ${m.category_label}` : ''} · {m.cash_box_name}</p>
            </div>
            <Badge tone={m.status}>{m.status_label}</Badge>
          </div>

          <dl className="grid grid-cols-[9rem_1fr] gap-x-4 gap-y-2">
            <Row label="Creado">{fmtDate(m.created_at)}</Row>
            <Row label="Decidido">{fmtDate(m.decided_at)}</Row>
            <Row label="Terminal">{m.terminal_name || (m.created_by ? `Panel (${m.created_by})` : '—')}</Row>
            <Row label="Solicitante">{m.requester_name || '—'}</Row>
            <Row label="Aprobador">{m.approver_name || '—'}</Row>
            <Row label="Doble autorización">{m.requires_dual ? 'Sí' : 'No'}</Row>
            <Row label="Motivo">{m.reason_label || '—'}</Row>
            <Row label="Saldo antes">{fmtMoney(m.balance_before, true)}</Row>
            <Row label="Saldo después">{fmtMoney(m.balance_after, true)}</Row>
            <Row label="Latencia">{m.latency_ms != null ? `${m.latency_ms} ms` : '—'}</Row>
            <Row label="Origen">{m.capture_source || '—'}</Row>
            {m.note && <Row label="Nota">{m.note}</Row>}
          </dl>

          {m.kind === 'withdrawal' && (
            <section>
              <h3 className="mb-2 flex items-center gap-2 font-semibold text-slate-900">Riesgo <RiskBadge score={m.risk_score} /></h3>
              {m.risk_explanations.length ? (
                <ul className="space-y-2">
                  {m.risk_explanations.map((r) => (
                    <li key={r.flag} className="flex items-start gap-2"><FlagBadge flag={r.flag} /><span className="text-slate-600">{r.text}</span></li>
                  ))}
                </ul>
              ) : <p className="text-slate-500">Ninguna regla de riesgo se activó.</p>}
            </section>
          )}

          <section>
            <h3 className="mb-2 font-semibold text-slate-900">Libro inalterable</h3>
            {m.sequence ? (
              <dl className="grid grid-cols-[9rem_1fr] gap-x-4 gap-y-2">
                <Row label="Secuencia">#{m.sequence}</Row>
                <Row label="Hash">
                  <span className="inline-flex items-center gap-2 font-mono text-xs" title={m.hash}>
                    {shortHash(m.hash)}
                    <button className="text-slate-400 hover:text-slate-700" onClick={() => navigator.clipboard.writeText(m.hash)} aria-label="Copiar hash"><Copy size={13} /></button>
                  </span>
                </Row>
                <Row label="Hash anterior"><span className="font-mono text-xs" title={m.prev_hash}>{shortHash(m.prev_hash)}</span></Row>
              </dl>
            ) : <p className="text-slate-500">Solo los movimientos aprobados se sellan en el libro.</p>}
          </section>

          <section>
            <h3 className="mb-2 font-semibold text-slate-900">Verificaciones faciales</h3>
            {m.verifications.length ? (
              <div className="overflow-x-auto rounded-xl border border-slate-200">
                <table className="w-full [&_td]:px-3 [&_th]:px-3">
                  <thead className="bg-slate-50"><tr>
                    <th className="th">Paso</th><th className="th">Empleado</th><th className="th">Similitud</th>
                    <th className="th">Calidad</th><th className="th">Resultado</th>
                  </tr></thead>
                  <tbody className="divide-y divide-slate-100">
                    {m.verifications.map((v) => (
                      <tr key={v.id}>
                        <td className="td">{v.step_label}</td>
                        <td className="td">{v.employee_name || 'Desconocido'}</td>
                        <td className="td whitespace-nowrap">{v.similarity != null ? fmtNumber(v.similarity, 2) : '—'}</td>
                        <td className="td">{fmtNumber(v.quality, 0)}</td>
                        <td className="td"><Badge tone={v.reason === 'ok' ? 'ok' : 'danger'}>{v.reason_label}</Badge></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : <p className="text-slate-500">Este movimiento no requirió verificación facial.</p>}
          </section>
        </div>
      )}
    </Drawer>
  )
}
