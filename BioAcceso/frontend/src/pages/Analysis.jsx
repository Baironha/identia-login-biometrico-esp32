import { useEffect, useState } from 'react'
import { Camera, CheckCircle2, Clock, Cpu, Thermometer, Timer, Wifi, XCircle } from 'lucide-react'
import {
  Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { api } from '../lib/api'
import { Alert, Empty, Loading, PageHeader } from '../components/ui'

// Verde = acierto, rojo = fallo, azul = medida, ámbar = corrección
const OK = '#10b981'
const FAIL = '#e11d48'
const BLUE = '#1f63d8'
const AMBER = '#f59e0b'
const AXIS = { fontSize: 12, stroke: '#64748b' }
const GRID = <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" vertical={false} />

function Kpi({ icon: Icon, label, value, unit, tone = 'text-brand-600 bg-brand-50' }) {
  return (
    <div className="card flex items-center gap-3 p-4">
      <div className={`rounded-xl p-2.5 ${tone}`}><Icon size={20} aria-hidden="true" /></div>
      <div>
        <p className="text-xs text-slate-500">{label}</p>
        <p className="text-2xl font-semibold tabular-nums text-slate-900">
          {value ?? '—'}{value != null && unit ? <span className="ml-1 text-sm font-medium text-slate-500">{unit}</span> : null}
        </p>
      </div>
    </div>
  )
}

function Chart({ title, children, wide = false }) {
  return (
    <section className={`card p-5 ${wide ? 'xl:col-span-2' : ''}`}>
      <h3 className="mb-3 text-sm font-semibold text-slate-900">{title}</h3>
      {children}
    </section>
  )
}

const okFailBars = [
  <Bar key="ok" dataKey="ok" name="Aciertos" stackId="a" fill={OK} />,
  <Bar key="fail" dataKey="fail" name="Fallos" stackId="a" fill={FAIL} radius={[4, 4, 0, 0]} />,
]

function HBar({ data, color, name, width = 170 }) {
  if (!data.length) return <Empty>Sin datos</Empty>
  return (
    <ResponsiveContainer width="100%" height={Math.max(160, data.length * 40)}>
      <BarChart data={data} layout="vertical" margin={{ left: 8, right: 16 }} barCategoryGap={6}>
        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" horizontal={false} />
        <XAxis type="number" allowDecimals={false} {...AXIS} />
        <YAxis type="category" dataKey="label" width={width} {...AXIS} />
        <Tooltip cursor={{ fill: '#f1f5f9' }} />
        <Bar dataKey="n" name={name} fill={color} radius={[0, 4, 4, 0]} />
      </BarChart>
    </ResponsiveContainer>
  )
}

function TeleLine({ data, dataKey, name, color, unit }) {
  const points = data.filter((d) => d[dataKey] != null)
  if (!points.length) return <Empty>El ESP32 aún no ha enviado este dato</Empty>
  return (
    <ResponsiveContainer width="100%" height={200}>
      <LineChart data={points} margin={{ right: 12 }}>
        {GRID}
        <XAxis dataKey="t" {...AXIS} minTickGap={40} />
        <YAxis {...AXIS} width={48} domain={['auto', 'auto']} tickFormatter={(v) => String(v)} />
        <Tooltip formatter={(v) => [`${v} ${unit}`, name]} />
        <Line type="monotone" dataKey={dataKey} name={name} stroke={color} strokeWidth={2} dot={false} />
      </LineChart>
    </ResponsiveContainer>
  )
}

export default function Analysis() {
  const [days, setDays] = useState(30)
  const [d, setD] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    const load = () => api(`/analysis/?days=${days}`).then((r) => { setD(r); setError('') }).catch((e) => setError(e.message))
    load()
    const t = setInterval(load, 15000)
    return () => clearInterval(t)
  }, [days])

  const k = d?.kpis

  return (
    <>
      <PageHeader
        title="Análisis de datos del ESP32"
        subtitle={d?.question}
        actions={
          <select className="input w-auto" value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Periodo">
            <option value={1}>Hoy</option>
            <option value={7}>Últimos 7 días</option>
            <option value={30}>Últimos 30 días</option>
            <option value={365}>Último año</option>
          </select>
        }
      />
      {error && <Alert>{error}</Alert>}
      {!d && !error && <Loading />}
      {d && (
        <div className="space-y-6">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Kpi icon={Cpu} label="Intentos" value={k.attempts} />
            <Kpi icon={CheckCircle2} label="Aciertos" value={k.ok} tone="text-emerald-600 bg-emerald-50" />
            <Kpi icon={XCircle} label="Fallos" value={k.fail} tone="text-rose-600 bg-rose-50" />
            <Kpi icon={CheckCircle2} label="Tasa de acierto" value={k.success_rate} unit="%" tone="text-emerald-600 bg-emerald-50" />
            <Kpi icon={Clock} label="Tiempo por intento (mediana)" value={k.median_total_s} unit="s" />
            <Kpi icon={Timer} label="Respuesta de la terminal" value={k.median_pickup_s} unit="s" />
            <Kpi icon={Camera} label="Tiempo por captura" value={k.median_capture_s} unit="s" />
            <Kpi icon={Camera} label="Capturas válidas al primer intento" value={k.first_try_rate} unit="%" tone="text-violet-600 bg-violet-50" />
            <Kpi icon={Camera} label="Capturas totales" value={k.captures} />
            <Kpi icon={Wifi} label="Señal WiFi promedio" value={k.rssi_avg} unit="dBm" />
            <Kpi icon={Thermometer} label="Temperatura del ESP32" value={k.temperature_avg} unit="°C" tone="text-amber-600 bg-amber-50" />
            <Kpi icon={Timer} label="Latencia de red (ESP32)" value={k.rtt_median_ms} unit="ms" />
          </div>

          <div className="grid gap-6 xl:grid-cols-2">
            <Chart title="Aciertos y fallos por día">
              {d.by_day.length ? (
                <ResponsiveContainer width="100%" height={240}>
                  <BarChart data={d.by_day}>{GRID}<XAxis dataKey="day" {...AXIS} /><YAxis allowDecimals={false} {...AXIS} width={32} />
                    <Tooltip cursor={{ fill: '#f1f5f9' }} /><Legend wrapperStyle={{ fontSize: 12 }} />{okFailBars}</BarChart>
                </ResponsiveContainer>
              ) : <Empty>Sin intentos</Empty>}
            </Chart>

            <Chart title="Tiempo de cada intento (s)">
              {d.attempts.length ? (
                <ResponsiveContainer width="100%" height={240}>
                  <BarChart data={d.attempts.map((a) => ({ ...a, okS: a.ok ? a.seconds : null, failS: a.ok ? null : a.seconds }))}>
                    {GRID}<XAxis dataKey="n" {...AXIS} /><YAxis {...AXIS} width={40} unit="s" />
                    <Tooltip cursor={{ fill: '#f1f5f9' }} labelFormatter={(n, p) => `Intento ${n} · ${p?.[0]?.payload.label ?? ''}`}
                      formatter={(v, name) => [`${v} s`, name]} />
                    <Legend wrapperStyle={{ fontSize: 12 }} />
                    <Bar dataKey="okS" name="Acierto" stackId="t" fill={OK} radius={[4, 4, 0, 0]} />
                    <Bar dataKey="failS" name="Fallo" stackId="t" fill={FAIL} radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              ) : <Empty>Sin intentos</Empty>}
            </Chart>

            <Chart title="Por qué falló">
              <HBar data={d.reasons} color={FAIL} name="Intentos" width={200} />
            </Chart>

            <Chart title="Correcciones que pidió la terminal">
              <HBar data={d.corrections} color={AMBER} name="Veces" />
            </Chart>

            <Chart title="Capturas por lado de la cara">
              {d.by_stage.length ? (
                <ResponsiveContainer width="100%" height={240}>
                  <BarChart data={d.by_stage}>{GRID}<XAxis dataKey="label" {...AXIS} /><YAxis allowDecimals={false} {...AXIS} width={32} />
                    <Tooltip cursor={{ fill: '#f1f5f9' }} /><Legend wrapperStyle={{ fontSize: 12 }} />
                    <Bar dataKey="valid" name="Válidas" stackId="s" fill={OK} />
                    <Bar dataKey="invalid" name="Con corrección" stackId="s" fill={AMBER} radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              ) : <Empty>Sin capturas</Empty>}
            </Chart>

            <Chart title="Intentos por tipo">
              {d.by_purpose.length ? (
                <ResponsiveContainer width="100%" height={240}>
                  <BarChart data={d.by_purpose}>{GRID}<XAxis dataKey="label" {...AXIS} /><YAxis allowDecimals={false} {...AXIS} width={32} />
                    <Tooltip cursor={{ fill: '#f1f5f9' }} /><Legend wrapperStyle={{ fontSize: 12 }} />{okFailBars}</BarChart>
                </ResponsiveContainer>
              ) : <Empty>Sin intentos</Empty>}
            </Chart>

            <Chart title="Intentos por hora del día" wide>
              <ResponsiveContainer width="100%" height={220}>
                <BarChart data={d.by_hour}>{GRID}<XAxis dataKey="hour" tickFormatter={(h) => `${h}h`} {...AXIS} interval={1} />
                  <YAxis allowDecimals={false} {...AXIS} width={32} /><Tooltip cursor={{ fill: '#f1f5f9' }} labelFormatter={(h) => `${h}:00`} />
                  <Legend wrapperStyle={{ fontSize: 12 }} />{okFailBars}</BarChart>
              </ResponsiveContainer>
            </Chart>

            <Chart title="Señal WiFi del ESP32 (dBm)">
              <TeleLine data={d.telemetry} dataKey="rssi" name="Señal" color={BLUE} unit="dBm" />
            </Chart>

            <Chart title="Temperatura del ESP32 (°C)">
              <TeleLine data={d.telemetry} dataKey="temperature" name="Temperatura" color={AMBER} unit="°C" />
            </Chart>

            <Chart title="Latencia de red medida por el ESP32 (ms)" wide>
              <TeleLine data={d.telemetry} dataKey="rtt_ms" name="Latencia" color={BLUE} unit="ms" />
            </Chart>
          </div>
        </div>
      )}
    </>
  )
}
