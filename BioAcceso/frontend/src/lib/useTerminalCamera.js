import { useCallback, useEffect, useRef, useState } from 'react'
import { biometricCaptureOrder, biometricSendFrame } from './api'

const ORDER_POLL_MS = 250

/**
 * La webcam actúa como la cámara del ESP32: solo toma un cuadro cuando la terminal abrió una orden
 * de captura. El cuadro se envía SIN espejo (la vista previa sí se muestra en espejo) y no se guarda.
 *
 * state: 'starting' | 'ready' | 'denied' | 'unavailable'
 */
export function useTerminalCamera({ requestId, pollToken, enabled, capturing, pollOrders, sendFrame }) {
  const videoRef = useRef(null)
  const streamRef = useRef(null)
  const [state, setState] = useState('starting')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (!enabled) return undefined
    let cancelled = false
    if (!navigator.mediaDevices?.getUserMedia) {
      queueMicrotask(() => setState('unavailable'))
      return undefined
    }
    navigator.mediaDevices
      .getUserMedia({ video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: 'user' }, audio: false })
      .then((stream) => {
        if (cancelled) {
          stream.getTracks().forEach((t) => t.stop())
          return
        }
        streamRef.current = stream
        if (videoRef.current) videoRef.current.srcObject = stream
        setState('ready')
      })
      .catch((err) => setState(err?.name === 'NotAllowedError' ? 'denied' : 'unavailable'))
    return () => {
      cancelled = true
      streamRef.current?.getTracks().forEach((t) => t.stop())
      streamRef.current = null
    }
  }, [enabled, attempt])

  // El elemento <video> puede montarse después de obtener el stream.
  const attachVideo = useCallback((node) => {
    videoRef.current = node
    if (node && streamRef.current && node.srcObject !== streamRef.current) node.srcObject = streamRef.current
  }, [])

  useEffect(() => {
    if (!enabled || !capturing || state !== 'ready') return undefined
    let stopped = false
    let busy = false
    const canvas = document.createElement('canvas')
    const tick = async () => {
      if (busy || stopped) return
      busy = true
      try {
        const order = pollOrders ? await pollOrders() : await biometricCaptureOrder(requestId, pollToken)
        const video = videoRef.current
        if (order && video && video.videoWidth) {
          canvas.width = 640
          canvas.height = Math.round((640 * video.videoHeight) / video.videoWidth) || 480
          canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height)
          const image = canvas.toDataURL('image/jpeg', 0.85)
          const upload = sendFrame
            ? sendFrame(order.order_id, image)
            : biometricSendFrame(requestId, pollToken, order.order_id, image)
          await upload.catch(() => null)
        }
      } catch {
        /* la orden venció o la solicitud terminó: el siguiente sondeo lo resuelve */
      } finally {
        busy = false
      }
    }
    const id = setInterval(tick, ORDER_POLL_MS)
    return () => {
      stopped = true
      clearInterval(id)
      canvas.width = 0
    }
  }, [enabled, capturing, state, requestId, pollToken, pollOrders, sendFrame])

  const retry = useCallback(() => {
    setState('starting')
    setAttempt((n) => n + 1)
  }, [])

  return { videoRef: attachVideo, state, retry }
}
