# Arquitectura técnica de la demo

## Mapeo paper → demo

Esta tabla traza qué componente del paper cubre cada pieza de la demo y qué simplificaciones se hicieron.

| Componente del paper | Implementación en la demo | Simplificación |
|---|---|---|
| Drones DJI Mini 3 Pro + RPi 4 | `simulator/drone_sim.py` | 100% software; emite ground truth en lugar de inferir |
| Modelo MobileNetV3-Large INT8 | `model/train.py` + `quantize_export.py` | Opcional. Se entrena sobre dataset sintético si no hay TACO re-etiquetado |
| AWS IoT Core MQTT + X.509 | Igual, recursos en `template.yaml` + `provision_drone.py` | — (idéntico al paper) |
| Lambda `dronewaste-ingest` | `lambdas/ingest/app.py` | — (idéntico al paper) |
| Kinesis Firehose → S3 Parquet | Lambda escribe directo a S3 (JSON Lines) | Una pieza menos. Para producción: añadir Firehose y convertir a Parquet con AWS Glue |
| DynamoDB estado de contenedores | Igual, tabla `dronewaste-demo-state` | — (idéntico al paper) |
| Lambda `dronewaste-router` con ALNS | `lambdas/router/app.py` con OR-Tools GUIDED_LOCAL_SEARCH | ALNS sustituido por GLS, equivalente práctico sin escribir solver custom |
| SageMaker reentrenamiento | No incluido en demo MVP | Se documenta pero no se despliega |
| Dashboard QuickSight | Streamlit con Folium | Más rápido de configurar; visual equivalente |
| App de conductor | Vista del dashboard | Para una demo MVP el dashboard cubre ambos |
| Sensores ultrasónicos backup | No incluido | Mencionado en presentación |

## Flujo de datos

```
[1] Simulador del dron
     │
     │ MQTT (TLS, X.509 mutual auth)
     │ Topic: dronewaste/{drone_id}/observations
     ▼
[2] AWS IoT Core
     │
     │ IoT Rule (SQL: SELECT * FROM 'dronewaste/+/observations')
     ▼
[3] Lambda dronewaste-ingest
     │
     ├──► DynamoDB dronewaste-demo-state    (estado actual de cada contenedor)
     ├──► S3 dronewaste-demo-events-*       (archivo histórico, particionado por fecha/hora)
     │
     │ if state == 4: invoke async
     ▼
[4] Lambda dronewaste-router
     │
     │  - Lee DynamoDB scan(state >= 3)
     │  - Resuelve CVRP con OR-Tools (GLS, 30s)
     │  - Escribe plan en DynamoDB dronewaste-demo-routes
     ▼
[5] Dashboard Streamlit
     │  - Lee state + routes
     │  - Mapa Folium con contenedores y rutas
     │  - Botón para invocar router manualmente
```

## Esquema de payload del dron

```json
{
  "schema_version": "1.0",
  "drone_id": "dw-drone-01",
  "container_id": "CHAP-00427",
  "timestamp": "2026-05-09T14:23:01.123Z",
  "lat": 4.65821,
  "lon": -74.05433,
  "state": 4,
  "state_label": "DESBORDADO",
  "confidence": 0.927,
  "inference_latency_ms": 89.4,
  "battery_pct": 78.3
}
```

## Esquema DynamoDB `state`

| Campo | Tipo | Descripción |
|---|---|---|
| container_id (PK) | S | ID del contenedor (e.g. CHAP-00427) |
| state | N | 0-4 (Vacío, Bajo, Medio, Alto, Desbordado) |
| state_label | S | Texto del estado |
| last_seen | S | ISO timestamp de la última observación |
| last_drone | S | drone_id que reportó |
| confidence | N | Confianza del modelo |
| lat / lon | N | Coordenadas |
| updates | N | Contador de actualizaciones |

## Esquema DynamoDB `routes`

| Campo | Tipo | Descripción |
|---|---|---|
| route_id (PK) | S | plan-YYYYMMDD-HHMMSS-{uuid} |
| created_at (SK) | S | ISO timestamp |
| trigger | S | overflow / manual / scheduled |
| vehicles_used | N | |
| containers_visited | N | |
| total_distance_m | N | |
| total_load_l | N | |
| solve_seconds | N | Tiempo del solver |
| routes | L | Array de {vehicle_id, stops[], distance_m, load_l} |

## Decisiones de diseño

### Por qué OR-Tools y no ALNS custom

El paper menciona ALNS (Adaptive Large Neighborhood Search). En la práctica, OR-Tools con `GUIDED_LOCAL_SEARCH` da soluciones de calidad comparable en tiempos similares para los tamaños de problema del paper (50-200 contenedores activos por reoptimización). Construir ALNS desde cero requeriría 1-2 semanas. Si necesitas exactamente ALNS, puedes integrar `pyVRP` (que sí lo implementa) reemplazando la sección `solve_vrp()`.

### Por qué Streamlit y no QuickSight

QuickSight requiere:
- Configurar IAM y permisos de QuickSight
- Definir un dataset desde Athena
- Configurar Athena para leer el formato Parquet de S3
- Diseñar dashboards con drag-and-drop

Tiempo realista: 4-6 horas. Streamlit con Folium da el mismo impacto visual en 30 minutos y es más interactivo (botón de "Recalcular rutas").

Para producción real, sí conviene QuickSight para los supervisores y stakeholders.

### Por qué simulador 100% Python en lugar de RPi real

Una RPi real con dron requeriría:
- Conseguir hardware (~$200 + $800 dron)
- Configurar conectividad 4G LTE
- Compilar TFLite para ARM y deployar el modelo
- Setup físico para grabar la demo con el dron volando

Tiempo realista: 1-2 semanas. La demo con simulador transmite el mismo mensaje técnico y es reproducible en cualquier máquina.

### Tasa de eventos

1.800 ev/h = 30 ev/s. Con 6 drones simulados sería ~5 ev/s/dron. La demo usa un solo simulador a 30 ev/s para concentrar la actividad y que el dashboard se vea vivo.

## Costos AWS estimados (24h de demo)

| Recurso | Uso | Costo aprox. |
|---|---|---|
| IoT Core | ~150k mensajes | $0.18 |
| Lambda ingest | ~150k invocaciones × 100ms × 512MB | $0.04 |
| Lambda router | ~50 invocaciones × 30s × 1GB | $0.025 |
| DynamoDB on-demand | <1M operaciones, <1GB | $0.50 |
| S3 | <100MB | $0.001 |
| CloudWatch Logs | ~1GB | $0.50 |
| **Total 24h** | | **< $1.50 USD** |

## Limpieza

```bash
./scripts/teardown.sh
```

Borra el stack, vacía el bucket S3, borra Things y certificados.
