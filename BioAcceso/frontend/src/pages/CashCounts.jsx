import { useCallback, useEffect, useState } from 'react'
import { Calculator, Plus } from 'lucide-react'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { apiErrorText, fmtDate, fmtMoney } from '../lib/format'
import { Alert, Empty, Loading, Modal, PageHeader, Pagination } from '../components/ui'

export default function CashCounts() {
  const { isAdmin } = useAuth()
  const [data, setData] = useState({ results: [], count: 0, loading: true })
  const [boxes, setBoxes] = useState([])
  const [box, setBox] = useState('')
  const [page, setPage] = useState(1)
  const [open, setOpen] = useState(false)

  const load = useCallback(() => {
    api(`/counts/?page=${page}${box ? `&cash_box=${box}` : ''}`).then(setData).catch(() => {})
  }, [page, box])
  useEffect(() => { load() }, [load])
  useEffect(() => { api('/cashboxes/?page_size=200').then((d) => setBoxes(d.results)).catch(() => {}) }, [open])

  return (
    <>
      <PageHeader title="Arqueos" subtitle="Conteo físico del efectivo frente al saldo esperado. Las diferencias generan un ajuste sellado en el libro."
        actions={
          <>
            <select className="input w-auto" value={box} onChange={(e) => { setBox(e.target.value); setPage(1) }} aria-label="Caja">
              <option value="">Todas las cajas</option>
              {boxes.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
            </select>
            {isAdmin && <button className="btn-primary" disabled={!boxes.length} onClick={() => setOpen(true)}><Plus size={16} /> Registrar arqueo</button>}
          </>
        } />
      <div className="card overflow-x-auto">
        <table className="w-full">
          <thead className="bg-slate-50"><tr>
            <th className="th">Fecha</th><th className="th">Caja</th><th className="th text-right">Esperado</th>
            <th className="th text-right">Contado</th><th className="th text-right">Diferencia</th><th className="th">Contó</th><th className="th">Nota</th>
          </tr></thead>
          <tbody className="divide-y divide-slate-100">
            {data.results.map((c) => {
              const diff = Number(c.difference)
              return (
                <tr key={c.id}>
                  <td className="td whitespace-nowrap">{fmtDate(c.created_at)}</td>
                  <td className="td">{c.cash_box_name}</td>
                  <td className="td whitespace-nowrap text-right">{fmtMoney(c.expected, true)}</td>
                  <td className="td whitespace-nowrap text-right">{fmtMoney(c.counted, true)}</td>
                  <td className={`td whitespace-nowrap text-right font-semibold ${diff < 0 ? 'text-rose-600' : diff > 0 ? 'text-emerald-600' : 'text-slate-500'}`}>
                    {diff > 0 ? '+' : ''}{fmtMoney(c.difference, true)}
                    <span className="block text-xs font-normal">{diff < 0 ? 'Faltante' : diff > 0 ? 'Sobrante' : 'Cuadra'}</span>
                  </td>
                  <td className="td">{c.counted_by_name || c.registered_by_name || '—'}<span className="block text-xs text-slate-400">{c.counted_by_name ? 'Rostro en terminal' : 'Panel'}</span></td>
                  <td className="td text-slate-500">{c.note || '—'}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
        {!data.results.length && (data.loading ? <Loading /> : <Empty><Calculator className="mx-auto mb-2" />Sin arqueos registrados</Empty>)}
        <Pagination page={page} count={data.count} onChange={setPage} />
      </div>
      {open && <CountModal boxes={boxes} onClose={(changed) => { setOpen(false); if (changed) load() }} />}
    </>
  )
}

function CountModal({ boxes, onClose }) {
  const [form, setForm] = useState({ cash_box: boxes[0]?.id || '', counted: '', note: '' })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const box = boxes.find((b) => b.id === form.cash_box)
  const diff = form.counted !== '' && box ? Number(form.counted) - Number(box.balance) : null

  const submit = async (e) => {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      await api(`/cashboxes/${form.cash_box}/counts/`, { method: 'POST', body: { counted: form.counted, note: form.note } })
      onClose(true)
    } catch (err) {
      setError(apiErrorText(err))
      setBusy(false)
    }
  }

  return (
    <Modal open title="Registrar arqueo" onClose={() => onClose(false)}>
      <form onSubmit={submit} className="space-y-4">
        {error && <Alert>{error}</Alert>}
        <div>
          <label className="label" htmlFor="c-box">Caja</label>
          <select id="c-box" className="input" value={form.cash_box} onChange={(e) => setForm({ ...form, cash_box: e.target.value })}>
            {boxes.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
          </select>
        </div>
        <p className="text-sm text-slate-500">Saldo esperado según el sistema: <b className="text-slate-900">{fmtMoney(box?.balance, true)}</b></p>
        <div><label className="label" htmlFor="c-counted">Efectivo contado (₡)</label><input id="c-counted" className="input" type="number" min="0" step="0.01" required autoFocus value={form.counted} onChange={(e) => setForm({ ...form, counted: e.target.value })} /></div>
        <div><label className="label" htmlFor="c-note">Nota</label><input id="c-note" className="input" maxLength={200} placeholder="Arqueo de cierre" value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} /></div>
        {diff !== null && (
          <p className={`rounded-xl p-3 text-sm ${diff < 0 ? 'bg-rose-50 text-rose-700' : diff > 0 ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-50 text-slate-600'}`}>
            {diff === 0 ? 'La caja cuadra: no se generará ajuste.' : `${diff < 0 ? 'Faltante' : 'Sobrante'} de ${fmtMoney(Math.abs(diff), true)}: se registrará un ajuste en el libro.`}
          </p>
        )}
        <div className="flex justify-end gap-2"><button type="button" className="btn-ghost" onClick={() => onClose(false)}>Cancelar</button><button className="btn-primary" disabled={busy}>{busy ? 'Registrando…' : 'Registrar arqueo'}</button></div>
      </form>
    </Modal>
  )
}
