const money = new Intl.NumberFormat('es-CR', { style: 'currency', currency: 'CRC', maximumFractionDigits: 0 })
const moneyExact = new Intl.NumberFormat('es-CR', { style: 'currency', currency: 'CRC', minimumFractionDigits: 2 })
const compact = new Intl.NumberFormat('es-CR', { notation: 'compact', maximumFractionDigits: 1 })

/**
 * Monto en colones. La API envía los montos como texto ("15000.00") para no perder precisión.
 * Con exact=true los céntimos solo se muestran si existen, para que tablas y detalles coincidan.
 */
export const fmtMoney = (v, exact = false) => {
  if (v == null || v === '') return '—'
  const n = Number(v)
  return (exact && !Number.isInteger(n) ? moneyExact : money).format(n)
}

export const fmtNumber = (v, digits = 1) =>
  v == null || v === '' ? '—' : Number(v).toLocaleString('es-CR', { maximumFractionDigits: digits })

export const fmtCompact = (v) => `₡${compact.format(Number(v || 0))}`

export const fmtDate = (v) =>
  v ? new Date(v).toLocaleString('es-CR', { dateStyle: 'short', timeStyle: 'medium' }) : '—'

export const fmtShortDate = (v) => (v ? new Date(v).toLocaleDateString('es-CR', { dateStyle: 'short' }) : '—')

export const shortHash = (h) => (h ? `${h.slice(0, 10)}…${h.slice(-6)}` : '—')

export const FLAG_LABELS = {
  fuera_de_horario: 'Fuera de horario',
  fin_de_semana: 'Fin de semana',
  monto_atipico: 'Monto atípico',
  fraccionamiento: 'Fraccionamiento',
  rafaga: 'Ráfaga',
  cerca_limite_diario: 'Cerca del límite diario',
  faltantes_previos: 'Faltantes previos',
  monto_redondo_repetido: 'Monto repetido',
}

export const FLAG_EXPLANATIONS = {
  fuera_de_horario: 'Retiro hecho fuera del horario del negocio.',
  fin_de_semana: 'Retiro hecho en fin de semana.',
  monto_atipico: 'El monto es mucho mayor de lo que esta persona suele retirar.',
  fraccionamiento: 'Partió un retiro grande en varios retiros pequeños para no pedir supervisor.',
  rafaga: 'Muchos retiros seguidos en poco tiempo.',
  cerca_limite_diario: 'Con este retiro casi llega a su límite diario.',
  faltantes_previos: 'La caja tuvo un faltante en un arqueo reciente.',
  monto_redondo_repetido: 'Repite exactamente el mismo monto varias veces en el día.',
}

export const CATEGORIES = [
  ['suppliers', 'Pago a proveedores'],
  ['petty', 'Gastos menores'],
  ['change', 'Cambio / sencillo'],
  ['advance', 'Adelanto salarial'],
  ['other', 'Otro'],
]

export const STATUSES = [
  ['approved', 'Aprobado'],
  ['rejected', 'Rechazado'],
  ['pending_requester', 'Esperando solicitante'],
  ['pending_approver', 'Esperando supervisor'],
  ['expired', 'Expirado'],
  ['cancelled', 'Cancelado'],
]

export const KINDS = [
  ['withdrawal', 'Retiro'],
  ['replenishment', 'Reposición'],
  ['adjustment', 'Ajuste por arqueo'],
]

export const ROLES = [
  ['cashier', 'Cajero'],
  ['supervisor', 'Supervisor'],
  ['manager', 'Gerente'],
]

export const ACTION_LABELS = {
  'auth.login': 'Inicio de sesión',
  'auth.logout': 'Cierre de sesión',
  'auth.failed': 'Contraseña incorrecta',
  'auth.locked': 'Cuenta bloqueada',
  'auth.mfa_failed': 'Código MFA incorrecto',
  'mfa.setup': 'Configuración de MFA',
  'mfa.enabled': 'MFA activado',
  'movement.create': 'Retiro iniciado',
  'movement.approved': 'Movimiento aprobado',
  'movement.rejected': 'Movimiento rechazado',
  'movement.cancelled': 'Movimiento cancelado',
  'movement.face_failed': 'Verificación facial fallida',
  'movement.dual_required': 'Requiere supervisor',
  'movement.evidence_viewed': 'Evidencia consultada',
  'risk.alert': 'Alerta de riesgo',
  'cashbox.create': 'Caja creada',
  'cashbox.update': 'Caja modificada',
  'cashbox.count': 'Arqueo registrado',
  'cashbox.count_denied': 'Arqueo denegado',
  'employee.create': 'Empleado creado',
  'employee.update': 'Empleado modificado',
  'employee.delete': 'Empleado eliminado',
  'employee.enroll': 'Rostro enrolado',
  'employee.enroll_failed': 'Enrolamiento fallido',
  'employee.unenroll': 'Rostro eliminado',
  'terminal.create': 'Terminal registrada',
  'terminal.update': 'Terminal modificada',
  'terminal.delete': 'Terminal eliminada',
  'terminal.rotate_secret': 'Secreto rotado',
  'ledger.verify': 'Libro verificado',
}

const DETAIL_LABELS = {
  amount: 'Monto', balance: 'Saldo', expected: 'Esperado', counted: 'Contado', difference: 'Diferencia',
  kind: 'Tipo', category: 'Concepto', status: 'Estado', reason: 'Motivo', step: 'Paso', note: 'Nota',
  sequence: 'Secuencia', score: 'Riesgo', flags: 'Banderas', failures: 'Fallos', quality: 'Calidad',
  key_version: 'Versión de llave', ok: 'Íntegro', checked: 'Verificados', broken_at: 'Roto en',
  fields: 'Campos', verification: 'Verificación',
}
const MONEY_KEYS = new Set(['amount', 'balance', 'expected', 'counted', 'difference'])
const VALUE_LABELS = Object.fromEntries([...KINDS, ...CATEGORIES, ...STATUSES])

/** Detalle de un evento de auditoría en pares "Etiqueta: valor" en español. */
export function auditDetails(details) {
  return Object.entries(details || {})
    .filter(([, v]) => v !== null && v !== '')
    .map(([k, v]) => {
      let value
      if (MONEY_KEYS.has(k)) value = fmtMoney(v, true)
      else if (k === 'flags') value = v.map((f) => FLAG_LABELS[f] || f).join(', ')
      else if (typeof v === 'boolean') value = v ? 'Sí' : 'No'
      else if (Array.isArray(v)) value = v.join(', ')
      else value = VALUE_LABELS[v] || String(v)
      return [DETAIL_LABELS[k] || k, value]
    })
}

/** Mensaje legible a partir de los errores de validación de DRF. */
export const apiErrorText = (err) => Object.values(err?.data || {}).flat().join(' ') || err?.message || 'Error'
