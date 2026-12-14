import { useEffect, useState } from 'react'
import { NavLink, Outlet } from 'react-router-dom'
import {
  ArrowLeftRight, BarChart3, Calculator, Camera, Cpu, LayoutDashboard, LogOut, ScrollText, ShieldAlert, ShieldCheck, UserCog, Users, Wallet,
} from 'lucide-react'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'

const NAV = [
  { to: '/', label: 'Panel', icon: LayoutDashboard, end: true },
  { to: '/movimientos', label: 'Movimientos', icon: ArrowLeftRight },
  { to: '/alertas', label: 'Alertas de riesgo', icon: ShieldAlert },
  { to: '/analisis', label: 'Análisis de datos', icon: BarChart3 },
  { to: '/cajas', label: 'Cajas', icon: Wallet },
  { to: '/empleados', label: 'Empleados', icon: Users, adminOnly: true },
  { to: '/terminales', label: 'Terminales ESP32', icon: Cpu, adminOnly: true },
  { to: '/terminal-camara', label: 'Cámara de caja', icon: Camera, adminOnly: true },
  { to: '/usuarios', label: 'Usuarios', icon: UserCog, adminOnly: true, badge: 'pending' },
  { to: '/arqueos', label: 'Arqueos', icon: Calculator },
  { to: '/auditoria', label: 'Auditoría', icon: ScrollText },
  { to: '/seguridad', label: 'Seguridad', icon: ShieldCheck },
]

export default function Layout() {
  const { user, logout, isAdmin } = useAuth()
  const nav = NAV.filter((n) => isAdmin || !n.adminOnly)
  const [pending, setPending] = useState(0)

  useEffect(() => {
    if (!isAdmin) return undefined
    const load = () => api('/users/counts/').then((c) => setPending(c.pending)).catch(() => null)
    load()
    const id = setInterval(load, 60000)
    window.addEventListener('identia:users-changed', load)
    return () => { clearInterval(id); window.removeEventListener('identia:users-changed', load) }
  }, [isAdmin])

  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 hidden h-screen w-64 shrink-0 flex-col bg-ink-900 text-slate-300 md:flex">
        <div className="flex items-center gap-2 px-6 py-6">
          <div className="rounded-xl bg-brand-600 p-2 text-white">
            <Wallet size={20} />
          </div>
          <div>
            <p className="font-semibold text-white">Identia</p>
            <p className="text-xs text-slate-400">Control de efectivo con verificación facial</p>
          </div>
        </div>
        <nav className="flex-1 space-y-1 overflow-y-auto px-3">
          {nav.map(({ to, label, icon: Icon, end, badge }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              className={({ isActive }) =>
                `flex items-center gap-3 rounded-xl px-3 py-2 text-sm transition ${
                  isActive ? 'bg-ink-700 text-white' : 'hover:bg-ink-800 hover:text-white'
                }`
              }
            >
              <Icon size={18} /> {label}
              {badge && pending > 0 && (
                <span className="ml-auto rounded-full bg-amber-400 px-2 py-0.5 text-xs font-semibold text-ink-900"
                  aria-label={`${pending} cuentas pendientes`}>{pending}</span>
              )}
            </NavLink>
          ))}
        </nav>
        <div className="border-t border-ink-700 p-4">
          <p className="truncate text-sm text-white" title={user?.email}>{user?.email || user?.username}</p>
          <p className="text-xs text-slate-400">{isAdmin ? 'Administrador' : 'Auditor · solo lectura'}</p>
          <p className="text-xs text-slate-400">{user?.mfa_enabled ? 'MFA activo' : 'MFA desactivado'}</p>
          <button onClick={logout} className="mt-3 flex items-center gap-2 text-sm text-slate-400 hover:text-white">
            <LogOut size={16} /> Cerrar sesión
          </button>
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-between border-b border-slate-200 bg-white px-4 py-3 md:hidden">
          <span className="font-semibold">Identia</span>
          <button onClick={logout} className="text-sm text-slate-500">Salir</button>
        </header>
        <nav className="flex gap-1 overflow-x-auto border-b border-slate-200 bg-white px-2 py-2 md:hidden">
          {nav.map(({ to, label, end, badge }) => (
            <NavLink key={to} to={to} end={end} className={({ isActive }) => `whitespace-nowrap rounded-lg px-3 py-1.5 text-sm ${isActive ? 'bg-brand-50 text-brand-700' : 'text-slate-600'}`}>
              {label}{badge && pending > 0 ? ` (${pending})` : ''}
            </NavLink>
          ))}
        </nav>
        {!isAdmin && (
          <div className="border-b border-amber-200 bg-amber-50 px-4 py-2 text-center text-xs text-amber-800">
            Modo auditor: puede consultar toda la información, pero no crear ni modificar registros.
          </div>
        )}
        <main className="flex-1 p-4 md:p-8">
          <Outlet />
        </main>
      </div>
    </div>
  )
}
