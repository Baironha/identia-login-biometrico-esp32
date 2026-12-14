import { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Filter } from 'lucide-react'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { CATEGORIES, KINDS, STATUSES, fmtDate, fmtMoney } from '../lib/format'
import MovementDetail from '../components/MovementDetail'
import NewWithdrawal from '../components/NewWithdrawal'
import { Badge, Empty, Loading, PageHeader, Pagination, RiskBadge } from '../components/ui'

const EMPTY_FILTERS = {
  status: '', kind: '', category: '', cash_box: '', employee: '', min_amount: '', max_amount: '', since: '', until: '', risk_min: '',
}

export default function Movements() {
  const { isAdmin } = useAuth()
  const [params, setParams] = useSearchParams()
  const [data, setData] = useState({ results: [], count: 0, loading: true })
  const [filters, setFilters] = useState(EMPTY_FILTERS)
  const [page, setPage] = useState(1)
  const [boxes, setBoxes] = useState([])
  const [employees, setEmployees] = useState([])
  const selected = params.get('id')

  useEffect(() => {
    api('/cashboxes/').then((d) => setBoxes(d.results)).catch(() => {})
    if (isAdmin) api('/employees/?page_size=200').then((d) => setEmployees(d.results)).catch(() => {})
  }, [isAdmin])

  const load = useCallback(() => {
    const q = new URLSearchParams({ page })
    Object.entries(filters).forEach(([k, v]) => v && q.set(k, v))
    api(`/movements/?${q}`).then(setData).catch(() => {})
  }, [page, filters])
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t) }, [load])

  const set = (k, v) => { setFilters({ ...filters, [k]: v }); setPage(1) }
  const open = (id) => setParams(id ? { id } : {})

  return (
    <>
      <PageHeader title="Movimientos de efectivo" subtitle={`${data.count} movimientos · se actualiza cada 5 s`}
        actions={<>
          <button className="btn-ghost" onClick={() => { setFilters(EMPTY_FILTERS); setPage(1) }}><Filter size={15} /> Limpiar filtros</button>
          {isAdmin && <NewWithdrawal onDone={load} />}
        </>} />

      <div className="card mb-4 grid gap-3 p-4 sm:grid-cols-2 lg:grid-cols-5">
        <select className="input" value={filters.status} onChange={(e) => set('status', e.target.value)} aria-label="Estado">
          <option value="">Todos los estados</option>
          {STATUSES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        <select className="input" value={filters.kind} onChange={(e) => set('kind', e.target.value)} aria-label="Tipo">
          <option value="">Todos los tipos</option>
          {KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        <select className="input" value={filters.category} onChange={(e) => set('category', e.target.value)} aria-label="Concepto">
          <option value="">Todos los conceptos</option>
          {CATEGORIES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        <select className="input" value={filters.cash_box} onChange={(e) => set('cash_box', e.target.value)} aria-label="Caja">
          <option value="">Todas las cajas</option>
          {boxes.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
        </select>
        {isAdmin ? (
          <select className="input" value={filters.employee} onChange={(e) => set('employee', e.target.value)} aria-label="Empleado">
            <option value="">Todos los empleados</option>
            {employees.map((e) => <option key={e.id} value={e.id}>{e.full_name}</option>)}
          </select>
        ) : <div />}
        <input className="input" type="number" min="0" placeholder="Monto mínimo ₡" value={filters.min_amount} onChange={(e) => set('min_amount', e.target.value)} aria-label="Monto mínimo" />
        <input className="input" type="number" min="0" placeholder="Monto máximo ₡" value={filters.max_amount} onChange={(e) => set('max_amount', e.target.value)} aria-label="Monto máximo" />
        <input className="input" type="date" value={filters.since} onChange={(e) => set('since', e.target.value)} aria-label="Desde" />
        <input className="input" type="date" value={filters.until} onChange={(e) => set('until', e.target.value)} aria-label="Hasta" />
        <label className="flex items-center gap-2 text-sm text-slate-600">
          <input type="checkbox" checked={filters.risk_min === '40'} onChange={(e) => set('risk_min', e.target.checked ? '40' : '')} />
          Solo riesgo ≥ 40
        </label>
      </div>

      <div className="card overflow-x-auto">
        <table className="w-full">
          <thead className="bg-slate-50"><tr>
            <th className="th">Fecha</th><th className="th">Caja</th><th className="th">Tipo</th><th className="th text-right">Monto</th>
            <th className="th">Concepto</th><th className="th">Solicitante</th><th className="th">Aprobador</th>
            <th className="th">Riesgo</th><th className="th">Estado</th><th className="th">Motivo</th>
          </tr></thead>
          <tbody className="divide-y divide-slate-100">
            {data.results.map((m) => (
              <tr key={m.id} className="cursor-pointer hover:bg-slate-50" onClick={() => open(m.id)}>
                <td className="td whitespace-nowrap">{fmtDate(m.created_at)}</td>
                <td className="td">{m.cash_box_name}</td>
                <td className="td">{m.kind_label}</td>
                <td className={`td whitespace-nowrap text-right font-medium ${m.direction === 'in' ? 'text-emerald-700' : 'text-slate-900'}`}>
                  {m.direction === 'in' ? '+' : '−'}{fmtMoney(m.amount)}
                </td>
                <td className="td text-slate-600">{m.kind === 'withdrawal' ? m.category_label : '—'}</td>
                <td className="td">{m.requester_name || '—'}</td>
                <td className="td">{m.approver_name || '—'}</td>
                <td className="td">{m.kind === 'withdrawal' ? <RiskBadge score={m.risk_score} /> : '—'}</td>
                <td className="td"><Badge tone={m.status}>{m.status_label}</Badge></td>
                <td className="td text-slate-500">{m.reason && m.reason !== 'ok' ? m.reason_label : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {!data.results.length && (data.loading ? <Loading /> : <Empty>Sin movimientos</Empty>)}
        <Pagination page={page} count={data.count} onChange={setPage} />
      </div>

      {selected && <MovementDetail id={selected} onClose={() => open(null)} />}
    </>
  )
}
