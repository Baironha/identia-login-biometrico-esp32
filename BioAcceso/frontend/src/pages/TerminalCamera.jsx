import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Camera, LogOut } from 'lucide-react'
import { api, cameraFrames, cameraOrders, cameraStartCount, cameraState } from '../lib/api'
import { useAuth } from '../lib/auth'
import { apiErrorText } from '../lib/format'
import { useTerminalCamera } from '../lib/useTerminalCamera'
import FaceEnrollRing from '../components/FaceEnrollRing'
import { Alert } from '../components/ui'

/**
 * Se deja abierta junto a la caja. Responde las órdenes de captura de retiros y arqueos
 * (y, si llega primero, las de login o enrolamiento de esa terminal).
 */
export default function TerminalCamera() {
  const { user, logout } = useAuth()
  const [terminals, setTerminals] = useState([])
  const [terminalId, setTerminalId] = useState('')
  const [ring, setRing] = useState(null)
  const [counted, setCounted] = useState('')
  const [note, setNote] = useState('')
  const [msg, setMsg] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    api('/terminals/?page_size=200')
      .then((d) => {
        const rows = d?.results || []
        setTerminals(rows)
        setTerminalId((current) => current || rows[0]?.id || '')
      })
      .catch((e) => setError(e.message))
  }, [])

  const pollOrders = useCallback(() => (terminalId ? cameraOrders(terminalId) : Promise.resolve(null)), [terminalId])
  const sendFrame = useCallback(
    (orderId, image) => cameraFrames(terminalId, orderId, image),
    [terminalId],
  )
  const camera = useTerminalCamera({
    enabled: Boolean(terminalId),
    capturing: Boolean(terminalId),
    pollOrders,
    sendFrame,
  })

  useEffect(() => {
    if (!terminalId) return undefined
    let alive = true
    const tick = () => cameraState(terminalId).then((s) => { if (alive) setRing(s) }).catch(() => null)
    tick()
    const id = setInterval(tick, 500)
    return () => { alive = false; clearInterval(id) }
  }, [terminalId])

  const startCount = async (e) => {
    e.preventDefault()
    setError('')
    setMsg('')
    try {
      await cameraStartCount(terminalId, counted, note)
      setMsg('Arqueo iniciado. El supervisor debe mirar la cámara.')
      setCounted('')
      setNote('')
    } catch (err) {
      setError(apiErrorText(err))
    }
  }

  return (
    <div className="mx-auto flex min-h-screen max-w-3xl flex-col gap-6 px-4 py-8">
      <header className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Cámara de caja</h1>
          <p className="mt-1 text-sm text-slate-500">
            Déjela abierta junto a la caja. Toma un cuadro solo cuando la terminal lo pide. No se guardan fotos.
          </p>
        </div>
        <button type="button" className="btn-ghost" onClick={logout}><LogOut size={16} /> Salir</button>
      </header>

      {user?.role === 'admin' && <Link to="/" className="text-sm text-brand-600 hover:underline">Volver al panel</Link>}
      {error && <Alert>{error}</Alert>}
      {msg && <Alert tone="ok">{msg}</Alert>}

      <label className="block text-sm">
        <span className="label">Terminal</span>
        <select className="input" value={terminalId} onChange={(e) => setTerminalId(e.target.value)} aria-label="Terminal">
          {terminals.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
        </select>
      </label>

      <div className="card space-y-4 p-6">
        {ring?.stages?.length ? (
          <FaceEnrollRing steps={ring.stages} stage={ring.stage} filled={ring.filled} required={ring.required || 4}
            message={ring.message} stagesDone={ring.stages_done} />
        ) : (
          <p className="text-center text-sm text-slate-500">Esperando un retiro o un arqueo en la terminal.</p>
        )}
        {ring?.title && <p className="text-center text-sm font-medium text-slate-700">{ring.title}</p>}

        <div className="flex items-center gap-3 rounded-xl bg-slate-50 p-3">
          <div className="relative h-36 w-52 shrink-0 overflow-hidden rounded-lg bg-slate-900">
            <video ref={camera.videoRef} autoPlay playsInline muted className="h-full w-full -scale-x-100 object-cover" />
            <div className="pointer-events-none absolute inset-x-8 inset-y-4 rounded-[50%] border-2 border-white/60" />
          </div>
          <div className="text-sm text-slate-500">
            {camera.state === 'denied' || camera.state === 'unavailable' ? (
              <>
                <p className="font-medium text-rose-700">
                  {camera.state === 'denied' ? 'El navegador no tiene permiso para usar la cámara.' : 'No se encontró una cámara.'}
                </p>
                <button type="button" className="mt-2 font-medium text-brand-600 hover:underline" onClick={camera.retry}>Reintentar</button>
              </>
            ) : (
              <p className="flex gap-2"><Camera size={16} className="mt-0.5 shrink-0" /> Cámara lista. Los cuadros no se almacenan.</p>
            )}
          </div>
        </div>
      </div>

      <form onSubmit={startCount} className="card space-y-3 p-6">
        <h2 className="font-semibold text-slate-900">Arqueo desde la caja</h2>
        <p className="text-sm text-slate-500">El supervisor mira esta cámara. La identificación es 1:N contra los empleados activos.</p>
        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label className="label" htmlFor="counted">Efectivo contado</label>
            <input id="counted" className="input" required inputMode="decimal" value={counted} onChange={(e) => setCounted(e.target.value)} />
          </div>
          <div>
            <label className="label" htmlFor="count-note">Nota</label>
            <input id="count-note" className="input" maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} />
          </div>
        </div>
        <button className="btn-primary" disabled={!terminalId}>Iniciar arqueo</button>
      </form>
    </div>
  )
}
