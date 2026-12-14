import { useCallback, useEffect, useState } from 'react'
import { Plus, Search, Trash2, UserCheck } from 'lucide-react'
import faceFront from '../access/icons/face-front.svg'
import { api, employeeEnrollStart } from '../lib/api'
import { ROLES, apiErrorText, fmtMoney, fmtShortDate } from '../lib/format'
import BiometricSession from '../components/BiometricSession'
import { Alert, Badge, Empty, Loading, Modal, PageHeader, Pagination } from '../components/ui'

const EMPTY = {
  full_name: '', document_id: '', role: 'cashier', can_withdraw: true, can_approve: false,
  single_limit: '25000', daily_limit: '50000', consent_accepted: false, is_active: true,
}
const FIELDS = Object.keys(EMPTY)

export default function Employees() {
  const [data, setData] = useState({ results: [], count: 0, loading: true })
  const [q, setQ] = useState('')
  const [role, setRole] = useState('')
  const [page, setPage] = useState(1)
  const [form, setForm] = useState(null)
  const [enrolling, setEnrolling] = useState(null)
  const [error, setError] = useState('')

  const load = useCallback(() => {
    const p = new URLSearchParams({ page, q })
    if (role) p.set('role', role)
    api(`/employees/?${p}`).then(setData).catch((e) => setError(e.message))
  }, [q, role, page])
  useEffect(() => { load() }, [load])

  const save = async (e) => {
    e.preventDefault()
    setError('')
    const body = Object.fromEntries(FIELDS.map((k) => [k, form[k]]))
    try {
      if (form.id) await api(`/employees/${form.id}/`, { method: 'PATCH', body })
      else await api('/employees/', { method: 'POST', body })
      setForm(null)
      load()
    } catch (err) {
      setError(apiErrorText(err))
    }
  }

  const remove = async (p) => {
    if (!confirm(`¿Eliminar a ${p.full_name}? Se borrarán sus plantillas cifradas (derecho al olvido). Sus movimientos se conservan en el libro.`)) return
    await api(`/employees/${p.id}/`, { method: 'DELETE' })
    load()
  }

  const onRole = (value) => {
    const supervisor = value !== 'cashier'
    setForm({ ...form, role: value, can_approve: supervisor ? true : form.can_approve })
  }

  return (
    <>
      <PageHeader
        title="Empleados"
        subtitle="Personas enroladas con su rostro, sus permisos y sus límites de retiro"
        actions={<button className="btn-primary" onClick={() => { setError(''); setForm(EMPTY) }}><Plus size={16} /> Nuevo empleado</button>}
      />
      <div className="card">
        <div className="flex flex-wrap items-center gap-3 border-b border-slate-200 p-4">
          <Search size={16} className="text-slate-400" />
          <input className="min-w-48 flex-1 text-sm outline-none" placeholder="Buscar por nombre o identificación…" value={q} onChange={(e) => { setQ(e.target.value); setPage(1) }} />
          <select className="input w-auto" value={role} onChange={(e) => { setRole(e.target.value); setPage(1) }} aria-label="Rol">
            <option value="">Todos los roles</option>
            {ROLES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead className="bg-slate-50"><tr>
              <th className="th">Nombre</th><th className="th">Rol</th><th className="th">Puede retirar</th><th className="th">Puede aprobar</th>
              <th className="th text-right">Límite por retiro</th><th className="th text-right">Límite diario</th><th className="th text-right">Retirado hoy</th>
              <th className="th">Rostro</th><th className="th">Estado</th><th className="th"></th>
            </tr></thead>
            <tbody className="divide-y divide-slate-100">
              {data.results.map((p) => (
                <tr key={p.id} className="hover:bg-slate-50">
                  <td className="td"><p className="font-medium text-slate-900">{p.full_name}</p><p className="text-xs text-slate-500">{p.document_id}</p></td>
                  <td className="td">{p.role_label}</td>
                  <td className="td">{p.can_withdraw ? <Badge tone="ok">Sí</Badge> : <Badge>No</Badge>}</td>
                  <td className="td">{p.can_approve ? <Badge tone="info">Sí</Badge> : <Badge>No</Badge>}</td>
                  <td className="td whitespace-nowrap text-right">{fmtMoney(p.single_limit)}</td>
                  <td className="td whitespace-nowrap text-right">{fmtMoney(p.daily_limit)}</td>
                  <td className="td whitespace-nowrap text-right">
                    <span className={Number(p.withdrawn_today) > Number(p.daily_limit) * 0.9 ? 'font-medium text-amber-600' : ''}>{fmtMoney(p.withdrawn_today)}</span>
                  </td>
                  <td className="td">{p.is_enrolled ? <Badge tone="ok">Enrolado {fmtShortDate(p.enrolled_at)}</Badge> : p.consent_accepted ? <Badge tone="warn">Sin rostro</Badge> : <Badge>Sin consentimiento</Badge>}</td>
                  <td className="td">{p.is_active ? <Badge tone="ok">Activo</Badge> : <Badge tone="danger">Inactivo</Badge>}</td>
                  <td className="td">
                    <div className="flex justify-end gap-1">
                      <button className="btn-ghost px-2 py-1" title={p.consent_accepted ? 'Enrolar rostro' : 'Primero debe aceptar el consentimiento'} onClick={() => setEnrolling(p)} disabled={!p.consent_accepted}><img src={faceFront} alt="" width={15} height={15} /></button>
                      <button className="btn-ghost px-2 py-1" onClick={() => { setError(''); setForm(p) }}>Editar</button>
                      <button className="btn-ghost px-2 py-1 text-rose-600" title="Eliminar" onClick={() => remove(p)}><Trash2 size={15} /></button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {!data.results.length && (data.loading ? <Loading /> : <Empty>No hay empleados registrados</Empty>)}
        </div>
        <Pagination page={page} count={data.count} onChange={setPage} />
      </div>

      <Modal open={!!form} title={form?.id ? 'Editar empleado' : 'Nuevo empleado'} onClose={() => setForm(null)} wide>
        {form && (
          <form onSubmit={save} className="space-y-4">
            {error && <Alert>{error}</Alert>}
            <div className="grid gap-3 sm:grid-cols-2">
              <div><label className="label" htmlFor="e-name">Nombre completo</label><input id="e-name" className="input" required value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} /></div>
              <div><label className="label" htmlFor="e-doc">Identificación</label><input id="e-doc" className="input" required value={form.document_id} onChange={(e) => setForm({ ...form, document_id: e.target.value })} /></div>
              <div>
                <label className="label" htmlFor="e-role">Rol</label>
                <select id="e-role" className="input" value={form.role} onChange={(e) => onRole(e.target.value)}>
                  {ROLES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                </select>
              </div>
              <div className="flex flex-col justify-end gap-2 pb-1 text-sm">
                <label className="flex items-center gap-2"><input type="checkbox" checked={form.can_withdraw} onChange={(e) => setForm({ ...form, can_withdraw: e.target.checked })} /> Puede retirar efectivo</label>
                <label className="flex items-center gap-2"><input type="checkbox" checked={form.can_approve} onChange={(e) => setForm({ ...form, can_approve: e.target.checked })} /> Puede aprobar (segundo rostro)</label>
              </div>
              <div><label className="label" htmlFor="e-single">Límite por retiro (₡)</label><input id="e-single" className="input" type="number" min="0" step="0.01" required value={form.single_limit} onChange={(e) => setForm({ ...form, single_limit: e.target.value })} /></div>
              <div><label className="label" htmlFor="e-daily">Límite diario (₡)</label><input id="e-daily" className="input" type="number" min="0" step="0.01" required value={form.daily_limit} onChange={(e) => setForm({ ...form, daily_limit: e.target.value })} /></div>
            </div>
            <label className="flex items-start gap-3 rounded-xl border border-slate-200 bg-slate-50 p-3 text-sm">
              <input type="checkbox" className="mt-1" checked={form.consent_accepted} onChange={(e) => setForm({ ...form, consent_accepted: e.target.checked })} />
              <span>El empleado <b>autoriza</b> guardar su rostro como plantilla cifrada (frente y perfiles) para autorizar movimientos de efectivo. No se guardan fotos. Puede pedir que se borre en cualquier momento (Ley 8968).</span>
            </label>
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={form.is_active} onChange={(e) => setForm({ ...form, is_active: e.target.checked })} /> Empleado activo</label>
            <div className="flex justify-end gap-2"><button type="button" className="btn-ghost" onClick={() => setForm(null)}>Cancelar</button><button className="btn-primary">Guardar</button></div>
          </form>
        )}
      </Modal>

      {enrolling && <EnrollModal employee={enrolling} onClose={() => { setEnrolling(null); load() }} />}
    </>
  )
}

function EnrollModal({ employee, onClose }) {
  const [session, setSession] = useState(null)
  const [error, setError] = useState('')
  const [done, setDone] = useState('')

  useEffect(() => {
    let alive = true
    employeeEnrollStart(employee.id)
      .then((s) => { if (alive) setSession(s) })
      .catch((e) => { if (alive) setError(e.message) })
    return () => { alive = false }
  }, [employee.id])

  return (
    <Modal open title={`Enrolar rostro · ${employee.full_name}`} onClose={onClose} wide>
      <div className="space-y-4">
        <p className="text-sm text-slate-500">
          La terminal guía tres etapas (perfil izquierdo, perfil derecho y frente). Deje abierta la página Cámara de caja
          o responda desde este mismo equipo. No se guarda ninguna foto.
        </p>
        {error && <Alert>{error}</Alert>}
        {done && <Alert tone="ok">{done}</Alert>}
        {session && !done && (
          <BiometricSession
            session={session}
            onFinish={(s) => setDone(s.status === 'approved' ? 'Rostro registrado. Ya puede retirar o aprobar.' : (s.message || 'No se pudo registrar el rostro.'))}
            onCancel={onClose}
          />
        )}
        {done && (
          <div className="flex justify-end">
            <button className="btn-primary" onClick={onClose}><UserCheck size={16} /> Listo</button>
          </div>
        )}
      </div>
    </Modal>
  )
}
