import { useRef, useState } from 'react'
import { QRCodeSVG } from 'qrcode.react'
import { BookLock, Cloud, Fingerprint, Gauge, KeyRound, Lock, ScanFace, ShieldCheck, Smartphone, UsersRound, Eye } from 'lucide-react'
import { api, biometricEnrollStart, biometricRemove, humanError } from '../lib/api'
import { useAuth } from '../lib/auth'
import { useTerminalLink } from '../lib/useTerminalLink'
import { Alert, Modal, PageHeader } from '../components/ui'
import BiometricProgress, { TerminalBanner, TerminalHelp } from '../components/BiometricProgress'

const CONTROLS = [
  { icon: BookLock, t: 'Libro inalterable', d: 'Cada movimiento aprobado se encadena con HMAC-SHA256 y una llave guardada en Secrets Manager: cambiar un monto en la base de datos rompe la cadena.' },
  { icon: UsersRound, t: 'Doble autorización facial', d: 'Montos altos o de riesgo exigen el rostro de un supervisor distinto al solicitante y con permiso para aprobar.' },
  { icon: Gauge, t: 'Motor de riesgo', d: 'Reglas explicables (fraccionamiento, ráfagas, fuera de horario, montos atípicos) que piden supervisor o bloquean el retiro.' },
  { icon: Eye, t: 'Plantillas, no fotos', d: 'De cada rostro solo se guarda una plantilla cifrada (AES-256-GCM) por etapa. Los cuadros de la webcam se analizan en memoria y se descartan.' },
  { icon: Fingerprint, t: 'Segregación de funciones', d: 'Administrador, auditor (solo lectura), cajero y supervisor tienen permisos distintos y separados.' },
  { icon: ShieldCheck, t: 'Identidad de terminales', d: 'Cada ESP32 firma sus peticiones (incluido el JPEG) con HMAC-SHA256, timestamp y nonce contra repetición.' },
  { icon: Lock, t: 'Cifrado en tránsito', d: 'TLS 1.2+ en CloudFront, el balanceador y la conexión a RDS for MySQL.' },
  { icon: KeyRound, t: 'Cifrado en reposo', d: 'RDS, S3 y Secrets Manager cifrados con una llave propia de AWS KMS.' },
  { icon: Cloud, t: 'Red privada', d: 'La base de datos vive en subredes privadas de la VPC, sin acceso público.' },
  { icon: Smartphone, t: 'MFA y bloqueo', d: 'Segundo factor TOTP y bloqueo de 15 minutos tras 5 intentos fallidos.' },
  { icon: ScanFace, t: 'Login biométrico', d: 'Login biométrico 1:1 con prueba de vida, number matching y bloqueo compartido. Las plantillas se guardan cifradas (AES-256-GCM) y son revocables; las imágenes nunca se guardan.' },
]

function FaceLoginCard() {
  const { user, setUser } = useAuth()
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState({ password: '', consent: false })
  const [session, setSession] = useState(null)
  const [msg, setMsg] = useState(null)
  const [busy, setBusy] = useState(false)
  const lock = useRef(false)
  const link = useTerminalLink()

  const close = () => { setOpen(false); setSession(null); setForm({ password: '', consent: false }) }

  const start = async (e) => {
    e?.preventDefault?.()
    if (lock.current) return
    lock.current = true
    setMsg(null)
    setBusy(true)
    try {
      setSession(await biometricEnrollStart(form.password, form.consent))
    } catch (err) {
      const text = humanError(err)
      setMsg({ ok: false, t: text })
      if (!e) throw new Error(text)
    } finally {
      setBusy(false)
      lock.current = false
    }
  }

  const onFinish = (s) => {
    close()
    if (s.status === 'approved') {
      setUser({ ...user, face_login_enabled: true })
      setMsg({ ok: true, t: 'Rostro registrado. Ya puede entrar con la pestaña "Datos biométricos".' })
    } else {
      setMsg({ ok: false, t: s.message })
    }
  }

  const remove = async () => {
    if (!window.confirm('¿Eliminar sus plantillas faciales? Deberá usar su contraseña para entrar.')) return
    try {
      await biometricRemove()
      setUser({ ...user, face_login_enabled: false })
      setMsg({ ok: true, t: 'Se eliminaron sus plantillas faciales (también del respaldo en la nube).' })
    } catch (err) { setMsg({ ok: false, t: err.message }) }
  }

  return (
    <div className="card p-6">
      <h3 className="font-semibold text-slate-900">Inicio de sesión con rostro</h3>
      <p className="mt-1 text-sm text-slate-500">Estado: {user?.face_login_enabled ? <b className="text-emerald-600">registrado</b> : <b className="text-slate-600">sin registrar</b>}</p>
      {msg && <div className="mt-4"><Alert tone={msg.ok ? 'ok' : 'error'}>{msg.t}</Alert></div>}
      <div className="mt-4 space-y-3">
        <TerminalBanner link={link} />
        <div className="flex flex-wrap gap-2">
          <button className="btn-primary" disabled={!link?.online} onClick={() => { setMsg(null); setOpen(true) }}>
            {user?.face_login_enabled ? 'Volver a registrar mi rostro' : 'Registrar mi rostro'}
          </button>
          {user?.face_login_enabled && <button className="btn-ghost" onClick={remove}>Eliminar mi rostro</button>}
        </div>
        <TerminalHelp link={link} />
      </div>
      <Modal open={open} title="Registrar mi rostro" onClose={close} wide>
        {session ? (
          <BiometricProgress session={session} holdFailures onFinish={onFinish} onCancel={close} onRetry={() => start()} />
        ) : (
          <form onSubmit={start} className="space-y-4">
            <TerminalBanner link={link} />
            {msg && !msg.ok && <Alert>{msg.t}</Alert>}
            <div>
              <label className="label" htmlFor="fp">Confirme su contraseña</label>
              <input id="fp" type="password" className="input" autoComplete="current-password" required
                value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
            </div>
            <label className="flex gap-3 rounded-xl bg-slate-50 p-3 text-xs text-slate-600">
              <input type="checkbox" className="mt-0.5 h-4 w-4 shrink-0" required checked={form.consent}
                onChange={(e) => setForm({ ...form, consent: e.target.checked })} />
              <span>Autorizo capturar mi rostro (perfil izquierdo, perfil derecho y de frente) para verificar mi identidad. Solo se guarda una plantilla cifrada y puedo eliminarla cuando quiera.</span>
            </label>
            <button className="btn-primary w-full" disabled={busy || !link?.online}>
              {busy && <span className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-white/40 border-t-white" aria-hidden="true" />}
              {busy ? 'Conectando…' : 'Continuar'}
            </button>
            <TerminalHelp link={link} />
          </form>
        )}
      </Modal>
    </div>
  )
}

export default function Security() {
  const { user, setUser, isAdmin } = useAuth()
  const [setup, setSetup] = useState(null)
  const [otp, setOtp] = useState('')
  const [msg, setMsg] = useState(null)

  const start = async () => { setMsg(null); setSetup(await api('/auth/mfa/setup/', { method: 'POST' })) }
  const verify = async (e) => {
    e.preventDefault()
    try {
      await api('/auth/mfa/verify/', { method: 'POST', body: { otp } })
      setMsg({ ok: true, t: 'MFA activado. La próxima vez se pedirá el código.' })
      setSetup(null)
      setUser({ ...user, mfa_enabled: true })
    } catch (err) { setMsg({ ok: false, t: err.message }) }
  }

  return (
    <>
      <PageHeader title="Seguridad" subtitle="Segundo factor de autenticación y controles de ciberseguridad en la nube" />
      <div className="grid gap-6 lg:grid-cols-2">
        <div className="card p-6">
          <h3 className="font-semibold text-slate-900">Autenticación de dos factores</h3>
          <p className="mt-1 text-sm text-slate-500">Estado: {user?.mfa_enabled ? <b className="text-emerald-600">activo</b> : <b className="text-rose-600">desactivado</b>}</p>
          {msg && <div className="mt-4"><Alert tone={msg.ok ? 'ok' : 'error'}>{msg.t}</Alert></div>}
          {!isAdmin ? (
            <p className="mt-4 text-sm text-slate-500">Pida a un administrador que configure el segundo factor de su cuenta.</p>
          ) : !setup ? (
            <button className="btn-primary mt-4" onClick={start}>{user?.mfa_enabled ? 'Reconfigurar MFA' : 'Activar MFA'}</button>
          ) : (
            <form onSubmit={verify} className="mt-4 space-y-4">
              <p className="text-sm text-slate-600">1. Escanee el código con Google Authenticator o Authy.</p>
              <div className="flex justify-center rounded-xl bg-white p-4 ring-1 ring-slate-200"><QRCodeSVG value={setup.otpauth_uri} size={176} /></div>
              <p className="break-all text-center font-mono text-xs text-slate-400">{setup.secret}</p>
              <p className="text-sm text-slate-600">2. Ingrese el código de 6 dígitos.</p>
              <input className="input text-center tracking-[0.5em]" maxLength={6} inputMode="numeric" value={otp} onChange={(e) => setOtp(e.target.value.replace(/\D/g, ''))} required aria-label="Código MFA" />
              <button className="btn-primary w-full">Verificar y activar</button>
            </form>
          )}
        </div>
        <FaceLoginCard />
        <div className="card p-6 lg:col-span-2">
          <h3 className="mb-4 font-semibold text-slate-900">Controles de seguridad implementados</h3>
          <div className="grid gap-4 sm:grid-cols-2">
            {CONTROLS.map(({ icon: Icon, t, d }) => (
              <div key={t} className="flex gap-3 rounded-xl bg-slate-50 p-4">
                <div className="h-fit rounded-lg bg-brand-50 p-2 text-brand-600"><Icon size={18} /></div>
                <div><p className="text-sm font-medium text-slate-900">{t}</p><p className="mt-1 text-xs text-slate-500">{d}</p></div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </>
  )
}
