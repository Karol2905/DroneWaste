"""
DroneWaste — Lambda dronewaste-ingest

Recibe eventos del IoT Rule (SQL: SELECT * FROM 'dronewaste/+/observations'),
valida el payload, persiste en DynamoDB el estado del contenedor y archiva
el evento crudo en S3 (formato JSON Lines particionado por fecha).

Si detecta estado=4 (Desbordado), invoca asíncronamente la Lambda de ruteo
para gatillar reoptimización inmediata.

Variables de entorno requeridas:
- STATE_TABLE
- EVENTS_BUCKET
- ROUTER_FUNCTION_NAME
- LOG_LEVEL (opcional, default INFO)
"""
import json
import logging
import os
import time
from datetime import datetime, timezone
from decimal import Decimal

import boto3
from botocore.exceptions import ClientError

# Logging
log_level = os.environ.get("LOG_LEVEL", "INFO")
logger = logging.getLogger()
logger.setLevel(log_level)

# Clientes (reutilizados entre invocaciones para evitar cold start)
_dynamodb = boto3.resource("dynamodb")
_s3 = boto3.client("s3")
_lambda = boto3.client("lambda")

STATE_TABLE = os.environ["STATE_TABLE"]
EVENTS_BUCKET = os.environ["EVENTS_BUCKET"]
ROUTER_FUNCTION_NAME = os.environ.get("ROUTER_FUNCTION_NAME", "")

_table = _dynamodb.Table(STATE_TABLE)


REQUIRED_FIELDS = {"container_id", "timestamp", "state", "lat", "lon", "drone_id"}
VALID_STATES = {0, 1, 2, 3, 4}


class ValidationError(Exception):
    pass


def validate(payload: dict) -> dict:
    """
    Valida el payload y devuelve un record listo para DynamoDB.

    Solo convierte a Decimal los campos que se persisten en DynamoDB
    (DynamoDB requiere Decimal para números). Los campos de telemetría
    como inference_latency_ms y battery_pct se archivan en S3 desde el
    payload crudo, no necesitan conversión.
    """
    missing = REQUIRED_FIELDS - set(payload.keys())
    if missing:
        raise ValidationError(f"Campos faltantes: {missing}")

    state = payload["state"]
    if state not in VALID_STATES:
        raise ValidationError(f"Estado inválido: {state}")

    try:
        lat = float(payload["lat"])
        lon = float(payload["lon"])
    except (TypeError, ValueError) as e:
        raise ValidationError(f"lat/lon inválidos: {e}")

    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValidationError(f"lat/lon fuera de rango: {lat}, {lon}")

    return {
        "container_id": str(payload["container_id"]),
        "drone_id": str(payload["drone_id"]),
        "timestamp": str(payload["timestamp"]),
        "state": int(state),
        "state_label": payload.get("state_label", ""),
        "lat": Decimal(str(round(lat, 6))),
        "lon": Decimal(str(round(lon, 6))),
        "confidence": Decimal(str(round(float(payload.get("confidence", 0.0)), 4))),
    }


def upsert_state(record: dict):
    """Actualiza el estado del contenedor (último visto)."""
    _table.update_item(
        Key={"container_id": record["container_id"]},
        UpdateExpression=(
            "SET #s = :s, "
            "    state_label = :sl, "
            "    last_seen = :ts, "
            "    last_drone = :d, "
            "    confidence = :c, "
            "    lat = :lat, "
            "    lon = :lon, "
            "    updates = if_not_exists(updates, :zero) + :one"
        ),
        ExpressionAttributeNames={"#s": "state"},
        ExpressionAttributeValues={
            ":s": record["state"],
            ":sl": record["state_label"],
            ":ts": record["timestamp"],
            ":d": record["drone_id"],
            ":c": record["confidence"],
            ":lat": record["lat"],
            ":lon": record["lon"],
            ":zero": 0,
            ":one": 1,
        },
    )


def archive_to_s3(payload: dict):
    """Escribe el evento crudo (payload original del dron) en S3."""
    now = datetime.now(timezone.utc)
    container_id = payload.get("container_id", "unknown")
    key = (
        f"events/year={now.year:04d}/month={now.month:02d}/"
        f"day={now.day:02d}/hour={now.hour:02d}/"
        f"{container_id}-{int(now.timestamp() * 1000)}.json"
    )
    body = json.dumps(payload).encode("utf-8")
    _s3.put_object(
        Bucket=EVENTS_BUCKET,
        Key=key,
        Body=body,
        ContentType="application/json",
    )


def trigger_router(record: dict):
    """Invoca la Lambda de ruteo asíncronamente."""
    if not ROUTER_FUNCTION_NAME:
        logger.warning("ROUTER_FUNCTION_NAME no configurado, skip de reruteo")
        return
    try:
        _lambda.invoke(
            FunctionName=ROUTER_FUNCTION_NAME,
            InvocationType="Event",  # async
            Payload=json.dumps({
                "trigger": "overflow",
                "container_id": record["container_id"],
                "timestamp": record["timestamp"],
            }).encode("utf-8"),
        )
        logger.info("Reruteo disparado para %s", record["container_id"])
    except ClientError as e:
        logger.error("No se pudo disparar router: %s", e)


def handler(event, context):
    """
    Punto de entrada. El IoT Rule entrega un único mensaje (no un batch),
    pero soportamos ambos formatos por robustez.
    """
    t0 = time.time()
    records = event if isinstance(event, list) else [event]

    processed = 0
    errors = 0
    overflow_triggered = False

    for raw in records:
        try:
            record = validate(raw)
            upsert_state(record)
            archive_to_s3(raw)  # payload crudo del dron, con telemetría completa
            if record["state"] == 4 and not overflow_triggered:
                trigger_router(record)
                overflow_triggered = True
            processed += 1
        except ValidationError as e:
            logger.warning("Payload inválido: %s — payload=%s", e, raw)
            errors += 1
        except ClientError as e:
            logger.error("Error AWS: %s", e)
            errors += 1
            raise  # deja que IoT Rule lo reintente

    latency_ms = (time.time() - t0) * 1000
    logger.info(
        "ingest done | processed=%d errors=%d latency=%.1fms overflow=%s",
        processed, errors, latency_ms, overflow_triggered,
    )

    return {
        "statusCode": 200,
        "processed": processed,
        "errors": errors,
        "latency_ms": round(latency_ms, 1),
    }
