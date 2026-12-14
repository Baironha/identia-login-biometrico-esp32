import { useEffect, useState } from 'react'
import { BookLock, CheckCircle2, XCircle } from 'lucide-react'
import { api } from '../lib/api'
import { ACTION_LABELS, auditDetails, fmtDate } from '../lib/format'
import { Badge, Empty, Loading, PageHeader, Pagination } from '../components/ui'

const tone = (a) => (
  a.includes('failed') || a.includes('locked') || a.includes('rejected') || a.includes('denied') || a.includes('alert') ? 'danger'
    : a.includes('delete') || a.includes('rotate') || a.includes('evidence') || a.includes('dual') ? 'warn' : 'ok'
)

export default function Audit() {
  const [data, setData] = useState({ results: [], count: 0, loading: true })
  const [filter, setFilter] = useState('')
  const [page, setPage] = useState(1)
  useEffect(() => { api(`/audit/?page=${page}${filter ? `&action=${filter}` : ''}`).then(setData).catch(() => setData({ results: [], count: 0 })) }, [page, filter])
  return (
    <>
      <PageHeader title="Auditoría" subtitle="Integridad del libro de movimientos y bitácora inmutable de acciones (no se puede editar ni borrar)"
        actions={
          <select className="input w-auto" value={filter} onChange={(e) => { setFilter(e.target.value); setPage(1) }} aria-label="Filtrar acciones">
            <option value="">Todas las acciones</option>
            <option value="movement">Movimientos</option>
            <option value="risk">Riesgo</option>
            <option value="cashbox">Cajas y arqueos</option>
            <option value="employee">Empleados</option>
            <option value="terminal">Terminales</option>
            <option value="ledger">Libro</option>
            <option value="auth">Autenticación</option>
            <option value="mfa">MFA</option>
          </select>
        } />
      <LedgerCard />
      <div className="card overflow-x-auto">
        <table className="w-full">
          <thead className="bg-slate-50"><tr><th className="th">Fecha</th><th className="th">Actor</th><th className="th">Acción</th><th className="th">Objetivo</th><th className="th">IP</th><th className="th">Detalle</th></tr></thead>
          <tbody className="divide-y divide-slate-100">
            {data.results.map((l) => (
              <tr key={l.id}>
                <td className="td whitespace-nowrap">{fmtDate(l.created_at)}</td>
                <td className="td">{l.actor_label}</td>
                <td className="td"><Badge tone={tone(l.action)} title={l.action}>{ACTION_LABELS[l.action] || l.action}</Badge></td>
                <td className="td font-mono text-xs text-slate-500">{l.target}</td>
                <td className="td text-slate-500">{l.ip || '—'}</td>
                <td className="td text-xs text-slate-600">
                  {auditDetails(l.details).map(([k, v]) => (
                    <span key={k} className="mr-3 inline-block whitespace-nowrap"><span className="text-slate-400">{k}:</span> {v}</span>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {!data.results.length && (data.loading ? <Loading /> : <Empty>Sin eventos</Empty>)}
        <Pagination page={page} count={data.count} onChange={setPage} />
      </div>
    </>
  )
}

function LedgerCard() {
  const [result, setResult] = useState(null)
  const [busy, setBusy] = useState(false)

  const verify = async () => {
    setBusy(true)
    try {
      setResult(await api('/ledger/verify/'))
    } catch (e) {
      setResult({ error: e.message })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="card mb-6 flex flex-wrap items-center justify-between gap-4 p-5">
      <div className="flex items-center gap-3">
        <div className="rounded-xl bg-brand-50 p-2.5 text-brand-600"><BookLock size={22} /></div>
        <div>
          <h3 className="font-semibold text-slate-900">Integridad del libro</h3>
          <p className="text-sm text-slate-500">Recalcula la cadena HMAC-SHA256 de todos los movimientos aprobados para detectar cualquier alteración.</p>
          {result && !result.error && (result.ok ? (
            <p className="mt-2 flex items-center gap-2 text-sm font-medium text-emerald-700"><CheckCircle2 size={16} /> {result.checked} movimientos verificados: la cadena está íntegra.</p>
          ) : (
            <p className="mt-2 flex items-center gap-2 text-sm font-medium text-rose-700"><XCircle size={16} /> Cadena rota en el movimiento #{result.broken_at} ({result.checked} eslabones válidos antes).</p>
          ))}
          {result?.error && <p className="mt-2 text-sm text-rose-700">{result.error}</p>}
        </div>
      </div>
      <button className="btn-primary" onClick={verify} disabled={busy}>{busy ? 'Verificando…' : 'Verificar ahora'}</button>
    </div>
  )
}
