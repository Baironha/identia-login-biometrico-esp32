import { useEffect, useRef, useState } from 'react'
import { Camera } from 'lucide-react'
import { biometricCancel, biometricStatus, humanError } from '../lib/api'
import { useTerminalCamera } from '../lib/useTerminalCamera'
import FaceMesh3D from './FaceMesh3D'

const STAGE_TEXT = {
  left_profile: { label: 'Perfil izquierdo', instruction: 'Gire su cara a la IZQUIERDA' },
  right_profile: { label: 'Perfil derecho', instruction: 'Gire su cara a la DERECHA' },
  front: { label: 'De frente', instruction: 'Mire de FRENTE' },
}

const STATUS_POLL_MS = 500
const SUCCESS = ['approved', 'registered_pending', 'completed']
const STOPPED = ['rejected', 'expired']

const STEP_DEFS = [
  { phase: 'waiting_terminal', label: 'Enviando solicitud a la terminal…' },
  { phase: 'waiting_code', label: 'Digite el código' },
  { phase: 'capturing', label: 'Capturando su rostro' },
  { phase: 'verifying', label: 'Verificando…' },
  { phase: 'done', label: 'Resultado' },
]

function clock(seconds) {
  const s = Math.max(0, seconds)
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

function outcomeText(status) {
  if (status?.reason === 'camera_unavailable') return 'Permita el acceso a la cámara y reintente'
  if (status?.status === 'expired' || status?.reason === 'timeout') return 'La solicitud venció'
  if (status?.status === 'rejected') return status.message || 'La terminal rechazó la solicitud.'
  return status?.message || ''
}

function Spinner() {
  return <span className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-brand-200 border-t-brand-600" aria-hidden="true" />
}

export function TerminalBanner({ link }) {
  const online = !!link?.online
  const label = link == null ? 'Comprobando la terminal…' : online ? 'Terminal conectada' : 'Terminal desconectada'
  return (
    <p className={`flex items-center gap-2 text-sm ${online ? 'text-emerald-700' : 'text-rose-700'}`} role="status">
      <span className={`h-2.5 w-2.5 rounded-full ${link == null ? 'bg-slate-300' : online ? 'bg-emerald-500' : 'bg-rose-500'}`} aria-hidden="true" />
      {label}{online && link.name ? ` · ${link.name}` : ''}
    </p>
  )
}

export function TerminalHelp({ link }) {
  if (!link || link.online) return null
  return <p className="text-sm text-rose-700">Abra el simulador de Wokwi y presione ▶</p>
}

function TimeBar({ secondsLeft, total }) {
  const pct = total > 0 ? Math.max(0, Math.min(100, (secondsLeft / total) * 100)) : 0
  return (
    <div className="space-y-1">
      <div className="h-2 overflow-hidden rounded-full bg-slate-200" role="progressbar"
        aria-valuemin={0} aria-valuemax={total} aria-valuenow={secondsLeft} aria-label="Tiempo restante">
        <div className="h-full bg-brand-600 transition-all" style={{ width: `${pct}%` }} />
      </div>
      <p className="text-xs tabular-nums text-slate-500">Quedan {clock(secondsLeft)}</p>
    </div>
  )
}

/**
 * Pasos de una solicitud biométrica ya creada.
 * `holdFailures` deja el error en esta pantalla (Reintentar) en lugar de cerrarla.
 */
export default function BiometricProgress({ session, onFinish, onCancel, onRetry, onUsePassword, holdFailures = false }) {
  const { request_id: id, poll_token: token, code, steps } = session
  const codeRequired = session.code_required !== false
  const stepDefs = codeRequired ? STEP_DEFS : STEP_DEFS.filter((s) => s.phase !== 'waiting_code')
  const [status, setStatus] = useState({
    status: 'waiting_terminal', phase: 'waiting_terminal', stage: steps[0], filled: 0, required: 0,
    message: '', stages_done: [], terminal: null, seconds_left: session.expires_in,
  })
  const [clock, setClock] = useState({ phase: 'waiting_terminal', age: 0 })
  const [retrying, setRetrying] = useState(false)
  const [localError, setLocalError] = useState('')
  const phase = status.phase || 'waiting_terminal'
  const finished = useRef(false)
  const onFinishRef = useRef(onFinish)
  useEffect(() => { onFinishRef.current = onFinish }, [onFinish])
  useEffect(() => { finished.current = false }, [id])

  const capturing = phase === 'capturing'
  const camera = useTerminalCamera({ requestId: id, pollToken: token, enabled: true, capturing })

  useEffect(() => {
    let alive = true
    const tick = async () => {
      try {
        const s = await biometricStatus(id, token)
        if (!alive || finished.current) return
        setStatus(s)
        const success = SUCCESS.includes(s.status)
        const stopped = STOPPED.includes(s.status)
        if (success || (stopped && !holdFailures)) {
          finished.current = true
          onFinishRef.current(s)
        }
      } catch {
        /* red intermitente: se reintenta en el siguiente ciclo */
      }
    }
    tick()
    const poll = setInterval(tick, STATUS_POLL_MS)
    return () => { alive = false; clearInterval(poll) }
  }, [id, token, holdFailures])

  useEffect(() => {
    const started = Date.now()
    const tick = () => setClock({ phase, age: Math.floor((Date.now() - started) / 1000) })
    const first = setTimeout(tick, 0)
    const id = setInterval(tick, 1000)
    return () => { clearTimeout(first); clearInterval(id) }
  }, [phase])

  const phaseAge = clock.phase === phase ? clock.age : 0
  const secondsLeft = typeof status.seconds_left === 'number' ? status.seconds_left : session.expires_in
  const success = SUCCESS.includes(status.status)
  const timedOut = secondsLeft === 0 && !success
  const current = Math.max(0, stepDefs.findIndex((s) => s.phase === phase))
  const disconnected = status.terminal?.online === false && !success
  const slowTerminal = phase === 'waiting_terminal' && phaseAge >= 30 && !timedOut
  const showRetry = !!onRetry && (slowTerminal || timedOut || STOPPED.includes(status.status))

  const notices = []
  if (localError) notices.push({ tone: 'rose', text: localError })
  if (disconnected) notices.push({ tone: 'rose', text: 'Se perdió la conexión con la terminal' })
  if (phase === 'waiting_terminal' && phaseAge >= 10 && phaseAge < 30 && !timedOut) {
    notices.push({ tone: 'amber', text: 'La terminal aún no responde. Verifique que Wokwi esté corriendo.' })
  }
  if (slowTerminal) notices.push({ tone: 'rose', text: 'La terminal no respondió. Puede reintentar o cancelar.' })
  if (codeRequired && phase === 'waiting_code' && phaseAge >= 45 && !timedOut) {
    notices.push({ tone: 'amber', text: '¿Ya digitó el código en la terminal?' })
  }
  if (camera.state === 'denied' || camera.state === 'unavailable' || status.reason === 'camera_unavailable') {
    notices.push({ tone: 'rose', text: 'Permita el acceso a la cámara y reintente' })
  }
  if (timedOut || status.status === 'expired' || status.reason === 'timeout') {
    notices.push({ tone: 'rose', text: 'La solicitud venció' })
  } else if (STOPPED.includes(status.status) && status.reason !== 'camera_unavailable') {
    notices.push({ tone: 'rose', text: outcomeText(status) })
  } else if (success && status.message) {
    notices.push({ tone: 'emerald', text: status.message })
  }

  const cancel = async () => {
    finished.current = true
    await biometricCancel(id, token).catch(() => null)
    onCancel()
  }

  const retry = async () => {
    if (!onRetry || retrying) return
    setRetrying(true)
    setLocalError('')
    try {
      await onRetry()
    } catch (err) {
      setLocalError(humanError(err))
    } finally {
      setRetrying(false)
    }
  }

  const timeBar = <TimeBar secondsLeft={secondsLeft} total={session.expires_in} />

  const stagesDone = status.stages_done || []
  const required = status.required || 1
  const stage = status.stage || steps[0]
  const progress = steps.length ? Math.min(1, (stagesDone.length + (stagesDone.includes(stage) ? 0 : (status.filled || 0) / required)) / steps.length) : 0
  const stageText = STAGE_TEXT[stage] || STAGE_TEXT.front
  // Mensajes genéricos del backend que NO son una corrección de posición
  const GENERIC = ['Siga las indicaciones de la terminal', 'OK', 'Conectando con la terminal…']
  const correction = capturing && status.message && status.message !== stageText.instruction && !GENERIC.includes(status.message)
    ? status.message : ''
  // La vista previa va en espejo: la izquierda del usuario es la izquierda de la pantalla
  const arrow = capturing && !success ? (stage === 'left_profile' ? 'left' : stage === 'right_profile' ? 'right' : null) : null
  const cameraOff = camera.state === 'denied' || camera.state === 'unavailable'
  let overlayText = codeRequired ? 'Mire la terminal Identia' : 'Conectando con la terminal…'
  if (phase === 'waiting_code' && codeRequired) overlayText = `Digite ${code} en la terminal y presione #`
  else if (capturing) overlayText = correction || stageText.instruction
  else if (phase === 'verifying') overlayText = 'Verificando…'
  else if (success) overlayText = 'Listo'
  if (timedOut || status.status === 'expired') overlayText = 'La solicitud venció'
  else if (STOPPED.includes(status.status)) overlayText = 'No se pudo completar'

  return (
    <div className="space-y-4">
      {/* Cámara: es la parte principal del registro */}
      <div className="relative aspect-[4/3] w-full overflow-hidden rounded-2xl bg-slate-950 shadow-inner">
        <video ref={camera.videoRef} autoPlay playsInline muted className="h-full w-full -scale-x-100 object-cover" />
        <div className={`pointer-events-none absolute left-1/2 top-[8%] h-[78%] w-[46%] -translate-x-1/2 rounded-[50%] border-[3px] transition-colors ${
          success ? 'border-emerald-400' : correction ? 'border-amber-300' : capturing ? 'border-sky-300' : 'border-white/50'}`} />
        {arrow && (
          <div className={`pointer-events-none absolute top-1/2 -translate-y-1/2 ${arrow === 'left' ? 'left-3 sm:left-6' : 'right-3 sm:right-6'}`} aria-hidden="true">
            <div className={`flex h-16 w-16 items-center justify-center rounded-full bg-sky-500/80 text-4xl font-bold text-white shadow-lg sm:h-20 sm:w-20 sm:text-5xl ${
              arrow === 'left' ? 'animate-nudge-left' : 'animate-nudge-right'}`}>
              {arrow === 'left' ? '←' : '→'}
            </div>
          </div>
        )}
        {capturing && !arrow && !success && (
          <div className="pointer-events-none absolute left-1/2 top-[8%] h-[78%] w-[46%] -translate-x-1/2 animate-pulse rounded-[50%] ring-4 ring-sky-300/40" aria-hidden="true" />
        )}
        <div className="absolute right-3 top-3 rounded-2xl bg-[#071a33]/85 p-1 ring-1 ring-sky-400/30 backdrop-blur">
          <FaceMesh3D stage={stage} progress={progress} done={success} size={150} />
        </div>
        <div className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/80 via-black/40 to-transparent px-4 pb-3 pt-10">
          <p aria-live="polite" className={`text-center text-lg font-semibold sm:text-xl ${correction ? 'text-amber-300' : 'text-white'}`}>{overlayText}</p>
          <ol className="mt-2 flex flex-wrap justify-center gap-1.5">
            {steps.map((s) => {
              const ok = stagesDone.includes(s) || success
              return (
                <li key={s} className={`rounded-full px-2.5 py-0.5 text-xs ${
                  ok ? 'bg-emerald-500/90 text-white' : s === stage && capturing ? 'bg-sky-500/90 text-white' : 'bg-white/15 text-white/80'}`}>
                  {ok ? '✓ ' : ''}{STAGE_TEXT[s]?.label || s}
                </li>
              )
            })}
          </ol>
        </div>
        {cameraOff && (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-slate-950/80 text-sm text-white">
            <Camera size={28} />
            <p>No hay acceso a la cámara</p>
            <button type="button" className="btn-primary" onClick={camera.retry}>Reintentar la cámara</button>
          </div>
        )}
      </div>

      {codeRequired && phase === 'waiting_code' && !timedOut && (
        <div className="flex items-center justify-center gap-4 rounded-xl bg-slate-50 p-3">
          <p className="font-mono text-5xl font-semibold tracking-widest text-slate-900" aria-label={`Código ${code.split('').join(' ')}`}>{code}</p>
          <p className="max-w-[16rem] text-xs text-slate-500">Digite este código en la terminal y presione <b>#</b>. Si usted no inició esta solicitud, presione <b>D</b> (&ldquo;No fui yo&rdquo;).</p>
        </div>
      )}

      <ol className="flex flex-wrap gap-x-4 gap-y-2">
        {stepDefs.map((step, i) => {
          const done = i < current || (success && i === current)
          const active = i === current && !success
          const label = step.phase === 'waiting_code' ? `Código ${code}` : step.label
          return (
            <li key={step.phase} className="flex items-center gap-1.5" aria-current={active ? 'step' : undefined}>
              <span className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[10px] ${
                done ? 'bg-emerald-100 text-emerald-700' : active ? 'bg-brand-50 text-brand-700' : 'bg-slate-100 text-slate-400'}`}>
                {done ? '✓' : active ? <Spinner /> : i + 1}
              </span>
              <span className={`text-xs ${active ? 'font-medium text-slate-900' : done ? 'text-slate-600' : 'text-slate-400'}`}>{label}</span>
            </li>
          )
        })}
      </ol>

      <div aria-live="polite" className="space-y-2">
        {notices.map((n) => (
          <p key={n.text} className={`rounded-xl px-3 py-2 text-sm ${
            n.tone === 'amber' ? 'bg-amber-50 text-amber-800' : n.tone === 'emerald' ? 'bg-emerald-50 text-emerald-800' : 'bg-rose-50 text-rose-800'}`}>
            {n.text}
          </p>
        ))}
      </div>

      <p className="flex gap-2 text-xs text-slate-500"><Camera size={14} className="mt-0.5 shrink-0" />
        La cámara solo toma imágenes cuando la terminal lo ordena. Las imágenes no se guardan.</p>

      {timeBar}

      <div className="flex flex-wrap items-center justify-end gap-2 text-sm">
        {showRetry && (
          <button type="button" className="btn-primary" onClick={retry} disabled={retrying}>
            {retrying ? 'Reintentando…' : 'Reintentar'}
          </button>
        )}
        {showRetry && onUsePassword && (
          <button type="button" className="btn-ghost" onClick={onUsePassword}>Usar contraseña</button>
        )}
        <button type="button" className="btn-ghost" onClick={cancel}>Cancelar</button>
      </div>
    </div>
  )
}
