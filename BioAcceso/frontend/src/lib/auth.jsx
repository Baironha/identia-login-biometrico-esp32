import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { api, auth, biometricComplete, login as apiLogin, logout as apiLogout } from './api'

const AuthContext = createContext(null)

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null)
  const [loading, setLoading] = useState(() => auth.hasSession())

  useEffect(() => {
    if (!auth.hasSession()) return
    api('/auth/me/')
      .then(setUser)
      .catch(() => auth.clear())
      .finally(() => setLoading(false))
  }, [])

  useEffect(() => {
    const onLogout = () => setUser(null)
    window.addEventListener('identia:logout', onLogout)
    return () => window.removeEventListener('identia:logout', onLogout)
  }, [])

  const login = useCallback(async (email, password, otp) => {
    const data = await apiLogin(email, password, otp)
    if (data.user) setUser(data.user)
    return data
  }, [])

  const loginWithBiometric = useCallback(async (id, pollToken, otp) => {
    const data = await biometricComplete(id, pollToken, otp)
    if (data.user) setUser(data.user)
    return data
  }, [])

  const logout = useCallback(async () => {
    await apiLogout()
    setUser(null)
  }, [])

  const isAdmin = user?.role === 'admin'
  return <AuthContext.Provider value={{ user, setUser, loading, login, loginWithBiometric, logout, isAdmin }}>{children}</AuthContext.Provider>
}

// eslint-disable-next-line react-refresh/only-export-components
export const useAuth = () => useContext(AuthContext)
