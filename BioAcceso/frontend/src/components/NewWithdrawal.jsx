import { useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Banknote, CheckCircle2, ScanFace, XCircle } from 'lucide-react'
import { humanError, withdrawStart } from '../lib/api'
import { useTerminalLink } from '../lib/useTerminalLink'
import { CATEGORIES, fmtMoney } from '../lib/format'
import { Alert, Modal } from './ui'
import BiometricProgress, { TerminalBanner, TerminalHelp } from './BiometricProgress'

const EMPTY = { amount: '', category: 'petty', note: '' }

/**
 * Retiro de caja chica desde el panel. Es una acción sensible: antes de descontar el saldo,
 * la terminal verifica el rostro de quien lo pide (1:1, de frente y un perfil al azar).
 * Si coincide, el backend aprueba, sella en el libro y el relé abre la gaveta.
 */
export default function NewWithdrawal({ onDone }) {
  const link = useTerminalLink()
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState(EMPTY)
  const [session, setSession] = useState(null)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState(null)
  const lock = useRef(false)

  const close = () => { setOpen(false); setSession(null); setError(null) }
  const reset = () => { close(); setResult(null); setForm(EMPTY) }

  const start = async (e) => {
    e?.preventDefault?.()
    if (lock.current) return
    lock.current = true
    setError(null)
    setBusy(true)
    try {
      const s = await withdrawStart(form)
      setResult(null)
      setOpen(true)
      setSession(s)
    } catch (err) {
      setOpen(true)
      setResult(null)
      setError({ text: humanError(err), noFace: err?.data?.code === 'no_face', fields: err?.data })
    } finally {
      setBusy(false)
      lock.current = false
    }
  }

  const onFinish = (s) => {
    setSession(null)
    setOpen(false)
    setResult(s)
    onDone?.()
  }

  const ok = result?.status === 'approved'
  const amount = Number(form.amount)

  return (
    <>
      <button className="btn-primary" onClick={() => { setResult(null); setError(null); setOpen(true) }}>
        <Banknote size={16} /> Nuevo retiro
      </button>

      <Modal open={open} title={session ? 'Verifique su rostro' : 'Nuevo retiro de caja chica'} onClose={close} wide={!!session}>
        {session ? (
          <div className="space-y-3">
            <p className="text-sm text-slate-600">
              Retiro de <b>{fmtMoney(session.movement?.amount ?? amount)}</b> · {session.movement?.category_label}.
              {' '}El dinero sale solo si su rostro coincide.
            </p>
            <BiometricProgress session={session} onFinish={onFinish} onCancel={close} />
          </div>
        ) : (
          <form onSubmit={start} className="space-y-4">
            <TerminalBanner link={link} />
            {error && (
              <Alert>
                {error.text || 'Revise los datos'}
                {error.noFace && <> <Link className="font-medium underline" to="/seguridad">Ir a Seguridad</Link></>}
              </Alert>
            )}
            <div>
              <label className="label" htmlFor="w-amount">Monto (₡)</label>
              <input id="w-amount" type="number" min="1" step="1" inputMode="numeric" className="input text-lg" required autoFocus
                value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} />
              {error?.fields?.amount && <p className="mt-1 text-xs text-rose-600">{error.fields.amount}</p>}
            </div>
            <div>
              <label className="label" htmlFor="w-cat">Concepto</label>
              <select id="w-cat" className="input" value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })}>
                {CATEGORIES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
            </div>
            <div>
              <label className="label" htmlFor="w-note">Detalle (opcional)</label>
              <input id="w-note" className="input" maxLength={200} placeholder="Ej.: compra de papelería"
                value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} />
            </div>
            <p className="flex gap-2 rounded-xl bg-brand-50 p-3 text-xs text-brand-700">
              <ScanFace size={16} className="shrink-0" aria-hidden="true" />
              Por seguridad, la terminal Identia verificará su rostro antes de entregar el efectivo. No tiene que tocar nada.
            </p>
            <button className="btn-primary w-full py-2.5" disabled={busy || !link?.online}>
              {busy && <span className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-white/40 border-t-white" aria-hidden="true" />}
              {busy ? 'Conectando…' : 'Continuar con verificación facial'}
            </button>
            <TerminalHelp link={link} />
          </form>
        )}
      </Modal>

      <Modal open={!!result && ok} title="Retiro autorizado" onClose={reset}>
        <div className="space-y-4 text-center">
          <CheckCircle2 size={56} className="mx-auto text-emerald-500" />
          <p className="text-2xl font-semibold text-slate-900">{fmtMoney(result?.movement?.amount)}</p>
          <p className="text-sm text-slate-600">
            Su rostro fue verificado. Retire el efectivo de la gaveta.
            {result?.movement?.balance_after != null && <><br />Saldo de la caja: <b>{fmtMoney(result.movement.balance_after)}</b></>}
            {result?.movement?.sequence && <><br /><span className="text-xs text-slate-400">Sellado en el libro · n.º {result.movement.sequence}</span></>}
          </p>
          <button type="button" className="btn-primary w-full py-2.5" onClick={reset} autoFocus>Aceptar</button>
        </div>
      </Modal>

      <Modal open={!!result && !ok} title="El retiro no se hizo" onClose={reset}>
        <div className="space-y-4 text-center">
          <XCircle size={56} className="mx-auto text-rose-500" />
          <p className="text-sm text-slate-600">{result?.message || 'No se pudo verificar su rostro.'}</p>
          <p className="text-xs text-slate-400">No se descontó dinero de la caja.</p>
          <div className="flex gap-2">
            <button type="button" className="btn-ghost flex-1" onClick={reset}>Cancelar</button>
            <button type="button" className="btn-primary flex-1" onClick={() => start()} disabled={busy} autoFocus>Reintentar</button>
          </div>
        </div>
      </Modal>
    </>
  )
}
