import { useEffect, useState } from 'react'
import { Copy, KeyRound, Plus, Wifi, WifiOff } from 'lucide-react'
import { api } from '../lib/api'
import { apiErrorText, fmtDate } from '../lib/format'
import { Alert, Badge, Empty, Loading, Modal, PageHeader } from '../components/ui'

const firmwareSnippet = (s) => `#define DEVICE_ID     "${s.id}"\n#define DEVICE_SECRET "${s.device_secret}"`

export default function Terminals() {
  const [rows, setRows] = useState(null)
  const [boxes, setBoxes] = useState([])
  const [form, setForm] = useState(null)
  const [secret, setSecret] = useState(null)
  const [error, setError] = useState('')
  const [now, setNow] = useState(() => Date.now())

  const load = () => api('/terminals/').then((d) => setRows(d.results)).catch((e) => { setError(e.message); setRows([]) })
  useEffect(() => {
    load()
    api('/cashboxes/?page_size=200').then((d) => setBoxes(d.results)).catch(() => {})
    const t = setInterval(load, 10000)
    const clock = setInterval(() => setNow(Date.now()), 1000)
    return () => { clearInterval(t); clearInterval(clock) }
  }, [])

  const seenAgo = (iso) => {
    if (!iso) return 'visto hace —'
    const s = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000))
    return `visto hace ${s} s`
  }

  const create = async (e) => {
    e.preventDefault()
    setError('')
    try {
      const d = await api('/terminals/', { method: 'POST', body: form })
      setForm(null)
      setSecret(d)
      load()
    } catch (err) {
      setError(apiErrorText(err))
    }
  }
  const rotate = async (d) => {
    if (!confirm(`¿Rotar el secreto de "${d.name}"? La terminal dejará de funcionar hasta grabarle el secreto nuevo.`)) return
    setSecret(await api(`/terminals/${d.id}/rotate-secret/`, { method: 'POST' }))
    load()
  }
  const toggle = async (d) => { await api(`/terminals/${d.id}/`, { method: 'PATCH', body: { is_active: !d.is_active } }); load() }

  return (
    <>
      <PageHeader title="Terminales ESP32" subtitle="Terminales instaladas junto a cada caja y su identidad criptográfica"
        actions={<button className="btn-primary" disabled={!boxes.length} title={boxes.length ? '' : 'Primero cree una caja'}
          onClick={() => { setError(''); setForm({ name: '', cash_box: boxes[0]?.id || '' }) }}><Plus size={16} /> Registrar terminal</button>} />
      {error && !form && <div className="mb-4"><Alert>{error}</Alert></div>}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {(rows || []).map((d) => (
          <div key={d.id} className="card p-5">
            <div className="flex items-start justify-between">
              <div>
                <h3 className="font-semibold text-slate-900">{d.name}</h3>
                <p className="text-sm text-slate-500">{d.cash_box_name}</p>
              </div>
              <div className="text-right">
                {d.is_online
                  ? <Badge tone="ok"><Wifi size={12} className="mr-1" />en línea</Badge>
                  : <Badge><WifiOff size={12} className="mr-1" />desconectada</Badge>}
                <p className="mt-1 text-xs text-slate-500">{seenAgo(d.last_seen)}</p>
              </div>
            </div>
            <dl className="mt-4 grid grid-cols-2 gap-2 text-xs">
              <dt className="text-slate-500">Última conexión</dt><dd>{fmtDate(d.last_seen)}</dd>
              <dt className="text-slate-500">Señal WiFi</dt><dd>{d.last_rssi != null ? `${d.last_rssi} dBm` : '—'}</dd>
              <dt className="text-slate-500">Temp. interna</dt><dd>{d.last_temperature != null ? `${d.last_temperature.toFixed(1)} °C` : '—'}</dd>
              <dt className="text-slate-500">Firmware</dt><dd>{d.firmware || '—'}</dd>
              <dt className="text-slate-500">Versión de llave</dt><dd>v{d.key_version}</dd>
              <dt className="text-slate-500">ID</dt><dd className="truncate font-mono" title={d.id}>{d.id.slice(0, 8)}…</dd>
            </dl>
            <div className="mt-4 flex gap-2">
              <button className="btn-ghost flex-1" onClick={() => rotate(d)}><KeyRound size={15} /> Rotar secreto</button>
              <button className={d.is_active ? 'btn-ghost text-rose-600' : 'btn-primary'} onClick={() => toggle(d)}>{d.is_active ? 'Desactivar' : 'Activar'}</button>
            </div>
          </div>
        ))}
      </div>
      {rows === null && <div className="card"><Loading /></div>}
      {rows?.length === 0 && <div className="card"><Empty>No hay terminales registradas</Empty></div>}

      <Modal open={!!form} title="Registrar terminal ESP32" onClose={() => setForm(null)}>
        {form && (
          <form onSubmit={create} className="space-y-4">
            {error && <Alert>{error}</Alert>}
            <div><label className="label" htmlFor="t-name">Nombre</label><input id="t-name" className="input" required placeholder="Caja principal - Terminal 1" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></div>
            <div>
              <label className="label" htmlFor="t-box">Caja</label>
              <select id="t-box" className="input" required value={form.cash_box} onChange={(e) => setForm({ ...form, cash_box: e.target.value })}>
                {boxes.map((b) => <option key={b.id} value={b.id}>{b.name}{b.branch ? ` · ${b.branch}` : ''}</option>)}
              </select>
            </div>
            <div className="flex justify-end gap-2"><button type="button" className="btn-ghost" onClick={() => setForm(null)}>Cancelar</button><button className="btn-primary">Registrar</button></div>
          </form>
        )}
      </Modal>

      <Modal open={!!secret} title="Credenciales de la terminal" onClose={() => setSecret(null)} wide>
        {secret && (
          <div className="space-y-4">
            <Alert>Este secreto se muestra <b>una sola vez</b>. Cópielo en el firmware del ESP32 (sketch.ino). No se guarda en la base de datos.</Alert>
            <pre className="overflow-x-auto rounded-xl bg-ink-900 p-4 text-xs text-emerald-300">{firmwareSnippet(secret)}</pre>
            <button className="btn-ghost" onClick={() => navigator.clipboard.writeText(firmwareSnippet(secret))}><Copy size={15} /> Copiar</button>
          </div>
        )}
      </Modal>
    </>
  )
}
