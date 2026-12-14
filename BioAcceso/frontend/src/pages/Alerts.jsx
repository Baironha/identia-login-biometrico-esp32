import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, ShieldAlert, ShieldCheck } from 'lucide-react'
import { api } from '../lib/api'
import { fmtDate, fmtMoney } from '../lib/format'
import { Badge, Empty, Loading, FlagBadge, PageHeader, Pagination, RiskBadge } from '../components/ui'

export default function Alerts() {
  const [data, setData] = useState({ results: [], count: 0, loading: true })
  const [page, setPage] = useState(1)

  useEffect(() => {
    const load = () => api(`/alerts/?page=${page}`).then(setData).catch(() => {})
    load()
    const t = setInterval(load, 15000)
    return () => clearInterval(t)
  }, [page])

  return (
    <>
      <PageHeader title="Alertas de riesgo"
        subtitle="Movimientos con puntaje de riesgo de 60 o más, o rechazados por posible fraude" />
      <div className="grid gap-4 lg:grid-cols-2">
        {data.results.map((m) => (
          <article key={m.id} className={`card border-l-4 p-5 ${m.risk_score >= 80 || m.status === 'rejected' ? 'border-l-rose-500' : 'border-l-amber-400'}`}>
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="rounded-xl bg-rose-50 p-2.5 text-rose-600"><ShieldAlert size={20} /></div>
                <div>
                  <p className="font-semibold text-slate-900">{m.requester_name || 'Rostro no identificado'}</p>
                  <p className="text-xs text-slate-500">{fmtDate(m.created_at)} · {m.cash_box_name}</p>
                </div>
              </div>
              <div className="text-right">
                <p className="text-lg font-semibold text-slate-900">{fmtMoney(m.amount)}</p>
                <div className="flex items-center justify-end gap-1 text-xs text-slate-500">Riesgo <RiskBadge score={m.risk_score} /></div>
              </div>
            </div>
            <ul className="mt-4 space-y-2 text-sm">
              {m.risk_explanations.map((r) => (
                <li key={r.flag} className="flex items-start gap-2">
                  <FlagBadge flag={r.flag} />
                  <span className="text-slate-600">{r.text}</span>
                </li>
              ))}
              {m.reason === 'same_person' && <li className="text-slate-600">El solicitante intentó aprobar su propio retiro.</li>}
            </ul>
            <div className="mt-4 flex items-center justify-between border-t border-slate-100 pt-3 text-sm">
              <div className="flex items-center gap-2">
                <Badge tone={m.status}>{m.status_label}</Badge>
                {m.approver_name && <span className="text-xs text-slate-500">Aprobó: {m.approver_name}</span>}
              </div>
              <Link to={`/movimientos?id=${m.id}`} className="inline-flex items-center gap-1 font-medium text-brand-600 hover:underline">
                Ver movimiento <ArrowRight size={14} />
              </Link>
            </div>
          </article>
        ))}
      </div>
      {!data.results.length && (
        (data.loading ? <div className="card"><Loading /></div> : <div className="card"><Empty><ShieldCheck className="mx-auto mb-2 text-emerald-500" />No hay alertas de riesgo</Empty></div>)
      )}
      {data.count > 25 && <div className="card mt-4"><Pagination page={page} count={data.count} onChange={setPage} /></div>}
    </>
  )
}
