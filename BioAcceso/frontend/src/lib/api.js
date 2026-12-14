/**
 * Cliente de la API.
 * Seguridad:
 *  - El token de acceso (15 min) vive solo en memoria.
 *  - El refresh token vive en sessionStorage (se borra al cerrar la pestaña).
 *  - Si el acceso expira se renueva automáticamente una vez.
 */
const API_URL = import.meta.env.VITE_API_URL || ''

let accessToken = null
const REFRESH_KEY = 'identia.refresh'

export const auth = {
  setTokens({ access, refresh }) {
    accessToken = access
    if (refresh) sessionStorage.setItem(REFRESH_KEY, refresh)
  },
  clear() {
    accessToken = null
    sessionStorage.removeItem(REFRESH_KEY)
  },
  hasSession() {
    return Boolean(accessToken || sessionStorage.getItem(REFRESH_KEY))
  },
}

// El refresh token se rota y el anterior queda en lista negra: dos renovaciones
// simultáneas con el mismo token harían fallar la segunda y cerrarían la sesión.
let refreshing = null

function refreshAccess() {
  if (!refreshing) refreshing = doRefresh().finally(() => { refreshing = null })
  return refreshing
}

async function doRefresh() {
  const refresh = sessionStorage.getItem(REFRESH_KEY)
  if (!refresh) return false
  const r = await fetch(`${API_URL}/api/auth/refresh/`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ refresh }),
  })
  if (!r.ok) {
    auth.clear()
    return false
  }
  auth.setTokens(await r.json())
  return true
}

export class ApiError extends Error {
  constructor(status, data) {
    super(data?.detail || `Error ${status}`)
    this.status = status
    this.data = data
  }
}

export async function api(path, { method = 'GET', body, retry = true } = {}) {
  if (!accessToken && retry && sessionStorage.getItem(REFRESH_KEY)) await refreshAccess()
  const headers = { Accept: 'application/json' }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`
  const r = await fetch(`${API_URL}/api${path}`, {
    method,
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  if (r.status === 401 && retry && (await refreshAccess())) {
    return api(path, { method, body, retry: false })
  }
  if (r.status === 204) return null
  const data = await r.json().catch(() => null)
  if (!r.ok) {
    if (r.status === 401) window.dispatchEvent(new Event('identia:logout'))
    throw new ApiError(r.status, data)
  }
  return data
}

export async function login(email, password, otp) {
  const r = await fetch(`${API_URL}/api/auth/login/`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, password, otp }),
  })
  const data = await r.json().catch(() => ({}))
  if (!r.ok) throw new ApiError(r.status, data)
  if (data.access) auth.setTokens(data)
  return data
}

async function publicPost(path, body) {
  const r = await fetch(`${API_URL}/api${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  const data = await r.json().catch(() => ({}))
  if (!r.ok) throw new ApiError(r.status, data)
  return data
}

// Solicitudes biométricas: el poll_token solo vive en memoria y viaja en X-Poll-Token.
async function biometricCall(id, pollToken, action, { method = 'GET', body } = {}) {
  const headers = { Accept: 'application/json', 'X-Poll-Token': pollToken }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const r = await fetch(`${API_URL}/api/auth/biometric/${id}/${action}/`, {
    method,
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  if (r.status === 204) return null
  const data = await r.json().catch(() => ({}))
  if (!r.ok) throw new ApiError(r.status, data)
  return data
}

/** Texto para el usuario. El 429 de DRF viene en inglés y trae los segundos de espera. */
export function humanError(err) {
  const detail = err?.data?.detail
  const text = Array.isArray(detail) ? detail.join(' ') : (detail || err?.message || '')
  if (err?.status === 429) {
    const sec = Number(String(text).match(/(\d+)\s*second/)?.[1])
    if (Number.isFinite(sec) && sec > 0) {
      const min = Math.max(1, Math.ceil(sec / 60))
      return `Demasiados intentos, espere ${min} minutos`
    }
    return 'Demasiados intentos. Espere un momento e intente de nuevo.'
  }
  return text || 'No se pudo completar la solicitud'
}

export async function terminalStatus() {
  const r = await fetch(`${API_URL}/api/terminal-status/`, { headers: { Accept: 'application/json' } })
  if (r.status === 204) return { online: false, name: null, last_seen_seconds: null }
  const data = await r.json().catch(() => ({}))
  if (!r.ok) throw new ApiError(r.status, data)
  return data
}

export const biometricStart = (email) => publicPost('/auth/biometric/start/', { email })
export const registerStart = (form) => publicPost('/auth/register/start/', form)
export const biometricEnrollStart = (password, consent) =>
  api('/auth/biometric/enroll/start/', { method: 'POST', body: { password, consent } })
export const withdrawStart = ({ amount, category, note }) =>
  api('/movements/withdraw/start/', { method: 'POST', body: { amount, category, note } })
export const biometricRemove = () => api('/auth/biometric/templates/', { method: 'DELETE' })
export const biometricStatus = (id, pollToken) => biometricCall(id, pollToken, 'status')
export const biometricCaptureOrder = (id, pollToken) => biometricCall(id, pollToken, 'capture-orders')
export const biometricSendFrame = (id, pollToken, orderId, image) =>
  biometricCall(id, pollToken, 'frames', { method: 'POST', body: { order_id: orderId, image } })
export const biometricCancel = (id, pollToken) => biometricCall(id, pollToken, 'cancel', { method: 'POST', body: {} })

export const cameraOrders = (terminalId) => api(`/camera/orders/?terminal=${terminalId}`)
export const cameraState = (terminalId) => api(`/camera/state/?terminal=${terminalId}`)
export const cameraFrames = (terminalId, orderId, image) =>
  api('/camera/frames/', { method: 'POST', body: { terminal: terminalId, order_id: orderId, image } })
export const cameraStartCount = (terminalId, counted, note) =>
  api('/camera/counts/', { method: 'POST', body: { terminal: terminalId, counted, note } })
export const employeeEnrollStart = (id) => api(`/employees/${id}/enroll/start/`, { method: 'POST', body: {} })

export async function biometricComplete(id, pollToken, otp) {
  const data = await biometricCall(id, pollToken, 'complete', { method: 'POST', body: otp ? { otp } : {} })
  if (data.access) auth.setTokens(data)
  return data
}

export async function logout() {
  try {
    await api('/auth/logout/', { method: 'POST', body: { refresh: sessionStorage.getItem(REFRESH_KEY) } })
  } catch {
    /* sin importancia */
  }
  auth.clear()
}
