#!/usr/bin/env bash
# Preflight: valida que todos los prerrequisitos estén OK antes del despliegue.
# Detecta el 90% de los problemas comunes que rompen `sam deploy`.

set -uo pipefail

# Colores
G="\033[0;32m"
R="\033[0;31m"
Y="\033[1;33m"
N="\033[0m"

errors=0
warnings=0

ok()    { echo -e "  ${G}✓${N} $1"; }
fail()  { echo -e "  ${R}✗${N} $1"; errors=$((errors + 1)); }
warn()  { echo -e "  ${Y}!${N} $1"; warnings=$((warnings + 1)); }
info()  { echo -e "  $1"; }

echo ""
echo "=== Preflight DroneWaste ==="
echo ""

# ----- Comandos requeridos -----
echo "Herramientas:"

if command -v python >/dev/null 2>&1; then
    PYV=$(python --version 2>&1 | awk '{print $2}')
    PYMAJ=$(echo "$PYV" | cut -d. -f1)
    PYMIN=$(echo "$PYV" | cut -d. -f2)
    if [ "$PYMAJ" = "3" ] && [ "$PYMIN" -ge 11 ]; then
        ok "Python $PYV"
    else
        fail "Python $PYV (se requiere 3.11+)"
    fi
else
    fail "Python no instalado"
fi

if command -v aws >/dev/null 2>&1; then
    AWSV=$(aws --version 2>&1 | awk '{print $1}' | cut -d/ -f2)
    AWSMAJ=$(echo "$AWSV" | cut -d. -f1)
    if [ "$AWSMAJ" -ge 2 ]; then
        ok "AWS CLI $AWSV"
    else
        fail "AWS CLI $AWSV (se requiere v2)"
    fi
else
    fail "AWS CLI no instalado. Instálala: https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html"
fi

if command -v sam >/dev/null 2>&1; then
    ok "SAM CLI $(sam --version 2>&1 | awk '{print $4}')"
else
    fail "SAM CLI no instalado. Instálala: pip install aws-sam-cli"
fi

if command -v docker >/dev/null 2>&1; then
    if docker info >/dev/null 2>&1; then
        ok "Docker corriendo"
    else
        fail "Docker instalado pero no corriendo. Inicia Docker Desktop o systemctl start docker"
    fi
else
    fail "Docker no instalado. Instala Docker Desktop o sudo apt install docker.io"
fi

# ----- Credenciales AWS -----
echo ""
echo "Credenciales AWS:"

if aws sts get-caller-identity >/dev/null 2>&1; then
    ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
    USERARN=$(aws sts get-caller-identity --query Arn --output text)
    REGION=$(aws configure get region 2>/dev/null || echo "")
    ok "Cuenta: $ACCOUNT"
    ok "Usuario: $USERARN"
    if [ -z "$REGION" ]; then
        warn "Región no configurada (default será 'us-east-1' por el script de despliegue)"
    else
        ok "Región: $REGION"
    fi
else
    fail "Credenciales AWS no configuradas. Ejecuta: aws configure"
fi

# ----- Permisos básicos -----
echo ""
echo "Permisos AWS (smoke test):"

if aws cloudformation list-stacks --max-items 1 >/dev/null 2>&1; then
    ok "CloudFormation: list-stacks"
else
    fail "Sin permisos de CloudFormation. Adjunta AWSCloudFormationFullAccess al usuario."
fi

if aws lambda list-functions --max-items 1 >/dev/null 2>&1; then
    ok "Lambda: list-functions"
else
    fail "Sin permisos de Lambda. Adjunta AWSLambda_FullAccess."
fi

if aws iot describe-endpoint --endpoint-type iot:Data-ATS >/dev/null 2>&1; then
    ok "IoT Core: describe-endpoint"
else
    fail "Sin permisos de IoT Core. Adjunta AWSIoTFullAccess."
fi

if aws dynamodb list-tables --max-items 1 >/dev/null 2>&1; then
    ok "DynamoDB: list-tables"
else
    fail "Sin permisos de DynamoDB. Adjunta AmazonDynamoDBFullAccess."
fi

if aws s3 ls >/dev/null 2>&1; then
    ok "S3: list-buckets"
else
    fail "Sin permisos de S3. Adjunta AmazonS3FullAccess."
fi

if aws iam list-roles --max-items 1 >/dev/null 2>&1; then
    ok "IAM: list-roles"
else
    fail "Sin permisos de IAM (necesario para crear roles de Lambda). Adjunta IAMFullAccess."
fi

# ----- Archivos del proyecto -----
echo ""
echo "Archivos del proyecto:"

[ -f "infra/template.yaml" ]                    && ok "infra/template.yaml" || fail "infra/template.yaml no existe"
[ -f "infra/deploy.sh" ]                        && ok "infra/deploy.sh"     || fail "infra/deploy.sh no existe"
[ -f "lambdas/ingest/app.py" ]                  && ok "lambdas/ingest/app.py" || fail "lambdas/ingest/app.py no existe"
[ -f "lambdas/router/app.py" ]                  && ok "lambdas/router/app.py" || fail "lambdas/router/app.py no existe"
[ -f "lambdas/router/requirements.txt" ]        && ok "lambdas/router/requirements.txt" || fail "lambdas/router/requirements.txt no existe"
[ -f "data/chapinero_containers.geojson" ]      && ok "data/chapinero_containers.geojson" \
                                                || warn "data/chapinero_containers.geojson no existe (corre: python simulator/generate_containers.py)"

# ----- Resumen -----
echo ""
echo "=== Resumen ==="
if [ "$errors" -gt 0 ]; then
    echo -e "${R}✗ $errors error(es)${N}, $warnings warning(s)"
    echo "Corrige los errores antes de desplegar."
    exit 1
elif [ "$warnings" -gt 0 ]; then
    echo -e "${Y}! $warnings warning(s)${N}, sin errores"
    echo "Puedes desplegar pero revisa las advertencias."
    exit 0
else
    echo -e "${G}✓ Preflight OK, listo para desplegar${N}"
    echo ""
    echo "Próximo paso:"
    echo "  cd infra && ./deploy.sh"
    exit 0
fi
