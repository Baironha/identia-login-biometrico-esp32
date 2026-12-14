import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { AuthProvider, useAuth } from './lib/auth'
import Layout from './components/Layout'
import Login from './pages/Login'
import Dashboard from './pages/Dashboard'
import Movements from './pages/Movements'
import Alerts from './pages/Alerts'
import CashBoxes from './pages/CashBoxes'
import Employees from './pages/Employees'
import Terminals from './pages/Terminals'
import CashCounts from './pages/CashCounts'
import Audit from './pages/Audit'
import Security from './pages/Security'
import Register from './pages/Register'
import Users from './pages/Users'
import TerminalCamera from './pages/TerminalCamera'
import Analysis from './pages/Analysis'

function Guard({ children, adminOnly = false, camera = false }) {
  const { user, loading, logout } = useAuth()
  if (loading) return <div className="flex min-h-screen items-center justify-center text-slate-400">Cargando…</div>
  if (!user) return <Navigate to="/login" replace />
  if (camera) {
    if (user.role === 'admin' || user.role === 'terminal') return children
    return <Navigate to="/" replace />
  }
  if (user.role === 'terminal') return <Navigate to="/terminal-camara" replace />
  if (!['admin', 'auditor'].includes(user.role)) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-3 text-sm text-slate-500">
        Su cuenta no tiene acceso al panel. Pida a un administrador que le asigne un rol.
        <button className="btn-ghost" onClick={logout}>Cerrar sesión</button>
      </div>
    )
  }
  if (adminOnly && user.role !== 'admin') return <Navigate to="/" replace />
  return children
}

export default function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="/registro" element={<Register />} />
          <Route path="/terminal-camara" element={<Guard camera><TerminalCamera /></Guard>} />
          <Route element={<Guard><Layout /></Guard>}>
            <Route index element={<Dashboard />} />
            <Route path="movimientos" element={<Movements />} />
            <Route path="alertas" element={<Alerts />} />
            <Route path="cajas" element={<CashBoxes />} />
            <Route path="empleados" element={<Guard adminOnly><Employees /></Guard>} />
            <Route path="terminales" element={<Guard adminOnly><Terminals /></Guard>} />
            <Route path="usuarios" element={<Guard adminOnly><Users /></Guard>} />
            <Route path="arqueos" element={<CashCounts />} />
            <Route path="auditoria" element={<Audit />} />
            <Route path="analisis" element={<Analysis />} />
            <Route path="seguridad" element={<Security />} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </BrowserRouter>
    </AuthProvider>
  )
}
