import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Cpu, Pencil, Plus, PlusCircle } from 'lucide-react'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { apiErrorText, fmtDate, fmtMoney } from '../lib/format'
import { Alert, BalanceBar, Badge, Empty, Loading, Modal, PageHeader } from '../components/ui'

const EMPTY = { name: '', branch: '', max_balance: '500000', dual_threshold: '30000', is_active: true }

export default function CashBoxes() {
  const { isAdmin } = useAuth()
  const [rows, setRows] = useState(null)
  const [form, setForm] = useState(null)
  const [refill, setRefill] = useState(null)
  const [error, setError] = useState('')

  const load = useCallback(() => {
    api('/cashboxes/').then((d) => setRows(d.results)).catch((e) => { setError(e.message); setRows([]) })
  }, [])
  useEffect(() => { load() }, [load])

  const save = async (e) => {
    e.preventDefault()
    setError('')
    const body = { name: form.name, branch: form.branch, max_balance: form.max_balance, dual_threshold: form.dual_threshold, is_active: form.is_active }
    try {
      if (form.id) await api(`/cashboxes/${form.id}/`, { method: 'PATCH', body })
      else await api('/cashboxes/', { method: 'POST', body })
      setForm(null)
      load()
    } catch (err) {
      setError(apiErrorText(err))
    }
  }

  return (
    <>
      <PageHeader title="Cajas" subtitle="Cajas chicas y gavetas de efectivo. El saldo solo cambia con movimientos registrados en el libro."
        actions={isAdmin && <button className="btn-primary" onClick={() => { setError(''); setForm(EMPTY) }}><Plus size={16} /> Nueva caja</button>} />
      {error && !form && <div className="mb-4"><Alert>{error}</Alert></div>}

      <div className="grid gap-6 xl:grid-cols-2">
        {(rows || []).map((b) => (
          <div key={b.id} className="card p-5">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="font-semibold text-slate-900">{b.name}</h3>
                <p className="text-sm text-slate-500">{b.branch || 'Sin sucursal'}</p>
              </div>
              {b.is_active ? <Badge tone="ok">Activa</Badge> : <Badge>Inactiva</Badge>}
            </div>
            <p className="mt-4 text-3xl font-semibold text-slate-900">{fmtMoney(b.balance, true)}</p>
            <div className="mt-2"><BalanceBar balance={b.balance} max={b.max_balance} /></div>
            <dl className="mt-4 grid grid-cols-2 gap-2 text-xs">
              <dt className="text-slate-500">Saldo máximo</dt><dd>{fmtMoney(b.max_balance)}</dd>
              <dt className="text-slate-500">Supervisor desde</dt><dd>{fmtMoney(b.dual_threshold)}</dd>
              <dt className="text-slate-500">Terminales</dt>
              <dd className="flex flex-wrap gap-1">
                {b.terminals.length ? b.terminals.map((t) => (
                  <Badge key={t.id} tone={t.is_online ? 'ok' : 'off'}><Cpu size={11} className="mr-1" />{t.name}</Badge>
                )) : '—'}
              </dd>
            </dl>
            {isAdmin && (
              <div className="mt-4 flex gap-2">
                <button className="btn-primary flex-1" onClick={() => setRefill(b)} disabled={!b.is_active}><PlusCircle size={15} /> Reponer efectivo</button>
                <button className="btn-ghost" onClick={() => { setError(''); setForm(b) }}><Pencil size={15} /> Editar</button>
              </div>
            )}
            <History boxId={b.id} version={b.balance} />
          </div>
        ))}
      </div>
      {rows === null && <div className="card"><Loading /></div>}
      {rows?.length === 0 && <div className="card"><Empty>No hay cajas registradas</Empty></div>}

      <Modal open={!!form} title={form?.id ? 'Editar caja' : 'Nueva caja'} onClose={() => setForm(null)}>
        {form && (
          <form onSubmit={save} className="space-y-4">
            {error && <Alert>{error}</Alert>}
            <div><label className="label" htmlFor="cb-name">Nombre</label><input id="cb-name" className="input" required placeholder="Caja principal" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></div>
            <div><label className="label" htmlFor="cb-branch">Sucursal</label><input id="cb-branch" className="input" placeholder="Sucursal Escazú" value={form.branch} onChange={(e) => setForm({ ...form, branch: e.target.value })} /></div>
            <div className="grid grid-cols-2 gap-3">
              <div><label className="label" htmlFor="cb-max">Saldo máximo (₡)</label><input id="cb-max" className="input" type="number" min="1" step="0.01" required value={form.max_balance} onChange={(e) => setForm({ ...form, max_balance: e.target.value })} /></div>
              <div><label className="label" htmlFor="cb-dual">Pedir supervisor desde (₡)</label><input id="cb-dual" className="input" type="number" min="1" step="0.01" required value={form.dual_threshold} onChange={(e) => setForm({ ...form, dual_threshold: e.target.value })} /></div>
            </div>
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={form.is_active} onChange={(e) => setForm({ ...form, is_active: e.target.checked })} /> Caja activa</label>
            <p className="text-xs text-slate-500">El saldo no se edita aquí: use “Reponer efectivo” o registre un arqueo.</p>
            <div className="flex justify-end gap-2"><button type="button" className="btn-ghost" onClick={() => setForm(null)}>Cancelar</button><button className="btn-primary">Guardar</button></div>
          </form>
        )}
      </Modal>

      {refill && <ReplenishModal box={refill} onClose={(changed) => { setRefill(null); if (changed) load() }} />}
    </>
  )
}

function History({ boxId, version }) {
  const [rows, setRows] = useState([])
  useEffect(() => {
    api(`/movements/?cash_box=${boxId}&status=approved&page_size=5`).then((d) => setRows(d.results)).catch(() => {})
  }, [boxId, version])
  return (
    <div className="mt-5 border-t border-slate-100 pt-4">
      <div className="mb-2 flex items-center justify-between">
        <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Últimos movimientos</h4>
        <Link to="/movimientos" className="text-xs text-brand-600 hover:underline">Ver todos</Link>
      </div>
      {rows.length ? (
        <ul className="divide-y divide-slate-100 text-sm">
          {rows.map((m) => (
            <li key={m.id} className="flex items-center justify-between py-2">
              <span className="text-slate-600">{m.kind_label}{m.requester_name ? ` · ${m.requester_name}` : ''}<span className="block text-xs text-slate-400">{fmtDate(m.created_at)}</span></span>
              <span className={`font-medium ${m.direction === 'in' ? 'text-emerald-700' : 'text-slate-900'}`}>{m.direction === 'in' ? '+' : '−'}{fmtMoney(m.amount)}</span>
            </li>
          ))}
        </ul>
      ) : <p className="text-sm text-slate-400">Sin movimientos aprobados</p>}
    </div>
  )
}

function ReplenishModal({ box, onClose }) {
  const [amount, setAmount] = useState('')
  const [note, setNote] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const submit = async (e) => {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      await api(`/cashboxes/${box.id}/replenish/`, { method: 'POST', body: { amount, note } })
      onClose(true)
    } catch (err) {
      setError(apiErrorText(err))
      setBusy(false)
    }
  }

  return (
    <Modal open title={`Reponer efectivo · ${box.name}`} onClose={() => onClose(false)}>
      <form onSubmit={submit} className="space-y-4">
        {error && <Alert>{error}</Alert>}
        <p className="text-sm text-slate-500">Saldo actual: <b className="text-slate-900">{fmtMoney(box.balance, true)}</b></p>
        <div><label className="label" htmlFor="rp-amount">Monto a reponer (₡)</label><input id="rp-amount" className="input" type="number" min="0.01" step="0.01" required autoFocus value={amount} onChange={(e) => setAmount(e.target.value)} /></div>
        <div><label className="label" htmlFor="rp-note">Nota</label><input id="rp-note" className="input" maxLength={200} placeholder="Retiro del banco, fondo semanal…" value={note} onChange={(e) => setNote(e.target.value)} /></div>
        {amount && <p className="text-sm text-slate-500">Saldo después: <b className="text-slate-900">{fmtMoney(Number(box.balance) + Number(amount), true)}</b></p>}
        <div className="flex justify-end gap-2"><button type="button" className="btn-ghost" onClick={() => onClose(false)}>Cancelar</button><button className="btn-primary" disabled={busy}>{busy ? 'Registrando…' : 'Reponer y sellar'}</button></div>
      </form>
    </Modal>
  )
}
