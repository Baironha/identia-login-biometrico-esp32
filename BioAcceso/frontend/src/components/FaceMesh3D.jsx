import { useEffect, useMemo, useRef } from 'react'
import { buildHead, drawHead } from '../lib/faceHead'

/**
 * Cabeza 3D en malla (canvas, sin dependencias) que gira hacia el lado que pide la terminal
 * y se va llenando de verde, de abajo hacia arriba, a medida que se completan las capturas.
 *
 * La vista previa de la cámara va en espejo: "izquierda del usuario" = izquierda de la pantalla,
 * y la nariz de la cabeza apunta hacia ese mismo lado.
 */
const YAW = { left_profile: -0.8, right_profile: 0.8, front: 0 }

export default function FaceMesh3D({ stage = 'front', progress = 0, done = false, size = 200, className = '' }) {
  const head = useMemo(() => buildHead(), [])
  const canvasRef = useRef(null)
  const state = useRef({ yaw: YAW[stage] ?? 0, progress: 0 })
  const target = useRef({ yaw: 0, progress: 0, done: false })
  useEffect(() => {
    target.current = { yaw: done ? 0 : YAW[stage] ?? 0, progress: done ? 1 : Math.max(0, Math.min(1, progress)), done }
  }, [stage, progress, done])

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return undefined
    const dpr = Math.min(2, window.devicePixelRatio || 1)
    canvas.width = size * dpr
    canvas.height = size * dpr
    const ctx = canvas.getContext('2d')
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    let raf
    const frame = (now) => {
      const t = target.current, s = state.current
      const sway = reduce || t.done ? 0 : Math.sin(now / 1100) * 0.06
      const k = reduce ? 1 : 0.07
      s.yaw += (t.yaw + sway - s.yaw) * k
      s.progress += (t.progress - s.progress) * (reduce ? 1 : 0.05)
      drawHead(ctx, head, { width: size, height: size, yaw: s.yaw, progress: s.progress, time: now })
      raf = requestAnimationFrame(frame)
    }
    raf = requestAnimationFrame(frame)
    return () => cancelAnimationFrame(raf)
  }, [head, size])

  const label = done ? 'Rostro completado'
    : `Gire hacia: ${stage === 'left_profile' ? 'la izquierda' : stage === 'right_profile' ? 'la derecha' : 'el frente'}`
  return <canvas ref={canvasRef} role="img" aria-label={label} className={className} style={{ width: size, height: size }} />
}
