import { useRef, useState } from 'react'
import { Link, Navigate, useNavigate } from 'react-router-dom'
import { CheckCircle2, ScanFace, Wallet, XCircle } from 'lucide-react'
import eyeIcon from '../access/icons/eye.svg'
import eyeOffIcon from '../access/icons/eye-off.svg'
import { humanError, registerStart } from '../lib/api'
import { useAuth } from '../lib/auth'
import { useTerminalLink } from '../lib/useTerminalLink'
import { Alert, Modal } from '../components/ui'
import BiometricProgress, { TerminalBanner, TerminalHelp } from '../components/BiometricProgress'

const CONSENT = 'Autorizo a Identia a capturar mi rostro (perfil izquierdo, perfil derecho y de frente) para verificar mi identidad. '
  + 'Solo se guarda una plantilla facial cifrada; las imágenes no se guardan y puedo eliminar mi rostro en cualquier momento.'

function strength(pwd) {
  let s = 0
  if (pwd.length >= 12) s++
  if (pwd.length >= 16) s++
  if (/[A-Z]/.test(pwd) && /[a-z]/.test(pwd)) s++
  if (/\d/.test(pwd)) s++
  if (/[^A-Za-z0-9]/.test(pwd)) s++
  return Math.min(s, 4)
}
const STRENGTH = ['Muy débil', 'Débil', 'Aceptable', 'Buena', 'Fuerte']

export default function Register() {
  const { user } = useAuth()
  const navigate = useNavigate()
  const [form, setForm] = useState({ full_name: '', email: '', password: '', confirm: '', consent: false })
  const [showPassword, setShowPassword] = useState(false)
  const [errors, setErrors] = useState({})
  const [session, setSession] = useState(null)
  const [result, setResult] = useState(null)
  const [busy, setBusy] = useState(false)
  const lock = useRef(false)
  const link = useTerminalLink()

  if (user) return <Navigate to="/" replace />

  const set = (k) => (e) => setForm({ ...form, [k]: e.target.type === 'checkbox' ? e.target.checked : e.target.value })

  const submit = async (e) => {
    e?.preventDefault?.()
    if (lock.current) return
    if (form.password !== form.confirm) {
      setErrors({ confirm: ['Las contraseñas no coinciden'] })
      return
    }
    lock.current = true
    setErrors({})
    setBusy(true)
    try {
      const { full_name, email, password, consent } = form
      setSession(await registerStart({ full_name, email, password, consent }))
    } catch (err) {
      const text = humanError(err)
      setErrors(err.data && !err.data.detail && err.status !== 429 ? err.data : { detail: [text] })
      if (!e) throw new Error(text)
    } finally {
      setBusy(false)
      lock.current = false
    }
  }

  const SUCCESS = ['approved', 'registered_pending', 'completed']
  const onFinish = (s) => { setSession(null); setResult(s) }
  const succeeded = result && SUCCESS.includes(result.status)
  const failed = result && !succeeded
  const goLogin = () => navigate('/login', { replace: true })
  const retry = async () => {
    setResult(null)
    try { await submit() } catch { /* el error queda en el formulario */ }
  }
  const level = strength(form.password)
  const fieldError = (k) => errors[k] && <p className="mt-1 text-xs text-rose-600">{errors[k].join(' ')}</p>

  let body
  if (session) {
    body = (
      <BiometricProgress session={session} onFinish={onFinish} onCancel={() => setSession(null)} />
    )
  } else {
    body = (
      <form onSubmit={submit} className="space-y-4">
        <TerminalBanner link={link} />
        {errors.detail && <Alert>{errors.detail.join(' ')}</Alert>}
        <div>
          <label className="label" htmlFor="fn">Nombre completo</label>
          <input id="fn" className="input" autoComplete="name" required value={form.full_name} onChange={set('full_name')} />
          {fieldError('full_name')}
        </div>
        <div>
          <label className="label" htmlFor="em">Correo electrónico</label>
          <input id="em" type="email" className="input" autoComplete="email" inputMode="email" required value={form.email} onChange={set('email')} />
          {fieldError('email')}
        </div>
        <div>
          <label className="label" htmlFor="pw">Contraseña</label>
          <div className="relative">
            <input id="pw" type={showPassword ? 'text' : 'password'} className="input pr-10" autoComplete="new-password" required minLength={12}
              value={form.password} onChange={set('password')} aria-describedby="pw-strength" />
            <button type="button" onClick={() => setShowPassword((v) => !v)}
              aria-label={showPassword ? 'Ocultar contraseña' : 'Mostrar contraseña'} aria-pressed={showPassword}
              className="absolute inset-y-0 right-0 flex items-center px-3 opacity-80 hover:opacity-100">
              <img src={showPassword ? eyeOffIcon : eyeIcon} alt="" width={18} height={18} />
            </button>
          </div>
          <div className="mt-2 flex gap-1" aria-hidden="true">
            {[0, 1, 2, 3].map((i) => (
              <span key={i} className={`h-1 flex-1 rounded-full ${i < level ? (level >= 3 ? 'bg-emerald-500' : 'bg-amber-400') : 'bg-slate-200'}`} />
            ))}
          </div>
          <p id="pw-strength" className="mt-1 text-xs text-slate-500">
            {form.password ? STRENGTH[level] : 'Mínimo 12 caracteres'}
          </p>
          {fieldError('password')}
        </div>
        <div>
          <label className="label" htmlFor="pc">Confirmar contraseña</label>
          <input id="pc" type={showPassword ? 'text' : 'password'} className="input" autoComplete="new-password" required
            value={form.confirm} onChange={set('confirm')} />
          {fieldError('confirm')}
        </div>
        <label className="flex gap-3 rounded-xl bg-slate-50 p-3 text-xs text-slate-600">
          <input type="checkbox" className="mt-0.5 h-4 w-4 shrink-0" checked={form.consent} onChange={set('consent')} required />
          <span>{CONSENT}</span>
        </label>
        {fieldError('consent')}
        <button className="btn-primary w-full py-2.5" disabled={busy || !link?.online}>
          {busy
            ? <span className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-white/40 border-t-white" aria-hidden="true" />
            : <ScanFace size={18} />}
          {busy ? 'Conectando…' : 'Registrar mi rostro'}
        </button>
        <TerminalHelp link={link} />
        <p className="text-center text-sm text-slate-500">
          ¿Ya tiene cuenta? <Link to="/login" className="font-medium text-brand-600 hover:underline">Inicie sesión</Link>
        </p>
      </form>
    )
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-50 p-6">
      <div className={`card w-full space-y-5 p-6 sm:p-8 ${session ? 'max-w-2xl' : 'max-w-md'}`}>
        <div className="flex items-center gap-3">
          <div className="rounded-xl bg-brand-600 p-2 text-white"><Wallet size={20} /></div>
          <div>
            <h1 className="text-lg font-semibold text-slate-900">Crear cuenta</h1>
            <p className="text-xs text-slate-500">La terminal Identia registrará su rostro en 3 etapas</p>
          </div>
        </div>
        {body}
      </div>

      <Modal open={!!succeeded} title="Registro exitoso" onClose={goLogin}>
        <div className="space-y-4 text-center">
          <CheckCircle2 size={56} className="mx-auto text-emerald-500" />
          <p className="text-sm text-slate-600">Su cuenta fue creada y su rostro quedó registrado. Ya puede iniciar sesión con su rostro o con su contraseña.</p>
          <button type="button" className="btn-primary w-full py-2.5" onClick={goLogin} autoFocus>Aceptar</button>
        </div>
      </Modal>

      <Modal open={!!failed} title="No se pudo completar el registro" onClose={goLogin}>
        <div className="space-y-4 text-center">
          <XCircle size={56} className="mx-auto text-rose-500" />
          <p className="text-sm text-slate-600">{result?.message || 'Ocurrió un problema durante el registro.'}</p>
          <div className="flex gap-2">
            <button type="button" className="btn-ghost flex-1" onClick={goLogin}>Cancelar</button>
            <button type="button" className="btn-primary flex-1" onClick={retry} disabled={busy} autoFocus>Reintentar</button>
          </div>
        </div>
      </Modal>
    </div>
  )
}
