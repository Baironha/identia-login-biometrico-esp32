// Generado para Identia. Usado por components/FaceMesh3D.jsx
// Cabeza 3D procedural (sin dependencias): malla de un elipsoide deformado con nariz, cejas,
// cuencas de los ojos, pómulos, labios, mentón, orejas y cuello. Se dibuja en <canvas> con
// perspectiva, ocultamiento de caras traseras, sombreado y nodos brillantes.

const LON = 80, LAT = 56, STEP = 4
// Más resolución al frente (la cara) que en la nuca
const thetaAt = (i) => { const u = (i / LON) * 2 - 1; return Math.PI * Math.sign(u) * Math.pow(Math.abs(u), 1.35) }

function headVertex(theta, phi) {
  // theta: -PI..PI alrededor (0 = frente), phi: -PI/2..PI/2 (arriba +)
  let x = Math.cos(phi) * Math.sin(theta)
  let y = Math.sin(phi)
  let z = Math.cos(phi) * Math.cos(theta)
  // Proporciones de cráneo
  x *= 0.74; y *= 1.0; z *= 0.88
  if (y > 0.2) { z *= 1 + 0.06 * (y - 0.2); }            // frente/coronilla
  if (z < 0) { z *= 1.08; }                              // nuca
  // Mandíbula y mentón
  if (y < 0) {
    const t = -y
    x *= 1 - 0.36 * Math.pow(t, 1.7)
    if (z > 0) z *= 1 - 0.1 * t * t
    else z *= 1 - 0.45 * Math.pow(t, 1.4)
  }
  const g = (dx, dy, sx, sy) => Math.exp(-((dx * dx) / sx + (dy * dy) / sy))
  if (z > 0) {
    const front = Math.min(1, z / 0.5)
    z += 0.2 * g(x, y + 0.02, 0.0045, 0.045) * front         // puente y dorso de la nariz
    z += 0.1 * g(x, y + 0.17, 0.008, 0.006) * front           // punta de la nariz
    z += 0.035 * (g(x - 0.07, y + 0.2, 0.003, 0.003) + g(x + 0.07, y + 0.2, 0.003, 0.003)) * front // alas
    z -= 0.11 * (g(x - 0.26, y - 0.12, 0.01, 0.004) + g(x + 0.26, y - 0.12, 0.01, 0.004)) * front // cuencas de los ojos
    z += 0.03 * (g(x - 0.26, y - 0.12, 0.003, 0.0015) + g(x + 0.26, y - 0.12, 0.003, 0.0015)) * front // globos oculares
    z += 0.06 * g(0, y - 0.24, 1, 0.003) * g(x, 0, 0.14, 1) * front // arco de las cejas
    z += 0.05 * (g(x - 0.36, y + 0.08, 0.012, 0.01) + g(x + 0.36, y + 0.08, 0.012, 0.01)) * front // pómulos
    z -= 0.04 * (g(x - 0.3, y + 0.3, 0.01, 0.02) + g(x + 0.3, y + 0.3, 0.01, 0.02)) * front // mejillas
    z += 0.06 * g(x, y + 0.39, 0.018, 0.0018) * front         // labio superior
    z += 0.05 * g(x, y + 0.47, 0.014, 0.0018) * front         // labio inferior
    z -= 0.025 * g(x, y + 0.43, 0.02, 0.0004) * front         // comisura
    z += 0.08 * g(x, y + 0.8, 0.025, 0.008) * front           // mentón
  }
  // Orejas
  const side = Math.abs(x) / 0.74
  if (side > 0.8 && Math.abs(z) < 0.25) {
    const e = g(y - 0.02, z + 0.02, 0.025, 0.012)
    x += Math.sign(x) * 0.09 * e
  }
  return [x, y, z]
}

export function buildHead() {
  const verts = []
  for (let j = 0; j <= LAT; j++) {
    const phi = -Math.PI / 2 + (j / LAT) * Math.PI
    for (let i = 0; i < LON; i++) verts.push(headVertex(thetaAt(i), phi))
  }
  const tris = []
  for (let j = 0; j < LAT; j++) {
    for (let i = 0; i < LON; i++) {
      const a = j * LON + i, b = j * LON + ((i + 1) % LON)
      const c = (j + 1) * LON + i, d = (j + 1) * LON + ((i + 1) % LON)
      tris.push([a, c, b], [b, c, d])
    }
  }
  // Cuello (cilindro bajo la mandíbula)
  const base = verts.length
  const NR = 18, NH = 5
  for (let k = 0; k <= NH; k++) {
    const y = -0.72 - k * 0.14
    for (let i = 0; i < NR; i++) {
      const a = (i / NR) * Math.PI * 2
      verts.push([0.3 * Math.sin(a) * (1 + k * 0.05), y, 0.3 * Math.cos(a) * (1 + k * 0.05) - 0.08])
    }
  }
  for (let k = 0; k < NH; k++) for (let i = 0; i < NR; i++) {
    const a = base + k * NR + i, b = base + k * NR + ((i + 1) % NR)
    const c = base + (k + 1) * NR + i, d = base + (k + 1) * NR + ((i + 1) % NR)
    tris.push([a, c, b], [b, c, d])
  }
  return { verts, tris, nodes: [], headCount: base }
}

const lerp = (a, b, t) => a + (b - a) * t
const CYAN = [56, 200, 255], GREEN = [52, 230, 160]

export function drawHead(ctx, head, { width, height, yaw = 0, pitch = -0.06, progress = 0, time = 0 }) {
  const { verts, tris, headCount } = head
  ctx.clearRect(0, 0, width, height)
  const cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch)
  const scale = Math.min(width, height) * 0.35, ox = width / 2, oy = height * 0.45, cam = 3.4
  const P = Array.from({ length: verts.length })
  for (let i = 0; i < verts.length; i++) {
    const [x, y, z] = verts[i]
    const x1 = x * cy + z * sy, z1 = -x * sy + z * cy
    const y2 = y * cp - z1 * sp, z2 = y * sp + z1 * cp
    const f = cam / (cam - z2)
    P[i] = [ox + x1 * scale * f, oy - y2 * scale * f, z2, y]
  }
  const fillY = lerp(-1.5, 1.05, progress)
  const L = [-0.3, 0.35, 0.89]
  const ll = Math.hypot(...L); L[0] /= ll; L[1] /= ll; L[2] /= ll
  const faces = []
  const vis = new Uint8Array(verts.length)
  for (const t of tris) {
    const a = P[t[0]], b = P[t[1]], c = P[t[2]]
    const cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    if (cross < 0) continue
    vis[t[0]] = vis[t[1]] = vis[t[2]] = 1
    const va = verts[t[0]], vb = verts[t[1]], vc = verts[t[2]]
    const ux = vb[0] - va[0], uy = vb[1] - va[1], uz = vb[2] - va[2]
    const wx = vc[0] - va[0], wy = vc[1] - va[1], wz = vc[2] - va[2]
    let nx = uy * wz - uz * wy, ny = uz * wx - ux * wz, nz = ux * wy - uy * wx
    const nl = Math.hypot(nx, ny, nz) || 1; nx /= nl; ny /= nl; nz /= nl
    // normal hacia afuera de la cabeza
    if (nx * va[0] + ny * (va[1] + 0.2) + nz * va[2] < 0) { nx = -nx; ny = -ny; nz = -nz }
    const nxr = nx * cy + nz * sy, nzr = -nx * sy + nz * cy
    const d = Math.max(0, nxr * L[0] + ny * L[1] + nzr * L[2])
    faces.push({ a, b, c, z: (a[2] + b[2] + c[2]) / 3, shade: d, filled: (a[3] + b[3] + c[3]) / 3 < fillY })
  }
  faces.sort((p, q) => p.z - q.z)
  for (const f of faces) {
    ctx.beginPath(); ctx.moveTo(f.a[0], f.a[1]); ctx.lineTo(f.b[0], f.b[1]); ctx.lineTo(f.c[0], f.c[1]); ctx.closePath()
    const base = f.filled ? [16, 120, 96] : [18, 72, 140]
    const s = 0.3 + 0.7 * Math.pow(f.shade, 1.8)
    ctx.fillStyle = `rgb(${Math.round(base[0] * s)},${Math.round(base[1] * s)},${Math.round(base[2] * s)})`
    ctx.fill()
    ctx.strokeStyle = ctx.fillStyle; ctx.lineWidth = 0.6; ctx.stroke() // tapa las costuras entre triángulos
  }
  // Malla (líneas de la retícula y diagonales), solo donde la superficie mira a la cámara
  const seg = (i, j) => {
    if (!vis[i] || !vis[j]) return
    const a = P[i], b = P[j]
    const filled = (a[3] + b[3]) / 2 < fillY
    const col = filled ? GREEN : CYAN
    ctx.strokeStyle = `rgba(${col[0]},${col[1]},${col[2]},0.55)`
    ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke()
  }
  ctx.lineWidth = 0.7
  for (let j = 0; j <= LAT; j += STEP) for (let i = 0; i < LON; i++) seg(j * LON + i, j * LON + ((i + 1) % LON))
  for (let i = 0; i < LON; i += STEP) for (let j = 0; j < LAT; j++) seg(j * LON + i, (j + 1) * LON + i)
  for (let j = 0; j + STEP <= LAT; j += STEP) for (let i = 0; i < LON; i += STEP) {
    for (let k = 0; k < STEP; k++) seg((j + k) * LON + ((i + k) % LON), (j + k + 1) * LON + ((i + k + 1) % LON))
  }
  // Nodos brillantes en las intersecciones visibles
  for (let j = STEP; j < LAT; j += STEP) for (let i = 0; i < LON; i += STEP) {
    const idx = j * LON + i
    if (!vis[idx] || idx >= headCount) continue
    const p = P[idx]
    const filled = p[3] < fillY
    const col = filled ? GREEN : CYAN
    const tw = 0.65 + 0.35 * Math.sin(time / 380 + idx * 1.7)
    ctx.beginPath(); ctx.arc(p[0], p[1], filled ? 2 : 1.5, 0, Math.PI * 2)
    ctx.fillStyle = `rgba(${col[0]},${col[1]},${col[2]},${tw})`
    ctx.shadowColor = `rgb(${col.join(',')})`; ctx.shadowBlur = 6
    ctx.fill(); ctx.shadowBlur = 0
  }
  if (progress > 0 && progress < 1) {
    const scanY = oy - fillY * scale
    const grad = ctx.createLinearGradient(0, scanY - 5, 0, scanY + 5)
    grad.addColorStop(0, 'rgba(52,230,160,0)'); grad.addColorStop(0.5, 'rgba(120,255,200,0.8)'); grad.addColorStop(1, 'rgba(52,230,160,0)')
    ctx.fillStyle = grad; ctx.fillRect(ox - scale * 1.05, scanY - 5, scale * 2.1, 10)
  }
}
