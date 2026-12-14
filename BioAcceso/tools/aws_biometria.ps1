# Conecta Identia con AWS para guardar en la nube las plantillas biométricas de cada registro.
#  1) Verifica la AWS CLI y tu sesión.
#  2) Crea (o actualiza) la pila CloudFormation infra\biometria-dev.yaml: llave KMS + bucket S3 privado.
#  3) Escribe BIOMETRIC_BUCKET, BIOMETRIC_KMS_KEY_ID y AWS_REGION en backend\.env.
#  4) Sube a S3 las plantillas que ya existían (python manage.py sync_cloud).
# Uso (desde la carpeta BioAcceso):   powershell -ExecutionPolicy Bypass -File tools\aws_biometria.ps1
param([string]$Region = "us-east-1", [string]$Stack = "identia-biometria-dev")
$ErrorActionPreference = "Stop"
$env:Path = [Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [Environment]::GetEnvironmentVariable("Path","User")
$root = Split-Path $PSScriptRoot -Parent
$envFile = Join-Path $root "backend\.env"

if (-not (Get-Command aws -ErrorAction SilentlyContinue)) {
  Write-Host "No está instalada la AWS CLI. Instálela con:" -ForegroundColor Yellow
  Write-Host "  winget install Amazon.AWSCLI" -ForegroundColor Yellow
  Write-Host "Luego cierre y abra PowerShell y vuelva a correr este script."
  exit 1
}

Write-Host "1/4 Verificando su sesión de AWS..." -ForegroundColor Cyan
$identity = aws sts get-caller-identity --output json 2>$null | ConvertFrom-Json
if (-not $identity) {
  Write-Host "La AWS CLI no tiene una sesión válida. Configure sus credenciales con:" -ForegroundColor Yellow
  Write-Host "  aws configure        (Access Key de un usuario IAM)   o   aws configure sso" -ForegroundColor Yellow
  exit 1
}
Write-Host "   Cuenta $($identity.Account) · $($identity.Arn)"

Write-Host "2/4 Creando la llave KMS y el bucket S3 (CloudFormation, 1-2 min)..." -ForegroundColor Cyan
aws cloudformation deploy --region $Region --stack-name $Stack `
  --template-file (Join-Path $root "infra\biometria-dev.yaml") `
  --capabilities CAPABILITY_NAMED_IAM --no-fail-on-empty-changeset
if ($LASTEXITCODE -ne 0) { Write-Host "Falló el despliegue. Revise la consola de CloudFormation." -ForegroundColor Red; exit 1 }
$outputs = aws cloudformation describe-stacks --region $Region --stack-name $Stack `
  --query "Stacks[0].Outputs" --output json | ConvertFrom-Json
$bucket = ($outputs | Where-Object OutputKey -eq "BucketName").OutputValue
$key = ($outputs | Where-Object OutputKey -eq "KeyArn").OutputValue
$policy = ($outputs | Where-Object OutputKey -eq "AppPolicyArn").OutputValue
Write-Host "   Bucket: $bucket"
Write-Host "   Llave KMS: $key"

Write-Host "3/4 Guardando la configuración en backend\.env..." -ForegroundColor Cyan
$lines = @(if (Test-Path $envFile) { Get-Content $envFile -Encoding UTF8 })
$values = [ordered]@{ AWS_REGION = $Region; BIOMETRIC_BUCKET = $bucket; BIOMETRIC_KMS_KEY_ID = $key }
foreach ($k in $values.Keys) {
  $found = $false
  $lines = @($lines | ForEach-Object { if ($_ -match "^\s*$k\s*=") { $found = $true; "$k=$($values[$k])" } else { $_ } })
  if (-not $found) { $lines += "$k=$($values[$k])" }
}
# Sin BOM: el cargador de .env de Django lee UTF-8 puro
[IO.File]::WriteAllLines($envFile, [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))

Write-Host "4/4 Subiendo las plantillas que ya existían..." -ForegroundColor Cyan
$py = Join-Path $root "backend\.venv\Scripts\python.exe"
Push-Location (Join-Path $root "backend")
# "aws login" usa credenciales temporales: boto3 necesita el componente CRT para leerlas
& $py -m pip install -q "boto3[crt]"
& $py manage.py sync_cloud
$syncOk = $LASTEXITCODE -eq 0
Pop-Location
if (-not $syncOk) { Write-Host "No se pudieron subir las plantillas. Revise el error de arriba." -ForegroundColor Red; exit 1 }

Write-Host ""
Write-Host "Listo. Reinicie 'python manage.py runserver' para que tome la nueva configuración." -ForegroundColor Green
Write-Host "Desde ahora cada registro sube su plantilla cifrada a s3://$bucket/plantillas/"
Write-Host "Permisos mínimos para producción (adjuntar al rol/usuario del backend): $policy"
