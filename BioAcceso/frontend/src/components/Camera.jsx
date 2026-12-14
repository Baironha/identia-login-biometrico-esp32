import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from 'react'

/**
 * Cámara del navegador. La imagen se captura localmente en un canvas, se envía
 * por HTTPS como JPEG y NUNCA se guarda en el navegador.
 */
const Camera = forwardRef(function Camera({ className = '', mirrored = true }, ref) {
  const videoRef = useRef(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let stream
    navigator.mediaDevices
      ?.getUserMedia({ video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: 'user' }, audio: false })
      .then((s) => {
        stream = s
        if (videoRef.current) videoRef.current.srcObject = s
      })
      .catch(() => setError('No se pudo acceder a la cámara. Revise los permisos del navegador.'))
    if (!navigator.mediaDevices) setError('Este navegador no permite usar la cámara (requiere HTTPS o localhost).')
    return () => stream?.getTracks().forEach((t) => t.stop())
  }, [])

  useImperativeHandle(ref, () => ({
    capture() {
      const v = videoRef.current
      if (!v || !v.videoWidth) return null
      const canvas = document.createElement('canvas')
      canvas.width = v.videoWidth
      canvas.height = v.videoHeight
      canvas.getContext('2d').drawImage(v, 0, 0)
      return canvas.toDataURL('image/jpeg', 0.9)
    },
  }))

  if (error) return <div className={`flex items-center justify-center bg-slate-900 p-6 text-center text-sm text-slate-300 ${className}`}>{error}</div>
  return (
    <video
      ref={videoRef}
      autoPlay
      playsInline
      muted
      className={`bg-slate-900 object-cover ${mirrored ? '-scale-x-100' : ''} ${className}`}
    />
  )
})

export default Camera
