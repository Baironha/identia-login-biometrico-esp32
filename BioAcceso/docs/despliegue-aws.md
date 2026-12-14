# Despliegue en AWS

> Costo aproximado: RDS `db.t4g.micro` + 1 instancia `t3.micro` + balanceador + WAF ≈ 40–55 USD/mes fuera de la
> capa gratuita (el balanceador y el WAF son lo más caro). **Borre la pila al terminar la exposición**
> (`aws cloudformation delete-stack --stack-name identia`) para no generar cobros.

## Requisitos

1. Cuenta de AWS con un usuario con permisos de administrador (o AWS SSO).
2. [AWS CLI v2](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) configurado: `aws configure` (región `us-east-1`).
3. Node.js 20+ y Python 3.12+.
4. Opcional: `pip install cfn-lint` y `cfn-lint infra/cloudformation.yaml` para validar la plantilla.

## Opción A: un solo comando

Windows (PowerShell):

```powershell
.\infra\deploy.ps1 -AlertEmail tu@correo.com
```

Linux / macOS / WSL / Git Bash:

```bash
./infra/deploy.sh tu@correo.com
```

El script:

1. Crea la infraestructura con CloudFormation (≈ 20–25 min la primera vez; RDS y CloudFront son lo más lento). La instancia de Elastic Beanstalk es `t3.micro` (demo, capa gratuita).
2. Empaqueta y despliega el backend Django en Elastic Beanstalk (aplica migraciones automáticamente).
3. Compila el panel React, lo sube a S3 e invalida la caché de CloudFront.
4. Imprime la URL pública `https://dxxxx.cloudfront.net`.

El correo de alertas recibe un mensaje de confirmación de SNS: acéptelo para recibir los avisos de
**movimientos de alto riesgo** (`Identia/HighRiskMovements`) y de ataques bloqueados por el WAF.

Si CloudFormation falla en `EbEnvironment` por el nombre de la plataforma, consulte la vigente y pásela como parámetro:

```bash
aws elasticbeanstalk list-available-solution-stacks --query "SolutionStacks[?contains(@, 'Python 3.12')]"
aws cloudformation deploy ... --parameter-overrides SolutionStackName="64bit Amazon Linux 2023 vX.Y.Z running Python 3.12"
```

## Qué crea la plantilla

| Recurso | Para qué |
|---|---|
| RDS for MySQL 8.4 (`identia`) | Saldos, movimientos y libro inalterable; subred privada, KMS y TLS obligatorio |
| Secrets Manager | Llave de Django, llave maestra de terminales, **llave del libro** (`ledger_key`) y secreto de origen de CloudFront |
| S3 de plantillas | Sobres cifrados en `plantillas/` (SSE-KMS). No se suben fotos |
| Elastic Beanstalk | API Django en `t3.micro`; variables `BIOMETRIC_KMS_KEY_ID`, `BIOMETRIC_BUCKET`, `CURRENCY=CRC`, `CLOUDWATCH_METRICS=1` |
| CloudFront + WAF | Panel y API bajo el mismo dominio HTTPS. El cuerpo grande solo se acepta en las rutas de cuadros biométricos |
| CloudWatch + SNS | Alarma de movimientos de alto riesgo y de bloqueos del WAF |

## Crear el administrador, el auditor y las terminales (sin abrir SSH)

```bash
# 1. Entrar a la instancia por AWS Systems Manager Session Manager
aws ssm start-session --target <id-de-la-instancia-ec2>

# 2. Dentro de la instancia
sudo -s
cd /var/app/current
source /var/app/venv/*/bin/activate
export $(/opt/elasticbeanstalk/bin/get-config --output YAML environment | sed 's/: /=/' | xargs)
python manage.py create_admin_user su@correo.com
python manage.py create_auditor_user auditor@correo.com
```

Las cajas y las terminales se crean desde el panel (*Cajas → Nueva caja* y *Terminales ESP32 → Registrar
terminal*) o con `python manage.py create_terminal "Caja principal - Terminal 1" --cash-box "Caja principal"`.

## Conectar la terminal de Wokwi

1. En el panel `https://dxxxx.cloudfront.net` vaya a **Terminales ESP32 → Registrar terminal** y elija su caja.
2. Copie el `DEVICE_ID` y el `DEVICE_SECRET` que aparecen (el secreto se muestra una sola vez).
3. En Wokwi, edite en `sketch.ino`: `API_BASE` (la URL de CloudFront), `DEVICE_ID` y `DEVICE_SECRET`.
4. Deje `USE_AMAZON_CA 1` (CloudFront usa un certificado de Amazon). No hay fotos simuladas: la webcam del panel
   es la cámara del ESP32 y solo toma cuadros cuando la terminal lo ordena.
5. Inicie la simulación: en el panel la terminal aparecerá **En línea** con su señal WiFi y temperatura.

> Nota: los secretos no deben quedar en un proyecto público. Para la exposición puede guardar en Wokwi una
> copia del proyecto con las credenciales reales y no compartir ese enlace, o rotar el secreto al terminar.

## Activar el MFA del administrador

Panel → **Seguridad** → *Activar MFA* → escanear el QR con Google Authenticator o Authy → ingresar el código.

## Obtener los datos para el análisis

Desde la instancia (Session Manager):

```bash
python manage.py export_movements --output /tmp/movimientos.csv
```

y luego en su computadora: `python analisis/analisis_movimientos.py movimientos.csv`.

## Eliminar todo

```bash
aws cloudformation delete-stack --stack-name identia
aws cloudformation delete-stack --stack-name identia-biometria-dev   # vacíe antes el bucket de plantillas
```

(RDS deja un *snapshot* final por seguridad; bórrelo en la consola de RDS si no lo necesita. Los buckets S3 deben
vaciarse antes de que CloudFormation pueda borrarlos.)
