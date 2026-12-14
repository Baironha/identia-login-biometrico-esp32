import { useEffect, useState } from 'react'
import { terminalStatus } from './api'

/** Consulta /api/terminal-status/ cada 5 s. `null` mientras llega la primera respuesta. */
export function useTerminalLink() {
  const [link, setLink] = useState(null)
  useEffect(() => {
    let alive = true
    const tick = () => {
      terminalStatus()
        .then((d) => { if (alive) setLink(d) })
        .catch(() => { if (alive) setLink({ online: false, name: null, last_seen_seconds: null }) })
    }
    tick()
    const id = setInterval(tick, 5000)
    return () => { alive = false; clearInterval(id) }
  }, [])
  return link
}
