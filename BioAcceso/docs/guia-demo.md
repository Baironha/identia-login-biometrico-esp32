# Guion para la exposición (10 minutos)

La presentación con las diapositivas está en el artefacto **"Identia — Presentación"** (se descarga como PowerPoint o PDF).

| Min | Sección | Qué mostrar |
|---|---|---|
| 0–1 | **Problema** | Faltantes de caja chica y "fulano lo autorizó": vales de papel, firmas imitables y PIN compartidos. |
| 1–2 | **Usuarios y contexto** | Cajero con prisa, supervisor, dueño y auditor; mostrador con ruido y fila. Por qué la interacción es biométrica y sin contacto. |
| 2–3 | **Solución y arquitectura** | `docs/arquitectura.png`: panel React → API Django (OpenCV, riesgo, libro) ↔ terminal ESP32 en Wokwi (HTTPS + HMAC) → MySQL y respaldo en AWS S3 + KMS. |
| 3–7 | **Demostración en vivo** | Ver pasos abajo. |
| 7–9 | **Análisis de datos** | Página **Análisis de datos**: la pregunta, la respuesta en 5 puntos y los gráficos (hora, umbral, persona, señal más relevante, anomalías, experiencia). |
| 9–10 | **Mejoras futuras** | Doble autorización facial también en el retiro web, prueba de vida por video, umbral dinámico, bloqueo automático tras alertas, despliegue completo en AWS. |

## Antes de la clase (15 minutos antes)

1. MySQL encendido. Backend: `python manage.py runserver`. Front-end: `npm run dev`.
2. Túnel: `powershell -File tools\tunel.ps1` y, si la URL cambió, ponerla en `API_BASE` del sketch en Wokwi.
3. Wokwi abierto con sesión iniciada, simulación corriendo y **la ventana visible** (Firefox/Chrome frenan pestañas ocultas). En el monitor serie: `heartbeat -> 200`.
4. Panel abierto con una cuenta **administrador** que ya tenga su rostro registrado (para el retiro).
5. Datos para el análisis: si hay pocos retiros reales, `python manage.py simulate_movements --days 60` (se marcan como simulados en la página).
6. AWS: `aws login` vigente si va a mostrar el bucket S3.

## Demostración paso a paso

1. **Terminal en línea:** la OLED muestra "Terminal lista" y el saldo. En el panel, el indicador dice **Terminal conectada**.
2. **Registro "tipo huella":** cerrar sesión → *¿No tiene cuenta? Regístrese* → datos y consentimiento → **Registrar mi rostro**. La terminal se activa sola (no se toca nada). La cabeza 3D gira hacia la izquierda, luego la derecha y luego de frente, llenándose de color; la OLED muestra el mismo ícono y anillo. Mostrar una corrección en vivo (mirar de frente durante un perfil: "← Gire más"). Final: modal **Registro exitoso** → **Aceptar** → login.
3. **Login con el rostro:** pestaña **Datos biométricos** → correo → de frente + un perfil elegido al azar → entra al panel. Explicar la prueba de vida: una foto impresa no puede girar hacia el lado que pide el servidor.
4. **Retiro con verificación facial (lo principal):** *Movimientos → Nuevo retiro* → ₡15 000, "Gastos menores" → **Continuar con verificación facial**. La OLED muestra "Retiro · CRC 15000 · Mire la cámara". Al coincidir: modal **Retiro autorizado** con el saldo nuevo y el número de sello; en Wokwi el LED verde, el tono y el **relé** de la gaveta se activan 5 s.
5. **Retiro rechazado:** repetir con otra persona frente a la cámara (o tapando la cámara): modal **El retiro no se hizo** — "No se descontó dinero de la caja" — con **Reintentar** / **Cancelar**. En *Movimientos* aparece el intento rechazado con su motivo.
6. **Evidencia en la base de datos:** en MySQL Workbench:

   ```sql
   SELECT created_at, amount, status, reason, risk_score, sequence FROM identia.core_cashmovement ORDER BY created_at DESC LIMIT 5;
   SELECT stage, engine, LEFT(HEX(ciphertext), 32) AS cifrado FROM identia.core_biometrictemplate LIMIT 3;
   ```

   Y en la consola de AWS → S3 → bucket `identia-biometria-dev-…` → carpeta `plantillas/` (objetos cifrados con SSE-KMS).
7. **Libro inalterable:** *Auditoría → Verificar ahora* → **cadena íntegra**. Luego:

   ```sql
   UPDATE identia.core_cashmovement SET amount = amount + 1000 WHERE sequence = 10;
   ```

   Volver a verificar: **la cadena se rompe en el eslabón 10**. Revertir con `amount - 1000`.
8. **Análisis de datos:** abrir la página y leer la respuesta (ver la sección 7–9 del guion).

## Si algo falla en vivo

- "Terminal desconectada": la ventana de Wokwi quedó oculta o el WiFi simulado se cayó; la terminal reintenta sola cada 8 s (OLED "Intento N"). Si la URL del túnel cambió, actualizar `API_BASE` y reiniciar la simulación.
- "Conecte la cámara en el panel": el navegador no dio permiso a la webcam; use **Reintentar**.
- Sin Wokwi: mostrar el panel, los movimientos registrados, la página de análisis y la verificación del libro.
