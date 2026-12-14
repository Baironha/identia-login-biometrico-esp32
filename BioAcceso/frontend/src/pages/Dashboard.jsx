import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertTriangle, Banknote, CheckCircle2, Gauge, TrendingDown, UsersRound, Wallet } from 'lucide-react'
import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Legend, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { api } from '../lib/api'
import { FLAG_LABELS, fmtCompact, fmtDate, fmtMoney } from '../lib/format'
import { Alert, BalanceBar, Empty, FlagBadge, PageHeader, RiskBadge, StatCard } from '../components/ui'

const PIE = ['#1f63d8', '#10b981', '#f59e0b', '#8b5cf6', '#64748b']
const num = (rows, key = 'amount') => rows.map((r) => ({ ...r, [key]: Number(r[key]) }))
const moneyTip = (v) => fmtMoney(v)

function Chart({ title, subtitle, children, className = '' }) {
  return (
    <div className={`card p-5 ${className}`}>
      <h3 className="mb-1 font-semibold text-slate-900">{title}</h3>
      {subtitle && <p className="mb-4 text-xs text-slate-500">{subtitle}</p>}
      {children}
    </div>
  )
}

export default function Dashboard() {
  const [days, setDays] = useState(30)
  const [s, setS] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    const load = () => api(`/stats/?days=${days}`).then((d) => { setS(d); setError('') }).catch((e) => setError(e.message))
    load()
    const t = setInterval(load, 15000)
    return () => clearInterval(t)
  }, [days])

  const charts = useMemo(() => s && {
    byHour: num(s.by_hour),
    byDay: num(s.by_day),
    byCategory: num(s.by_category),
    byEmployee: num(s.by_employee),
  }, [s])

  return (
    <>
      <PageHeader
        title="Panel de control"
        subtitle="Movimientos de efectivo autorizados con verificación facial · se actualiza cada 15 s"
        actions={
          <select className="input w-auto" value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Periodo">
            <option value={7}>Últimos 7 días</option>
            <option value={30}>Últimos 30 días</option>
            <option value={90}>Últimos 90 días</option>
          </select>
        }
      />
      {error && <Alert>{error}</Alert>}
      {s && (
        <div className="space-y-6">
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard icon={Banknote} label="Retirado en el periodo" value={fmtMoney(s.withdrawn_amount)}
              hint={`Repuesto: ${fmtMoney(s.replenished_amount)}`} />
            <StatCard icon={CheckCircle2} tone="green" label="Retiros aprobados / rechazados"
              value={`${s.totals.approved} / ${s.totals.rejected}`}
              hint={`${s.totals.expired} expirados · ${s.totals.cancelled} cancelados`} />
            <StatCard icon={UsersRound} tone="violet" label="Con doble autorización" value={`${s.dual_rate} %`}
              hint={`Verificación facial promedio: ${s.avg_latency_ms} ms`} />
            <StatCard icon={TrendingDown} tone="red" label="Faltantes en arqueos" value={fmtMoney(s.shortages.total)}
              hint={`${s.shortages.count} arqueos con faltante`} />
          </div>

          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {s.cash_boxes.map((b) => (
              <div key={b.id} className="card p-5">
                <div className="mb-3 flex items-start justify-between">
                  <div>
                    <p className="font-semibold text-slate-900">{b.name}</p>
                    <p className="text-xs text-slate-500">{b.branch || 'Sin sucursal'}</p>
                  </div>
                  <Wallet size={18} className="text-slate-400" />
                </div>
                <p className="text-2xl font-semibold text-slate-900">{fmtMoney(b.balance)}</p>
                <p className="mb-3 text-xs text-slate-500">Máximo {fmtMoney(b.max_balance)} · supervisor desde {fmtMoney(b.dual_threshold)}</p>
                <BalanceBar balance={b.balance} max={b.max_balance} />
              </div>
            ))}
            {!s.cash_boxes.length && <div className="card"><Empty>No hay cajas activas</Empty></div>}
          </div>

          <div className="grid gap-6 xl:grid-cols-3">
            <Chart title="¿A qué hora sale el efectivo?" subtitle="Monto retirado por hora del día" className="xl:col-span-2">
              <ResponsiveContainer width="100%" height={280}>
                <BarChart data={charts.byHour}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="hour" tickFormatter={(h) => `${h}h`} fontSize={12} />
                  <YAxis fontSize={12} tickFormatter={fmtCompact} width={60} />
                  <Tooltip labelFormatter={(h) => `${h}:00 – ${h}:59`} formatter={(v, n) => (n === 'Monto' ? fmtMoney(v) : v)} />
                  <Bar dataKey="amount" name="Monto" fill="#1f63d8" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </Chart>
            <Chart title="Monto por concepto" subtitle="Retiros aprobados">
              {charts.byCategory.length ? (
                <ResponsiveContainer width="100%" height={280}>
                  <PieChart>
                    <Pie data={charts.byCategory} dataKey="amount" nameKey="label" cy="42%" innerRadius={50} outerRadius={85} paddingAngle={2}>
                      {charts.byCategory.map((_, i) => <Cell key={i} fill={PIE[i % PIE.length]} />)}
                    </Pie>
                    <Tooltip formatter={moneyTip} />
                    <Legend wrapperStyle={{ fontSize: 12 }} />
                  </PieChart>
                </ResponsiveContainer>
              ) : <Empty>Sin retiros</Empty>}
            </Chart>
          </div>

          <div className="grid gap-6 xl:grid-cols-3">
            <Chart title="Tendencia diaria" subtitle="Monto retirado por día" className="xl:col-span-2">
              <ResponsiveContainer width="100%" height={240}>
                <AreaChart data={charts.byDay}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="day" fontSize={12} tickFormatter={(d) => d.slice(5)} />
                  <YAxis fontSize={12} tickFormatter={fmtCompact} width={60} />
                  <Tooltip formatter={(v, n) => (n === 'Monto' ? fmtMoney(v) : v)} />
                  <Area type="monotone" dataKey="amount" name="Monto" stroke="#1f63d8" fill="#1f63d8" fillOpacity={0.15} />
                </AreaChart>
              </ResponsiveContainer>
            </Chart>
            <Chart title="Banderas de riesgo más frecuentes" subtitle="Reglas que se activaron en el periodo">
              {s.risk_flags.length ? (
                <ResponsiveContainer width="100%" height={240}>
                  <BarChart data={s.risk_flags} layout="vertical" margin={{ left: 10 }}>
                    <XAxis type="number" fontSize={12} allowDecimals={false} />
                    <YAxis type="category" dataKey="flag" fontSize={11} width={130} tickFormatter={(f) => FLAG_LABELS[f] || f} />
                    <Tooltip labelFormatter={(f) => s.risk_flags.find((x) => x.flag === f)?.label} />
                    <Bar dataKey="n" name="Movimientos" radius={[0, 4, 4, 0]}>
                      {s.risk_flags.map((f) => <Cell key={f.flag} fill={f.flag === 'fraccionamiento' ? '#f43f5e' : '#f59e0b'} />)}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              ) : <Empty><Gauge className="mx-auto mb-2" />Sin banderas</Empty>}
            </Chart>
          </div>

          <div className="grid gap-6 xl:grid-cols-3">
            <Chart title="Empleados que más retiran" subtitle="Top 10 por monto aprobado" className="xl:col-span-2">
              {charts.byEmployee.length ? (
                <ResponsiveContainer width="100%" height={300}>
                  <BarChart data={charts.byEmployee} layout="vertical" margin={{ left: 10 }}>
                    <CartesianGrid strokeDasharray="3 3" horizontal={false} />
                    <XAxis type="number" fontSize={12} tickFormatter={fmtCompact} />
                    <YAxis type="category" dataKey="employee" fontSize={12} width={120} />
                    <Tooltip formatter={(v, n) => (n === 'Monto' ? fmtMoney(v) : v)} />
                    <Bar dataKey="amount" name="Monto" fill="#10b981" radius={[0, 4, 4, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              ) : <Empty>Sin retiros</Empty>}
            </Chart>
            <div className="card p-5">
              <h3 className="mb-4 flex items-center justify-between font-semibold text-slate-900">
                <span className="flex items-center gap-2"><AlertTriangle size={18} className="text-amber-500" /> Alertas recientes</span>
                <Link to="/alertas" className="text-xs font-medium text-brand-600 hover:underline">Ver todas</Link>
              </h3>
              {s.alerts.length ? (
                <ul className="max-h-72 space-y-3 overflow-y-auto pr-1">
                  {s.alerts.map((a) => (
                    <li key={a.id} className="rounded-xl bg-slate-50 p-3 text-sm">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium text-slate-800">{a.employee || 'Desconocido'}</span>
                        <RiskBadge score={a.risk_score} />
                      </div>
                      <p className="text-slate-600">{fmtMoney(a.amount)} · {a.cash_box}</p>
                      <div className="mt-1 flex flex-wrap gap-1">{a.flags.map((f) => <FlagBadge key={f} flag={f} />)}</div>
                      <p className="mt-1 text-xs text-slate-500">{fmtDate(a.at)}</p>
                    </li>
                  ))}
                </ul>
              ) : <Empty><Gauge className="mx-auto mb-2" />Sin alertas</Empty>}
            </div>
          </div>
        </div>
      )}
    </>
  )
}
