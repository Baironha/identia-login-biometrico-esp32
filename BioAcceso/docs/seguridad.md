# Ciberseguridad en la nube — Identia

Identia protege dos cosas a la vez: **dinero** y **rostros**. El efectivo atrae fraude interno (el riesgo más
común en un comercio no es el ladrón de afuera, sino el faltante de adentro), y un rostro es un **dato personal
sensible** (Ley 8968 de Protección de Datos de Costa Rica) que no se puede cambiar si se filtra. Por eso el diseño
aplica **defensa en profundidad**: cada capa supone que la anterior podría fallar.

## 1. Modelo de amenazas

### 1.1 Fraude interno (el negocio)

| Amenaza | Ejemplo | Control |
|---|---|---|
| **Fraccionamiento** | El cajero saca ₡28.000 tres veces en una hora para no llegar al umbral de ₡30.000 que exige supervisor | Regla `fraccionamiento` del motor de riesgo (3+ retiros entre 70 % y 100 % del umbral en 60 min, +40 puntos) → exige supervisor y genera alerta; el análisis de datos cuantifica el dinero involucrado |
| **Colusión cajero-supervisor** | El supervisor aprueba lo que le pida su amigo | El aprobador debe ser **otro rostro**, activo y con `can_approve`; el mismo rostro como solicitante y aprobador se rechaza (`same_person`) y alerta; cada aprobación queda con evidencia facial de ambos y aparece en el panel de alertas si el riesgo era alto |
| **"Fulano lo autorizó"** | Un vale firmado con una firma imitada o un PIN compartido | El sistema no acepta firmas ni PIN: autoriza un **rostro verificado** con prueba de vida, y guarda quién pidió y quién aprobó |
| **Repudio** | "Yo no retiré esa plata" | Foto de **cada** verificación (también las aprobadas) en S3 cifrado con KMS, enlazada al movimiento sellado; solo el administrador la ve con una URL prefirmada de 60 s y esa consulta queda en la auditoría |
| **Manipulación de registros** | Alguien con acceso a MySQL cambia un monto o borra un retiro | **Libro inalterable:** cada movimiento decidido guarda `sequence`, `prev_hash` y `hash = HMAC-SHA256(LEDGER_KEY, datos + prev_hash)`. Cambiar un monto o borrar una fila rompe la cadena y *Auditoría → Verificar ahora* indica el eslabón exacto. La llave vive en Secrets Manager, no en la base de datos |
| **Editar el saldo a mano** | Subir el saldo en el panel para tapar un faltante | El saldo es de **solo lectura** en la API; solo cambia con reposiciones, retiros aprobados y ajustes de arqueo, todos sellados en el libro |
| **Segregación de funciones** | La misma persona administra, retira y audita | Roles separados: **cajero** (retira con límites por retiro y por día), **supervisor** (aprueba), **administrador** (configura, con MFA) y **auditor** (solo lectura, no ve botones de crear, reponer ni rotar) |
| **Retiros fuera de horario** | Sacar efectivo de noche, cuando nadie mira | Regla `fuera_de_horario` (+25) y `fin_de_semana` (+10); con riesgo ≥ 40 se exige supervisor y con ≥ 80 se bloquea |
| **Retiro a medias** | Iniciar un retiro y dejarlo abierto para usarlo después | Cada movimiento expira a los **90 s**; solo puede haber uno abierto por terminal y la tecla `*` sostenida lo cancela |
| **Carrera de saldos** | Dos terminales retiran a la vez y la caja queda negativa | `transaction.atomic()` + `select_for_update()` sobre la caja y el movimiento, y restricción `CHECK (balance >= 0)` en MySQL |

### 1.2 Ataques técnicos

| Amenaza | Ejemplo | Control |
|---|---|---|
| Suplantación de la terminal | Alguien llama a la API fingiendo ser el ESP32 para abrir la gaveta | Firma **HMAC-SHA256** por petición con secreto propio de cada terminal |
| Cambiar el paso o la foto | Reenviar la foto del supervisor como `?step=approver` | La firma cubre el método, la **ruta completa con su query string** y el SHA-256 de los bytes del JPEG |
| Repetición (replay) | Capturar una petición válida y reenviarla | **Timestamp** (±5 min, hora por NTP) + **nonce** de un solo uso guardado en caché |
| Intermediario (MITM) | WiFi falso que intercepta el tráfico | **TLS** en todo el camino; el ESP32 valida el **certificado raíz de Amazon** |
| Foto impresa o pantalla | Mostrar a la cámara una foto del supervisor | Dos etapas (frente y un perfil al azar) y rechazo si el cuadro se repite (`replay_suspected`). No sustituye una prueba de vida por video. |
| Robo de credenciales del panel | Contraseña filtrada o fuerza bruta | **MFA TOTP**, contraseñas ≥12 caracteres, **bloqueo 15 min tras 5 fallos**, regla de WAF contra fuerza bruta en el login |
| Robo de tokens | XSS que lee el token | Token de acceso de **15 min** solo en memoria, refresh rotado y en lista negra al cerrar sesión, **CSP** estricta |
| Abuso / DoS | Miles de peticiones | **AWS WAF** (límite por IP, reglas OWASP y reputación de IP) + *throttling* de DRF por usuario, terminal y verificación facial |
| Saltarse el WAF | Llamar directo al balanceador | Grupo de seguridad que solo acepta la **lista de prefijos de CloudFront** + cabecera secreta **X-Origin-Verify** |
| Fuga de la base de datos | Acceso a RDS desde Internet | RDS en **subred privada sin ruta a Internet**, solo acepta al grupo de las instancias, **TLS forzado** y verificación del certificado de RDS desde Django |
| Fuga de datos en reposo | Copia de discos o respaldos | **KMS** con llave propia y rotación anual en RDS, S3, Secrets Manager, CloudTrail y logs |
| Secretos en el código | Llaves subidas a GitHub | **Secrets Manager** genera la llave de Django, la llave maestra de terminales, la llave del libro y el secreto de origen; el servidor recibe solo los ARN |
| Imagen maliciosa | Archivo manipulado para explotar el decodificador | Límite de tamaño, verificación con Pillow, solo JPEG/PNG, **re-codificación** que elimina metadatos (EXIF/GPS) |
| Escalamiento de privilegios | El auditor intenta reponer efectivo | Permisos por rol en cada endpoint (`IsAdmin`, `IsAuditor` solo métodos seguros, `IsTerminal`); rol IAM de **mínimo privilegio** |
| Borrar rastros | Eliminar eventos de auditoría | **Bitácora de auditoría inmutable** (no se puede editar ni borrar) + **CloudTrail** con validación de integridad; movimientos y verificaciones son de solo lectura en el admin de Django |
| Foto o video en el login con rostro | Mostrar a la webcam una foto o un video de otra persona | El servidor elige **al azar** el perfil (izquierdo o derecho) que debe mostrarse después del frente; el giro se mide en cada cuadro. El navegador no puede enviar cuadros por su cuenta: solo responde a una **orden de captura de un solo uso** creada por una petición firmada del ESP32, que vence a los 3 s. Un cuadro repetido (mismo SHA-256 en 24 h) o vectores casi idénticos se marcan `replay_suspected` |
| Enumeración de usuarios | Probar correos en *Datos biométricos* o en *Regístrese* para saber cuáles existen | `start/` responde **igual** con correos inexistentes o sin rostro (la terminal hace las capturas y al final queda el mensaje genérico *"No se pudo verificar. Use su contraseña."*); el registro con correo duplicado da un error genérico |
| Fuerza bruta facial | Repetir intentos con distintas caras | **Bloqueo compartido** con la contraseña: cada rostro que no coincide, código equivocado o "No fui yo" suma a los 5 fallos (15 min); throttling `login` y regla de WAF sobre `start/` y `complete/`; registro limitado a 5 por hora por IP |
| Aprobar la solicitud de otro | Alguien junto a la terminal acepta el login que inició otra persona | La terminal no tiene teclado: la solicitud solo se completa con el rostro **del dueño de la cuenta** (1:1), así que nadie más puede aprobarla. Con teclado (`BIOMETRIC_REQUIRE_CODE=1`) se suma **number matching**: el código de 2 dígitos solo se ve en el panel de quien inició; 3 códigos equivocados rechazan la solicitud; `D` = **"No fui yo"** rechaza y queda `auth.biometric_denied` en la bitácora |
| Retiro con una sesión robada | Alguien usa un panel con sesión abierta para sacar efectivo | **Re-autenticación biométrica para acciones sensibles:** el retiro web no se ejecuta hasta que la terminal verifica 1:1 el rostro del dueño de la sesión (frente + perfil al azar). Saldo y límites se validan antes; si el rostro no coincide, el movimiento queda rechazado (`no_match`) y no se descuenta nada. Solo administradores pueden pedir retiros |
| Robo de la sesión del sondeo | Leer el estado de la solicitud de otra persona | `poll_token` de 32 bytes (`secrets.token_urlsafe`) solo en memoria del navegador y guardado como **hash**; los JWT se entregan **una sola vez** por `complete/`, nunca en `status/` |

## 2. Identidad de las terminales (ESP32)

- Cada terminal tiene un `DEVICE_ID`, un `DEVICE_SECRET` y está ligada a **una** caja.
- El secreto **no se guarda** en la base de datos: se deriva como `HMAC-SHA256(llave_maestra, id:versión)`. La llave maestra vive en Secrets Manager.
- **Rotación:** desde el panel (*Terminales ESP32 → Rotar secreto*) se sube la versión y el secreto anterior deja de servir al instante.
- **Revocación:** desactivar la terminal bloquea todas sus peticiones.
- Firma de cada petición: `HMAC(secreto, MÉTODO \n RUTA_CON_QUERY \n timestamp \n nonce \n SHA256(cuerpo))`. Cambiar un solo byte del cuerpo o del `?step=` invalida la firma.

## 3. El libro inalterable

```
hash_n = HMAC-SHA256(LEDGER_KEY, sequence | id | tipo | dirección | caja | monto | solicitante | aprobador |
                                  saldo_antes | saldo_después | fecha_decisión_UTC | hash_{n-1})
```

- Se sella dentro de la misma transacción que mueve el saldo, con bloqueo sobre el último eslabón.
- `GET /api/ledger/verify/` recalcula toda la cadena y devuelve `{ok, checked, broken_at}`.
- Las pruebas automáticas alteran un monto y borran un eslabón directamente en la base de datos y comprueban que la verificación lo detecta.

## 4. Privacidad biométrica (privacy by design)

- **Consentimiento obligatorio** antes de enrolar (queda registrada la fecha).
- De cada empleado se guardan **tres plantillas cifradas** (AES-256-GCM, proyección revocable): frente y dos perfiles. No hay fotos ni Amazon Rekognition.
- El respaldo en S3 es solo el sobre cifrado (`plantillas/`). Los cuadros de la webcam se descartan en memoria.
- **Derecho al olvido:** quitar el rostro borra las plantillas y encola el borrado del objeto en S3.
- La terminal recibe **solo el primer nombre** del empleado, y solo si el retiro se aprobó.
- Un mismo rostro **no puede enrolarse** a nombre de dos empleados. Si en un retiro dos empleados quedan a menos de 0.03, el resultado es `ambiguous`.

### 4.1 Registro y login del panel con rostro

- **Nunca se guardan imágenes:** cada cuadro de la webcam llega en memoria, se re-codifica, se analiza con OpenCV
  (YuNet para detectar y medir el giro, SFace para el vector de 128 dimensiones) y se descarta. En la base solo queda
  el SHA-256 del cuadro (anti-replay).
- **Plantilla por etapa** (frente, perfil izquierdo y derecho): centroide de 8 vectores válidos.
- **Biometría revocable:** antes de cifrar, el vector se multiplica por una matriz ortogonal aleatoria derivada de
  una llave del servidor y un nonce propio de cada enrolamiento. La similitud no cambia, pero un vector filtrado no
  sirve en otro sistema y basta re-enrolar (o *Eliminar mi rostro*) para invalidarlo.
- **Cifrado de sobre AES-256-GCM:** llave de datos generada por **AWS KMS** (`GenerateDataKey`) en producción o
  envuelta con una llave maestra local en desarrollo; los datos adicionales autenticados (`tipo|id|etapa|motor`)
  impiden mover una plantilla a otra persona.
- **Respaldo en la nube:** patrón *outbox* (`CloudSyncTask`) + `python manage.py sync_cloud` sube el registro cifrado
  a S3 (`plantillas/`, SSE-KMS); borrar el rostro o rechazar la cuenta encola también su borrado en S3.
- **Un rostro = una cuenta:** al registrarse se compara el frente contra todas las plantillas existentes.
- Las cuentas creadas desde el login quedan **pendientes** hasta que un administrador las aprueba y les asigna rol;
  suspender una cuenta invalida sus tokens de inmediato.

## 5. Controles por capa en AWS

| Capa | Servicio | Configuración |
|---|---|---|
| Borde | CloudFront + WAF | HTTPS obligatorio, HTTP/3, HSTS con preload, CSP, X-Frame-Options DENY, reglas administradas de AWS |
| Red | VPC | Subredes privadas para datos, grupos de seguridad encadenados (CloudFront → ALB → app → BD), *Flow Logs* de tráfico rechazado |
| Cómputo | Elastic Beanstalk | IMDSv2 obligatorio, parches automáticos semanales, acceso por **Session Manager** (sin puerto SSH abierto) |
| Datos | RDS, S3 | Cifrado KMS, respaldos 7 días, S3 con bloqueo de acceso público y política que **niega conexiones sin TLS** |
| Identidad | IAM | Rol de instancia con solo: `PutObject`/`DeleteObject` en el prefijo `plantillas/*`, `PutMetricData` solo en el namespace `Identia` y lectura de los secretos concretos de la aplicación |
| Detección | CloudTrail, CloudWatch, SNS | Registro de toda la actividad de la cuenta, alarma `Identia/HighRiskMovements` y alarma por picos de bloqueos del WAF, con aviso por correo |

## 6. Pruebas de seguridad automatizadas

`python manage.py test core` verifica, entre otras cosas, que:

- una firma con secreto incorrecto, un nonce repetido o un timestamp viejo son rechazados;
- cambiar el `?step=` de una petición firmada invalida la firma;
- un secreto rotado y una terminal desactivada dejan de funcionar;
- la cuenta se bloquea tras 5 intentos fallidos y el flujo MFA funciona;
- el auditor no puede crear, editar ni reponer;
- el supervisor no puede ser el mismo solicitante y un cajero no puede aprobar;
- los límites por retiro y diario, el saldo insuficiente, la expiración y la cancelación funcionan;
- el fraccionamiento se detecta y el riesgo alto bloquea el retiro;
- el saldo no se puede editar por la API y la base rechaza saldos negativos y montos no positivos;
- alterar o borrar un movimiento rompe la cadena del libro;
- la bitácora de auditoría no se puede modificar ni borrar;
- el acceso directo al servidor sin pasar por CloudFront se bloquea;
- el registro con rostro crea 3 plantillas cifradas y ninguna imagen; un ángulo incorrecto no llena el anillo;
- subir un cuadro sin orden abierta o con la orden vencida da 409; sin cámara, 5 intentos cancelan la solicitud;
- otra persona no puede entrar con el rostro, un correo inexistente responde igual y `complete/` solo sirve una vez;
- tres códigos equivocados o "No fui yo" rechazan la solicitud y los fallos de rostro y contraseña comparten el bloqueo;
- (en MySQL) dos aprobaciones simultáneas no dejan la caja en negativo.

## 7. Limitaciones conocidas (honestidad técnica) y mejoras

- El perfil al azar y el rechazo de cuadros repetidos elevan el costo de una foto impresa, pero no equivalen a una prueba de vida por video.
- El tramo CloudFront → balanceador va por HTTP dentro de la red de AWS; con un dominio propio y certificado de ACM en el balanceador quedaría cifrado de extremo a extremo.
- La caché (anti-replay, bloqueo y muestras biométricas en curso) vive en la base de datos para que todos los workers la compartan; con mucho tráfico conviene ElastiCache (Redis).
- El umbral de similitud (`BIOMETRIC_MATCH_THRESHOLD`, 0.40 de coseno SFace) y el signo/factor del giro (`BIOMETRIC_YAW_SIGN`, `BIOMETRIC_YAW_FACTOR`) son valores de partida: deben calibrarse con la webcam y la iluminación reales. La prueba de vida por giro no detecta una máscara 3D.
- El secreto de la terminal está en el firmware; en un dispositivo real conviene activar **Flash Encryption** y **Secure Boot** del ESP32.
- El libro detecta alteraciones, pero un administrador de AWS con acceso a la llave del libro podría recalcular la cadena; para eso se puede anclar periódicamente el último hash fuera del sistema (correo, S3 Object Lock).
