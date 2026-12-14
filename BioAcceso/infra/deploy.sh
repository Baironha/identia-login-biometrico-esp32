#!/usr/bin/env bash
# Despliegue completo de Identia en AWS (Linux, macOS, WSL o Git Bash).
# Requisitos: AWS CLI v2 configurado (aws configure / aws sso login), Node 20+, zip.
# Uso: ./infra/deploy.sh [correo-para-alertas]
set -euo pipefail

STACK=identia
REGION=us-east-1          # WAF para CloudFront exige us-east-1
ALERT_EMAIL="${1:-}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export AWS_REGION=$REGION

echo "==> 1/4 Infraestructura (CloudFormation)"
aws cloudformation deploy \
  --stack-name "$STACK" \
  --template-file "$ROOT/infra/cloudformation.yaml" \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides AlertEmail="$ALERT_EMAIL"

out() { aws cloudformation describe-stacks --stack-name "$STACK" --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text; }
APP_URL=$(out AppUrl); DIST=$(out DistributionId); FRONT=$(out FrontendBucketName)
EB_APP=$(out EbApplicationName); EB_ENV=$(out EbEnvironmentName)

echo "==> 2/4 Backend Django -> Elastic Beanstalk"
VERSION="v$(date +%Y%m%d%H%M%S)"
EB_BUCKET=$(aws elasticbeanstalk create-storage-location --query S3Bucket --output text)
ZIP="/tmp/identia-$VERSION.zip"
(cd "$ROOT/backend" && zip -qr "$ZIP" . -x "__pycache__/*" "*.pyc" "db.sqlite3" ".env" "staticfiles/*" ".venv/*")
aws s3 cp "$ZIP" "s3://$EB_BUCKET/identia/$VERSION.zip" --sse aws:kms >/dev/null
aws elasticbeanstalk create-application-version --application-name "$EB_APP" --version-label "$VERSION" \
  --source-bundle S3Bucket="$EB_BUCKET",S3Key="identia/$VERSION.zip" >/dev/null
aws elasticbeanstalk update-environment --environment-name "$EB_ENV" --version-label "$VERSION" >/dev/null
aws elasticbeanstalk wait environment-updated --environment-names "$EB_ENV"

echo "==> 3/4 Front-end React -> S3 + CloudFront"
(cd "$ROOT/frontend" && npm ci && VITE_API_URL="" npm run build)
aws s3 sync "$ROOT/frontend/dist" "s3://$FRONT" --delete
aws cloudfront create-invalidation --distribution-id "$DIST" --paths "/*" >/dev/null

echo "==> 4/4 Listo"
echo "Panel:  $APP_URL"
echo "API para las terminales ESP32 (API_BASE en sketch.ino): $APP_URL"
echo
echo "Crear el primer administrador (sin SSH, por Session Manager):"
echo "  aws ssm start-session --target \$(aws ec2 describe-instances --filters Name=tag:elasticbeanstalk:environment-name,Values=$EB_ENV Name=instance-state-name,Values=running --query 'Reservations[0].Instances[0].InstanceId' --output text)"
echo "  sudo -s; cd /var/app/current; source /var/app/venv/*/bin/activate; set -a; source <(/opt/elasticbeanstalk/bin/get-config --output YAML environment | sed 's/: /=/'); set +a"
echo "  python manage.py create_admin_user su@correo.com"
echo "  python manage.py create_auditor_user auditor@correo.com"
echo "  python manage.py create_terminal \"Terminal caja principal\" --cash-box \"Caja principal\""
