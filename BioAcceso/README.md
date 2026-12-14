# Identia — Control de caja chica con verificación facial, ESP32 y AWS

**Proyecto IPM (Interacción Persona-Máquina) · ULEAD · TTCT0020**
Enfoque: **ciberseguridad en la nube**.

En restaurantes, ferreterías, farmacias y cooperativas el efectivo de la caja chica sale con un vale de papel,
una firma o un PIN compartido. Al cierre faltan billetes y nadie sabe quién los sacó: *"fulano lo autorizó"*.
**Identia** pone una terminal ESP32 junto a la caja. La persona pide el retiro en el panel web (monto y concepto) y,
**antes de que salga el dinero**, la terminal verifica **su rostro** con la cámara; solo entonces se descuenta el saldo
y el relé abre la gaveta. La terminal no tiene teclado: no se toca nada. Cada movimiento queda sellado en un
**libro inalterable** (cadena HMAC). El rostro se guarda solo como plantilla cifrada (MySQL y respaldo en **AWS S3 + KMS**),
y el panel en React muestra saldos, alertas de fraude, arqueos y una página de **análisis de datos**.

![Arquitectura](docs/arquitectura.png)

## Cómo funciona

1. **Registro libre "tipo huella":** en `/registro` cualquier persona escribe nombre, correo y contraseña y acepta el consentimiento. La terminal toma la solicitud sola y guía 3 etapas (perfil izquierdo, perfil derecho, de frente; una captura por etapa). La OLED y el panel muestran lo mismo: una cabeza 3D que gira hacia el lado pedido y se llena de color. Al terminar, modal de éxito (**Aceptar** → login) o de error (**Reintentar** / **Cancelar**). La cuenta queda activa de inmediato (`REGISTRATION_AUTO_APPROVE=1`, rol `REGISTER_DEFAULT_ROLE`).
2. **Login con el rostro:** pestaña **Datos biométricos** → correo → la terminal verifica 1:1 (de frente + un perfil elegido al azar: una foto no puede girar). Si hay MFA, después pide el código TOTP.
3. **Retiro de caja chica (acción sensible):** *Movimientos → Nuevo retiro* → monto, concepto y detalle. Antes de pedir el rostro se validan saldo, límite por retiro y límite diario. La terminal verifica 1:1 el rostro de **quien lo pidió**; si coincide, el motor de riesgo puntúa el retiro (riesgo alto = bloqueado y alerta), el saldo se descuenta de forma atómica (`select_for_update`), el movimiento se sella en el libro y el relé abre la gaveta 5 s con LED verde y tono. Si no coincide: LED rojo, 3 pitidos, "El retiro no se hizo" y **no se descuenta nada**.
4. **Comunicación segura con el ESP32:** Wokwi no recibe conexiones, así que la terminal consulta al backend (long-poll) con HTTPS y firma cada petición con HMAC-SHA256 + timestamp NTP + nonce. El ESP32 ordena cada captura; la webcam solo puede subir un cuadro si responde a una orden abierta, de un solo uso.
5. **Nube:** cada plantilla nueva se cifra (AES-256-GCM con llave de datos de **KMS**) y una cola (outbox) la respalda en un bucket **S3** privado (SSE-KMS, solo TLS, versionado) creado con CloudFormation (`infra/biometria-dev.yaml`).
6. **Panel y análisis:** los movimientos aparecen en tiempo real; la página **Análisis de datos** responde con gráficos *¿qué patrones de retiro indican robo interno o fraude y cuánto dinero representan?*

## Estructura

| Carpeta | Contenido |
|---|---|
| `esp32/wokwi/` | Firmware de la terminal para Wokwi (OLED, relé, LEDs, buzzer; sin teclado). La "cámara" del ESP32 es la webcam del panel: el ESP32 ordena cada captura |
| `esp32/esp32-cam/` | Versión física con ESP32-CAM (cámara real) |
| `backend/` | API **Django 5 + Django REST Framework**: empleados, cajas, terminales, movimientos, riesgo, libro, arqueos, registro y login con rostro (OpenCV YuNet + SFace) (89 pruebas) |
| `frontend/` | **React 19 + Vite + Tailwind CSS 4**: panel de administración y vista de auditor (solo lectura) |
| `infra/` | **CloudFormation**: `biometria-dev.yaml` (KMS + S3 + IAM, en uso) y `cloudformation.yaml` (despliegue completo: VPC, RDS, Elastic Beanstalk, CloudFront, WAF, CloudTrail, alarmas) |
| `analisis/` | Análisis de datos en Python (gráficos PNG); el mismo análisis está en vivo en la página **Análisis de datos** |
| `docs/` | Arquitectura, seguridad, justificación IPM, modelo de negocio, despliegue y guion de la demo |

## Enlaces

- Documentos: [Seguridad](docs/seguridad.md) · [Justificación IPM](docs/ipm-justificacion.md) · [Modelo de negocio](docs/modelo-negocio.md) · [Despliegue en AWS](docs/despliegue-aws.md) · [Guion de la demo](docs/guia-demo.md)
## Probar en su computadora (sin AWS)

Requisitos: Python 3.10+, Node 20+ y MySQL 8 corriendo en `127.0.0.1:3306`.

**1. Crear la base de datos** (en MySQL Workbench o la consola de MySQL):

```sql
CREATE DATABASE identia CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
```

**2. Configurar la conexión:** copie `backend/.env.example` como `backend/.env` y escriba su contraseña de MySQL en `DB_PASSWORD=`.

**3. Backend** (PowerShell):

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python manage.py migrate
python manage.py createcachetable                      # caché compartida (muestras biométricas, bloqueo, anti-replay)
python manage.py download_models                       # modelos faciales YuNet y SFace (verifica SHA-256)
python manage.py create_admin_user su@correo.com      # rol administrador; se entra al panel con correo y contraseña
python manage.py create_auditor_user auditor@correo.com   # opcional: rol auditor (solo lectura)
python manage.py create_terminal "Terminal 1" --cash-box "Caja principal"   # imprime DEVICE_ID y DEVICE_SECRET
python manage.py runserver
```

**4. Front-end** (otra terminal):

```powershell
cd frontend
npm install
npm run dev                                # http://localhost:5173
```

**5. Terminal Wokwi contra su computadora:** el firmware ya está hecho; en `esp32/wokwi/sketch.ino` solo cambie
`API_BASE` (URL HTTPS pública del backend; en desarrollo la de un túnel `cloudflared tunnel --url http://localhost:8000`),
`DEVICE_ID` y `DEVICE_SECRET` (los imprime `create_terminal`) y `USE_AMAZON_CA` / `DEV_ROOT_CA` según el certificado.
No hay fotos simuladas: cuando el ESP32 ordena una captura, la webcam del panel toma el cuadro.

**Registro y login con rostro ("tipo huella"):**

- *¿No tiene cuenta? Regístrese* (`/registro`) → nombre, correo, contraseña y consentimiento → la terminal se activa
  sola y guía 3 etapas (perfil izquierdo, perfil derecho y de frente). La cuenta queda **activa** al terminar.
  Para que una cuenta pueda hacer retiros debe tener rol administrador:
  `python manage.py activate_pending_users --role admin` (cuentas pendientes) o `create_admin_user`.
- En el login, la pestaña **Datos biométricos** pide el correo y verifica 1:1 el rostro (frente + un perfil al azar).
  Si hay MFA, después pide el código TOTP.
- Solo se guardan plantillas cifradas (AES-256-GCM, revocables); los cuadros se analizan en memoria y se descartan.
  El umbral (`BIOMETRIC_MATCH_THRESHOLD`) y el signo del giro (`BIOMETRIC_YAW_SIGN`) se calibran con la webcam real.

Los arqueos (y los retiros de empleados enrolados por la API de terminal) usan el mismo protocolo que el login: el ESP32 ordena cada cuadro y la página
`/terminal-camara` (grupo `terminal`) responde con la webcam. La caja identifica 1:N contra los empleados
activos con OpenCV (YuNet + SFace) y confirma el perfil; si dos empleados quedan a menos de 0.03, el
resultado es `ambiguous`. No se guardan fotos, solo plantillas cifradas. La base de datos en AWS es
**Amazon RDS for MySQL 8.4**. Elastic Beanstalk queda en `t3.micro` para la demo (capa gratuita).

Pruebas automáticas del backend: `python manage.py test core` (crean y borran una base `test_identia` en su MySQL).

Análisis de datos: la página **Análisis de datos** del panel calcula todo en vivo desde la base. Si todavía hay
pocos retiros reales, se puede agregar un historial **simulado** (queda marcado como tal y pasa por la misma lógica
de límites, riesgo, doble autorización y libro):

```powershell
python manage.py simulate_movements --days 60     # caja "Caja Sucursal Centro (simulada)"
```

Versión en Python con gráficos PNG:

```powershell
pip install -r ..\analisis\requirements.txt
python manage.py export_movements --output ..\analisis\movimientos.csv
python ..\analisis\analisis_movimientos.py ..\analisis\movimientos.csv
```

El script genera `analisis/graficos/` y `analisis/resultados.md` a partir de los movimientos de su base.
