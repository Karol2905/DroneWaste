#!/usr/bin/env bash
# Borra todo lo creado por la demo.
# CUIDADO: esto elimina datos. Usalo solo cuando termines.

set -euo pipefail

PROJECT="${PROJECT:-dronewaste}"
ENV="${ENV:-demo}"
REGION="${AWS_REGION:-us-east-1}"
STACK_NAME="${PROJECT}-${ENV}"

echo "==> Limpiando recursos de la demo en región ${REGION}..."

# 1. Vaciar el bucket de eventos antes de borrar el stack
EVENTS_BUCKET=$(aws cloudformation describe-stacks \
  --stack-name "${STACK_NAME}" \
  --region "${REGION}" \
  --query "Stacks[0].Outputs[?OutputKey=='EventsBucketName'].OutputValue" \
  --output text 2>/dev/null || true)

if [ -n "${EVENTS_BUCKET:-}" ] && [ "${EVENTS_BUCKET}" != "None" ]; then
    echo "==> Vaciando bucket s3://${EVENTS_BUCKET}..."
    aws s3 rm "s3://${EVENTS_BUCKET}" --recursive --region "${REGION}" || true
fi

# 2. Detach + delete certs creados a mano (no los maneja CloudFormation)
echo "==> Limpiando certificados de drones..."
for CERT_FILE in simulator/certs/*.cert.arn; do
    [ -e "${CERT_FILE}" ] || continue
    CERT_ARN=$(cat "${CERT_FILE}")
    CERT_ID=$(echo "${CERT_ARN}" | awk -F'/' '{print $NF}')
    THING_NAME=$(basename "${CERT_FILE}" .cert.arn)

    echo "  Cert: ${CERT_ID} (Thing: ${THING_NAME})"
    aws iot detach-thing-principal --thing-name "${THING_NAME}" --principal "${CERT_ARN}" --region "${REGION}" || true

    POLICIES=$(aws iot list-attached-policies --target "${CERT_ARN}" --region "${REGION}" --query "policies[].policyName" --output text 2>/dev/null || true)
    for POLICY in ${POLICIES}; do
        aws iot detach-policy --policy-name "${POLICY}" --target "${CERT_ARN}" --region "${REGION}" || true
    done

    aws iot update-certificate --certificate-id "${CERT_ID}" --new-status INACTIVE --region "${REGION}" || true
    aws iot delete-certificate --certificate-id "${CERT_ID}" --region "${REGION}" || true
    aws iot delete-thing --thing-name "${THING_NAME}" --region "${REGION}" || true
done

# 3. Borrar el stack
echo "==> Borrando stack ${STACK_NAME}..."
aws cloudformation delete-stack --stack-name "${STACK_NAME}" --region "${REGION}"
aws cloudformation wait stack-delete-complete --stack-name "${STACK_NAME}" --region "${REGION}"

# 4. Limpieza local
rm -f simulator/certs/*.pem simulator/certs/*.key simulator/certs/*.arn

echo "==> Limpieza completa."
