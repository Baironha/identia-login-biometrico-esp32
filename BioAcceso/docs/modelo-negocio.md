# Modelo de negocio — Identia

## Propuesta de valor

**"Cada colón que sale de la caja tiene un rostro responsable."** Identia reduce los faltantes de caja chica y
termina con el *"fulano lo autorizó"*: cada retiro queda ligado a un rostro verificado, a un concepto y, cuando
hace falta, a un segundo rostro que lo aprueba, en un registro que no se puede alterar sin que se note.

- **Para el dueño:** menos faltantes, alertas de fraude explicadas en palabras y saldos en tiempo real desde el celular.
- **Para el empleado honesto:** una prueba objetiva de que él no sacó el dinero.
- **Para el contador o auditor:** un libro verificable y exportable, sin vales de papel.

## Clientes objetivo

| Segmento | Por qué le duele | Tamaño típico |
|---|---|---|
| Restaurantes y sodas | Mucho efectivo, rotación de personal, pagos a proveedores en la puerta | 1–3 cajas |
| Ferreterías y abastecedores | Compras de oportunidad en efectivo, adelantos a empleados | 1–2 cajas |
| Farmacias | Varios turnos sobre la misma caja, controles regulatorios | 1–4 cajas |
| Cadenas pequeñas (5–30 locales) | El dueño no puede estar en cada caja; necesita comparar sucursales | 5–60 cajas |
| Cooperativas y asociaciones | Fondos de terceros, rendición de cuentas a asociados | 1–5 cajas |

## Precio de referencia

| Concepto | Precio | Incluye |
|---|---|---|
| Terminal | ≈ USD 50 por caja (pago único) | ESP32-CAM, OLED, relé, LEDs y buzzer, caja impresa en 3D, instalación remota |
| Suscripción | USD 40–80 por caja al mes | Verificación facial, panel, alertas, análisis de datos, respaldos y soporte |

Con 100 cajas a USD 60/mes el ingreso recurrente es ≈ USD 6.000/mes. El costo de nube por caja (KMS,
RDS compartida, S3, CloudFront; el análisis facial corre con OpenCV en el propio servidor) se mantiene en pocos dólares al mes a ese volumen, así que el margen bruto
esperado supera el 70 %. El argumento de venta es simple: si evita **un** faltante de ₡30.000 al mes, la
suscripción se paga sola.

## Competencia y diferenciación

| Alternativa | Limitación | Diferencia de Identia |
|---|---|---|
| Vales de papel y cuaderno | Se pierden, se alteran, nadie los revisa | Registro digital sellado con evidencia facial |
| Cámaras de seguridad | No están ligadas a la transacción; hay que revisar horas de video | Una foto por verificación, enlazada al movimiento exacto |
| Sistemas POS sin biometría | Registran ventas, no quién sacó efectivo de la gaveta ni con qué autorización | Control de la gaveta por persona, monto, concepto y doble autorización |
| Cajas fuertes inteligentes | Caras (miles de dólares) y pensadas para depósitos, no para la caja chica | Bajo costo, se agrega a la gaveta existente |
| Control de asistencia facial | Identifica a la persona, pero no controla dinero | Motor de riesgo, límites y libro contable inalterable |

## Ruta a producción

1. **Piloto (3 meses):** 3–5 comercios conocidos con la versión ESP32-CAM; medir faltantes antes y después, tiempo por retiro y alertas falsas.
2. **Endurecimiento:** Flash Encryption y Secure Boot del ESP32, Face Liveness por video, dominio propio con certificado de ACM extremo a extremo, ElastiCache para el anti-replay y anclaje externo del hash del libro.
3. **Producto:** carcasa y PCB propios, aprovisionamiento de terminales por código QR, aplicación móvil para que el supervisor apruebe a distancia con su rostro.
4. **Cumplimiento:** registro de la base de datos ante la PRODHAB (Ley 8968), contrato de tratamiento de datos con cada cliente y política de retención configurable.
5. **Escala:** multi-empresa en la misma cuenta de AWS con aislamiento por cliente, integración con sistemas contables y POS locales, y venta a través de distribuidores de equipo para comercios.

## Riesgos del negocio

- **Aceptación del personal:** se mitiga con consentimiento explícito, transparencia sobre qué se guarda y el beneficio de la prueba de inocencia.
- **Conectividad del local:** sin Internet no hay verificación; la siguiente versión puede permitir retiros pequeños fuera de línea que se sellan al reconectar.
- **Costo del análisis facial a gran escala:** OpenCV corre en el servidor (sin cobro por imagen); se controla con pocas capturas por verificación y un máximo de intentos.
