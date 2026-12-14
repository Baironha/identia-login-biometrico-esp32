import { useRef, useState } from 'react'
import { Link, Navigate, useNavigate } from 'react-router-dom'
import { KeyRound, Lock, ScanFace, ShieldCheck, Wallet } from 'lucide-react'
import eyeIcon from '../access/icons/eye.svg'
import eyeOffIcon from '../access/icons/eye-off.svg'
import { biometricStart, humanError } from '../lib/api'
import { useAuth } from '../lib/auth'
import { useTerminalLink } from '../lib/useTerminalLink'
import { Alert } from '../components/ui'
import BiometricProgress, { TerminalBanner, TerminalHelp } from '../components/BiometricProgress'

function OtpField({ value, onChange }) {
  return (
    <div>
      <label className="label" htmlFor="otp">Código de verificación (MFA)</label>
      <input id="otp" className="input text-center text-lg tracking-[0.5em]" inputMode="numeric" autoComplete="one-time-code"
        maxLength={6} required autoFocus value={value} onChange={(e) => onChange(e.target.value.replace(/\D/g, ''))} />
      <p className="mt-2 text-xs text-slate-500">Abra Google Authenticator o Authy e ingrese el código de 6 dígitos.</p>
    </div>
  )
}

function PasswordLogin() {
  const { login } = useAuth()
  const navigate = useNavigate()
  const [form, setForm] = useState({ email: '', password: '', otp: '' })
  const [needOtp, setNeedOtp] = useState(false)
  const [showPassword, setShowPassword] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const submit = async (e) => {
    e.preventDefault()
    setError('')
    setBusy(true)
    try {
      const data = await login(form.email, form.password, needOtp ? form.otp : undefined)
      if (data.mfa_required) {
        setNeedOtp(true)
      } else {
        navigate('/', { replace: true })
      }
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="space-y-5">
      {error && <Alert>{error}</Alert>}
      {!needOtp ? (
        <>
          <div>
            <label className="label" htmlFor="u">Correo electrónico</label>
            <input id="u" type="email" className="input" autoComplete="email" inputMode="email" required value={form.email}
              onChange={(e) => setForm({ ...form, email: e.target.value })} />
          </div>
          <div>
            <label className="label" htmlFor="p">Contraseña</label>
            <div className="relative">
              <input id="p" type={showPassword ? 'text' : 'password'} className="input pr-10" autoComplete="current-password" required
                value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
              <button type="button" onClick={() => setShowPassword((v) => !v)}
                aria-label={showPassword ? 'Ocultar contraseña' : 'Mostrar contraseña'} aria-pressed={showPassword}
                title={showPassword ? 'Ocultar contraseña' : 'Mostrar contraseña'}
                className="absolute inset-y-0 right-0 flex items-center px-3 opacity-80 hover:opacity-100 focus-visible:opacity-100 focus-visible:outline-none">
                <img src={showPassword ? eyeOffIcon : eyeIcon} alt="" width={18} height={18} />
              </button>
            </div>
          </div>
        </>
      ) : (
        <OtpField value={form.otp} onChange={(otp) => setForm({ ...form, otp })} />
      )}
      <button className="btn-primary w-full py-2.5" disabled={busy}>{busy ? 'Verificando…' : needOtp ? 'Verificar' : 'Entrar'}</button>
      <p className="text-center text-xs text-slate-400">Tras 5 intentos fallidos la cuenta se bloquea 15 minutos.</p>
    </form>
  )
}

function BiometricLogin({ onUsePassword }) {
  const { loginWithBiometric } = useAuth()
  const navigate = useNavigate()
  const [email, setEmail] = useState('')
  const [session, setSession] = useState(null)
  const [step, setStep] = useState('email') // email | session | otp | result
  const [otp, setOtp] = useState('')
  const [result, setResult] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const lock = useRef(false)
  const link = useTerminalLink()

  const start = async (e) => {
    e?.preventDefault?.()
    if (lock.current) return
    lock.current = true
    setError('')
    setBusy(true)
    try {
      setSession(await biometricStart(email))
      setStep('session')
    } catch (err) {
      const text = humanError(err)
      setError(text)
      if (!e) throw new Error(text)
    } finally {
      setBusy(false)
      lock.current = false
    }
  }

  const complete = async (code) => {
    setBusy(true)
    setError('')
    try {
      const data = await loginWithBiometric(session.request_id, session.poll_token, code)
      if (data.mfa_required) setStep('otp')
      else navigate('/', { replace: true })
    } catch (err) {
      if (step === 'otp') setError(err.message)
      else { setResult(err.message); setStep('result') }
    } finally {
      setBusy(false)
    }
  }

  const onFinish = (s) => {
    if (s.status === 'approved') complete()
    else { setResult(s.message); setStep('result') }
  }

  const reset = () => { setSession(null); setStep('email'); setResult(''); setError(''); setOtp('') }

  if (step === 'session') {
    return (
      <div className="space-y-4">
        {busy && <Alert tone="ok">Identidad verificada. Entrando…</Alert>}
        <BiometricProgress session={session} holdFailures onFinish={onFinish} onCancel={reset}
          onRetry={() => start()} onUsePassword={onUsePassword} />
      </div>
    )
  }
  if (step === 'otp') {
    return (
      <form onSubmit={(e) => { e.preventDefault(); complete(otp) }} className="space-y-5">
        {error && <Alert>{error}</Alert>}
        <OtpField value={otp} onChange={setOtp} />
        <button className="btn-primary w-full py-2.5" disabled={busy}>{busy ? 'Verificando…' : 'Verificar'}</button>
      </form>
    )
  }
  if (step === 'result') {
    return (
      <div className="space-y-4">
        <Alert>{result || 'No se pudo verificar. Use su contraseña.'}</Alert>
        <div className="flex gap-2">
          <button type="button" className="btn-primary flex-1" onClick={() => start()} disabled={busy}>Reintentar</button>
          <button type="button" className="btn-ghost flex-1" onClick={onUsePassword}>Usar contraseña</button>
        </div>
      </div>
    )
  }
  return (
    <form onSubmit={start} className="space-y-5">
      <TerminalBanner link={link} />
      {error && <Alert>{error}</Alert>}
      <div>
        <label className="label" htmlFor="be">Correo electrónico</label>
        <input id="be" type="email" className="input" autoComplete="email" inputMode="email" required value={email}
          onChange={(e) => setEmail(e.target.value)} />
      </div>
      <button className="btn-primary w-full py-2.5" disabled={busy || !link?.online}>
        {busy && <span className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-white/40 border-t-white" aria-hidden="true" />}
        {busy ? 'Conectando…' : 'Continuar'}
      </button>
      <TerminalHelp link={link} />
      <p className="text-center text-xs text-slate-400">La terminal Identia guiará la captura de su rostro con su cámara. No tiene que tocar nada.</p>
    </form>
  )
}

export default function Login() {
  const { user } = useAuth()
  const [tab, setTab] = useState('password')

  if (user) return <Navigate to="/" replace />

  const tabClass = (t) => `flex flex-1 items-center justify-center gap-2 rounded-lg px-3 py-2 text-sm font-medium transition ${
    tab === t ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500 hover:text-slate-700'}`

  return (
    <div className="grid min-h-screen lg:grid-cols-2">
      <div className="relative hidden flex-col justify-between overflow-hidden bg-ink-900 p-12 text-white lg:flex">
        <div className="absolute -right-32 -top-32 h-96 w-96 rounded-full bg-brand-600/30 blur-3xl" />
        <div className="relative flex items-center gap-3">
          <div className="rounded-xl bg-brand-600 p-2.5"><Wallet size={24} /></div>
          <span className="text-lg font-semibold">Identia</span>
        </div>
        <div className="relative">
          <h1 className="text-4xl font-semibold leading-tight">Cada colón que sale de la caja, autorizado con un rostro.</h1>
          <p className="mt-4 max-w-md text-slate-400">Control de efectivo con verificación facial: terminal ESP32 junto a la caja, doble autorización para montos altos y un libro que nadie puede alterar.</p>
        </div>
        <ul className="relative space-y-2 text-sm text-slate-400">
          <li className="flex items-center gap-2"><ShieldCheck size={16} className="text-brand-500" /> Doble rostro (solicitante + supervisor) en montos altos o de riesgo</li>
          <li className="flex items-center gap-2"><ShieldCheck size={16} className="text-brand-500" /> Libro inalterable con cadena HMAC-SHA256</li>
          <li className="flex items-center gap-2"><ShieldCheck size={16} className="text-brand-500" /> MFA, cifrado con AWS KMS y bitácora inmutable</li>
        </ul>
      </div>

      <div className="flex items-center justify-center p-6">
        <div className={`w-full space-y-5 ${tab === 'biometric' ? 'max-w-xl' : 'max-w-sm'}`}>
          <div>
            <div className="mb-4 inline-flex rounded-xl bg-brand-50 p-3 text-brand-600"><Lock size={22} /></div>
            <h2 className="text-2xl font-semibold text-slate-900">Iniciar sesión</h2>
            <p className="mt-1 text-sm text-slate-500">Panel de administración y auditoría</p>
          </div>
          <div className="flex gap-1 rounded-xl bg-slate-100 p-1" role="tablist" aria-label="Método de inicio de sesión">
            <button type="button" role="tab" aria-selected={tab === 'password'} className={tabClass('password')} onClick={() => setTab('password')}>
              <KeyRound size={16} /> Contraseña
            </button>
            <button type="button" role="tab" aria-selected={tab === 'biometric'} className={tabClass('biometric')} onClick={() => setTab('biometric')}>
              <ScanFace size={16} /> Datos biométricos
            </button>
          </div>
          {tab === 'password' ? <PasswordLogin /> : <BiometricLogin onUsePassword={() => setTab('password')} />}
          <p className="text-center text-sm text-slate-500">
            ¿No tiene cuenta? <Link to="/registro" className="font-medium text-brand-600 hover:underline">Regístrese</Link>
          </p>
        </div>
      </div>
    </div>
  )
}
