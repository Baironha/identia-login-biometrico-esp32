import { Check } from 'lucide-react'
import faceFront from '../access/icons/face-front.svg'
import faceLeft from '../access/icons/face-left.svg'
import faceRight from '../access/icons/face-right.svg'

const STAGES = {
  left_profile: { icon: faceLeft, label: 'Perfil izquierdo', instruction: 'Gire su cara a la IZQUIERDA' },
  right_profile: { icon: faceRight, label: 'Perfil derecho', instruction: 'Gire su cara a la DERECHA' },
  front: { icon: faceFront, label: 'De frente', instruction: 'Mire de FRENTE' },
}

const SIZE = 200
const R = 86
const GAP_DEG = 7

function arc(i, n) {
  const span = 360 / n
  const start = ((i * span + GAP_DEG / 2 - 90) * Math.PI) / 180
  const end = (((i + 1) * span - GAP_DEG / 2 - 90) * Math.PI) / 180
  const c = SIZE / 2
  const p = (a) => `${(c + R * Math.cos(a)).toFixed(2)} ${(c + R * Math.sin(a)).toFixed(2)}`
  return `M ${p(start)} A ${R} ${R} 0 0 1 ${p(end)}`
}

/** Mismo dibujo que la OLED del ESP32: ícono de la etapa + anillo de N segmentos + corrección actual. */
export default function FaceEnrollRing({ steps, stage, filled, required, message, stagesDone = [] }) {
  const current = STAGES[stage] || STAGES.front
  const index = Math.max(0, steps.indexOf(stage))
  const done = stagesDone.includes(stage)
  const shown = done ? required : filled
  const isCorrection = message && message !== current.instruction

  return (
    <div className="flex flex-col items-center gap-3">
      <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
        Etapa {Math.min(index + 1, steps.length)} de {steps.length} · {current.label}
      </p>
      <div className="relative" style={{ width: SIZE, height: SIZE }}>
        <svg width={SIZE} height={SIZE} viewBox={`0 0 ${SIZE} ${SIZE}`} role="img"
          aria-label={`${shown} de ${required} capturas válidas`}>
          {Array.from({ length: required }, (_, i) => (
            <path key={i} d={arc(i, required)} fill="none" strokeWidth={12} strokeLinecap="round"
              stroke={i < shown ? 'var(--color-brand-600)' : '#e2e8f0'} style={{ transition: 'stroke 200ms ease-out' }} />
          ))}
        </svg>
        <div className="absolute inset-0 flex items-center justify-center">
          {done ? (
            <div className="rounded-full bg-emerald-500 p-4 text-white"><Check size={48} strokeWidth={3} /></div>
          ) : (
            <img src={current.icon} alt="" width={96} height={96} />
          )}
        </div>
      </div>
      <p aria-live="polite" className={`min-h-6 text-center text-base font-medium ${isCorrection ? 'text-amber-700' : 'text-slate-800'}`}>
        {isCorrection ? message : current.instruction}
      </p>
      <ol className="flex gap-2">
        {steps.map((s) => {
          const ok = stagesDone.includes(s)
          return (
            <li key={s} className={`flex items-center gap-1 rounded-full px-2.5 py-1 text-xs ring-1 ${
              ok ? 'bg-emerald-50 text-emerald-700 ring-emerald-200' : s === stage ? 'bg-brand-50 text-brand-700 ring-brand-100' : 'bg-slate-50 text-slate-500 ring-slate-200'}`}>
              {ok && <Check size={12} />} {STAGES[s]?.label || s}
            </li>
          )
        })}
      </ol>
    </div>
  )
}
