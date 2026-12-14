import { useCallback, useEffect, useState } from 'react'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { Alert, Badge, Empty, Loading, Modal, PageHeader } from '../components/ui'

const TABS = [
  { id: 'pending', label: 'Pendientes' },
  { id: 'active', label: 'Activas' },
  { id: 'inactive', label: 'Rechazadas o suspendidas' },
]
const STATUS = {
  pending: ['info', 'Pendiente'], active: ['ok', 'Activa'], rejected: ['danger', 'Rechazada'], suspended: ['warn', 'Suspendida'],
}
const CLOUD = {
  done: ['ok', 'Sincronizado'], pending: ['warn', 'Pendiente'], failed: ['danger', 'Falló'], none: ['off', 'Sin plantillas'],
}
const ROLE = { admin: 'Administrador', auditor: 'Auditor', terminal: 'Cámara de caja' }

export default function Users() {
  const { user: me } = useAuth()
  const [tab, setTab] = useState('pending')
  const [rows, setRows] = useState(null)
  const [cloud, setCloud] = useState(null)
  const [error, setError] = useState('')
  const [approve, setApprove] = useState(null)
  const [role, setRole] = useState('auditor')
  const [reject, setReject] = useState(null)
  const [reason, setReason] = useState('')

  const load = useCallback(() => Promise.all([api(`/users/?status=${tab}`), api('/cloud-sync/')])
    .then(([list, summary]) => { setRows(list); setCloud(summary) })
    .catch((err) => { setError(err.message); setRows([]) }), [tab])

  useEffect(() => { load() }, [load])

  const act = async (id, action, body) => {
    setError('')
    try {
      await api(`/users/${id}/${action}/`, { method: 'POST', body })
      window.dispatchEvent(new Event('identia:users-changed'))
      setApprove(null)
      setReject(null)
      setReason('')
      load()
    } catch (err) {
      setError(err.message)
    }
  }

  return (
    <>
      <PageHeader title="Usuarios" subtitle="Cuentas del panel: apruebe los registros hechos desde la terminal y asigne el rol" />
      {cloud && (
        <p className="mb-4 text-xs text-slate-500">
          Respaldo de plantillas en la nube: {cloud.configured ? `${cloud.done} sincronizadas, ${cloud.pending} pendientes, ${cloud.failed} fallidas` : 'sin configurar (BIOMETRIC_BUCKET)'}.
        </p>
      )}
      <div className="mb-4 flex gap-1 rounded-xl bg-slate-100 p-1 sm:w-fit" role="tablist">
        {TABS.map((t) => (
          <button key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => { if (t.id !== tab) { setRows(null); setTab(t.id) } }}
            className={`rounded-lg px-3 py-1.5 text-sm font-medium ${tab === t.id ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500 hover:text-slate-700'}`}>
            {t.label}
          </button>
        ))}
      </div>
      {error && <div className="mb-4"><Alert>{error}</Alert></div>}
      <div className="card overflow-x-auto">
        {rows === null ? <Loading /> : rows.length === 0 ? <Empty>No hay cuentas en esta lista.</Empty> : (
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-3">Nombre</th><th className="px-4 py-3">Correo</th><th className="px-4 py-3">Registro</th>
                <th className="px-4 py-3">Rostro</th><th className="px-4 py-3">Nube</th><th className="px-4 py-3">Estado</th>
                <th className="px-4 py-3 text-right">Acciones</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {rows.map((u) => {
                const [tone, label] = STATUS[u.status] || STATUS.active
                const [ctone, clabel] = CLOUD[u.cloud] || CLOUD.none
                const self = u.id === me?.id
                return (
                  <tr key={u.id}>
                    <td className="px-4 py-3 font-medium text-slate-900">{u.full_name}{u.role && <span className="ml-2 text-xs font-normal text-slate-500">{ROLE[u.role]}</span>}</td>
                    <td className="px-4 py-3 text-slate-600">{u.email}</td>
                    <td className="px-4 py-3 text-slate-500">{new Date(u.created_at).toLocaleString('es-CR')}<br /><span className="text-xs">{u.registered_via === 'terminal' ? 'Desde la terminal' : 'Por un administrador'}</span></td>
                    <td className="px-4 py-3">{u.templates.length === 3 ? <Badge tone="ok">3/3 ✓</Badge> : <Badge>{u.templates.length}/3</Badge>}</td>
                    <td className="px-4 py-3"><Badge tone={ctone}>{clabel}</Badge></td>
                    <td className="px-4 py-3"><Badge tone={tone} title={u.rejection_reason || undefined}>{label}</Badge></td>
                    <td className="space-x-2 whitespace-nowrap px-4 py-3 text-right">
                      {!self && u.status !== 'active' && <button className="btn-primary px-3 py-1 text-xs" onClick={() => { setRole('auditor'); setApprove(u) }}>Aprobar</button>}
                      {!self && u.status === 'pending' && <button className="btn-ghost px-3 py-1 text-xs" onClick={() => setReject(u)}>Rechazar</button>}
                      {!self && u.status === 'active' && <button className="btn-ghost px-3 py-1 text-xs" onClick={() => act(u.id, 'suspend', {})}>Suspender</button>}
                      {!self && u.status === 'active' && <button className="btn-ghost px-3 py-1 text-xs" onClick={() => { setRole(u.role || 'auditor'); setApprove(u) }}>Cambiar rol</button>}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        )}
      </div>

      <Modal open={Boolean(approve)} title={`Aprobar a ${approve?.full_name || ''}`} onClose={() => setApprove(null)}>
        <form onSubmit={(e) => { e.preventDefault(); act(approve.id, 'approve', { role }) }} className="space-y-4">
          <fieldset className="space-y-2">
            <legend className="label">Rol en el panel</legend>
            {[['auditor', 'Auditor — solo lectura'], ['admin', 'Administrador — acceso completo'], ['terminal', 'Cámara de caja — solo la webcam junto a la caja']].map(([value, text]) => (
              <label key={value} className="flex items-center gap-2 text-sm">
                <input type="radio" name="role" value={value} checked={role === value} onChange={() => setRole(value)} /> {text}
              </label>
            ))}
          </fieldset>
          <button className="btn-primary w-full">Aprobar cuenta</button>
        </form>
      </Modal>

      <Modal open={Boolean(reject)} title={`Rechazar a ${reject?.full_name || ''}`} onClose={() => setReject(null)}>
        <form onSubmit={(e) => { e.preventDefault(); act(reject.id, 'reject', { reason }) }} className="space-y-4">
          <div>
            <label className="label" htmlFor="rr">Motivo</label>
            <input id="rr" className="input" required maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} />
            <p className="mt-1 text-xs text-slate-500">Las plantillas faciales de la cuenta se eliminan (local y nube).</p>
          </div>
          <button className="btn-primary w-full">Rechazar cuenta</button>
        </form>
      </Modal>
    </>
  )
}
