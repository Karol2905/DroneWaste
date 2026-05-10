#!/usr/bin/env bash
# Despliegue del stack DroneWaste a AWS.
# Requiere: AWS CLI configurado, SAM CLI, Docker corriendo.

set -euo pipefail

PROJECT="${PROJECT:-dronewaste}"
ENV="${ENV:-demo}"
REGION="${AWS_REGION:-us-east-1}"
STACK_NAME="${PROJECT}-${ENV}"

echo "==> Validando template..."
sam validate --template template.yaml --region "${REGION}"

echo "==> Build (con contenedor para igualar runtime de Lambda)..."
sam build --template template.yaml --use-container

echo "==> Despliegue del stack ${STACK_NAME} en ${REGION}..."
sam deploy \
  --stack-name "${STACK_NAME}" \
  --region "${REGION}" \
  --capabilities CAPABILITY_IAM \
  --resolve-s3 \
  --no-confirm-changeset \
  --no-fail-on-empty-changeset \
  --parameter-overrides \
    "ProjectName=${PROJECT}" \
    "Environment=${ENV}"

echo ""
echo "==> Stack desplegado. Endpoints clave:"
aws cloudformation describe-stacks \
  --stack-name "${STACK_NAME}" \
  --region "${REGION}" \
  --query "Stacks[0].Outputs" \
  --output table

echo ""
echo "==> IoT endpoint:"
aws iot describe-endpoint --endpoint-type iot:Data-ATS --region "${REGION}" --output text --query endpointAddress

echo ""
echo "Listo. Próximo paso: provisionar el dron con:"
echo "  python ../scripts/provision_drone.py --thing-name dw-drone-01 --region ${REGION}"
