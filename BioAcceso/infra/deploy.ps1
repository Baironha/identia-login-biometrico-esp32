# Despliegue completo de Identia en AWS desde Windows (PowerShell 7+).
# Requisitos: AWS CLI v2 configurado (aws configure / aws sso login) y Node 20+.
# Uso:  .\infra\deploy.ps1 -AlertEmail tu@correo.com
param([string]$AlertEmail = "")
$ErrorActionPreference = "Stop"
$Stack = "identia"
$env:AWS_REGION = "us-east-1"   # WAF para CloudFront exige us-east-1
$Root = Split-Path -Parent $PSScriptRoot

Write-Host "==> 1/4 Infraestructura (CloudFormation)"
aws cloudformation deploy --stack-name $Stack --template-file "$Root\infra\cloudformation.yaml" `
  --capabilities CAPABILITY_IAM --parameter-overrides "AlertEmail=$AlertEmail"
if ($LASTEXITCODE -ne 0) { throw "Falló CloudFormation" }

function Out($k) { aws cloudformation describe-stacks --stack-name $Stack --query "Stacks[0].Outputs[?OutputKey=='$k'].OutputValue" --output text }
$AppUrl = Out AppUrl; $Dist = Out DistributionId; $Front = Out FrontendBucketName
$EbApp = Out EbApplicationName; $EbEnv = Out EbEnvironmentName

Write-Host "==> 2/4 Backend Django -> Elastic Beanstalk"
$Version = "v" + (Get-Date -Format "yyyyMMddHHmmss")
$EbBucket = aws elasticbeanstalk create-storage-location --query S3Bucket --output text
$Zip = Join-Path $env:TEMP "identia-$Version.zip"
$Files = Get-ChildItem "$Root\backend" -Force | Where-Object { $_.Name -notin @("__pycache__", "db.sqlite3", ".env", "staticfiles", ".venv") }
Compress-Archive -Path $Files.FullName -DestinationPath $Zip -Force
aws s3 cp $Zip "s3://$EbBucket/identia/$Version.zip" --sse aws:kms | Out-Null
aws elasticbeanstalk create-application-version --application-name $EbApp --version-label $Version `
  --source-bundle "S3Bucket=$EbBucket,S3Key=identia/$Version.zip" | Out-Null
aws elasticbeanstalk update-environment --environment-name $EbEnv --version-label $Version | Out-Null
aws elasticbeanstalk wait environment-updated --environment-names $EbEnv

Write-Host "==> 3/4 Front-end React -> S3 + CloudFront"
Push-Location "$Root\frontend"
npm ci; $env:VITE_API_URL = ""; npm run build
Pop-Location
aws s3 sync "$Root\frontend\dist" "s3://$Front" --delete
aws cloudfront create-invalidation --distribution-id $Dist --paths "/*" | Out-Null

Write-Host "==> 4/4 Listo"
Write-Host "Panel: $AppUrl"
Write-Host "API_BASE para las terminales ESP32 (sketch.ino): $AppUrl"
Write-Host "Para crear el administrador, el auditor y las terminales vea docs/despliegue-aws.md (Session Manager, sin SSH)."
