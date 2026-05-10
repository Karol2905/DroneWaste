# DroneWaste — Demo MVP

Demo end-to-end del paper *DroneWaste: Sistema de Monitoreo Inteligente de Residuos Urbanos mediante Drones Autónomos y Optimización Dinámica de Rutas* (TDSE, ECI 2026).

## Dos modos de ejecución

### 🏠 Modo local (recomendado para empezar)

Sin AWS, sin costos. Todo corre en tu máquina con Mosquitto + SQLite + Streamlit.

→ **Ver `docs/LOCAL.md`**. Quickstart de 5 minutos.

### ☁️ Modo AWS (despliegue completo del paper)

IoT Core + Lambdas + DynamoDB + S3 con SAM. Para cuando quieras mostrar la arquitectura cloud completa.

→ **Ver `docs/DEPLOYMENT.md`**. Toma ~30-45 min la primera vez.

Ambos modos comparten:
- El mismo simulador del dron (cambia `drone_sim.py` ↔ `drone_sim_local.py`)
- La misma lógica de validación, persistencia y D-VRP con OR-Tools
- El mismo dashboard Streamlit (cambia el backend con env var)

## Arquitectura desplegada

```
┌─────────────────┐     MQTT/X.509     ┌──────────────┐
│ Drone simulator │ ─────────────────► │ AWS IoT Core │
│   (Python)      │                    └──────┬───────┘
└─────────────────┘                           │
                                              ▼
                                       ┌──────────────┐
                                       │ Lambda       │
                                       │ dw-ingest    │──┬──► DynamoDB (estado)
                                       └──────┬───────┘  └──► S3 (eventos crudos)
                                              │
                              estado=4        │ async invoke
                                              ▼
                                       ┌──────────────┐
                                       │ Lambda       │
                                       │ dw-router    │──► DynamoDB (rutas)
                                       │ (OR-Tools)   │
                                       └──────────────┘
                                              ▲
                                              │ lee
┌────────────────────────────────────┐        │
│ Dashboard Streamlit (local o EC2)  │ ───────┘
│ - mapa de contenedores             │
│ - rutas optimizadas                │
│ - KPIs en vivo                     │
└────────────────────────────────────┘
```

## Cronograma

### Día 1 (8h)

| Bloque | Tiempo | Tarea | Entregable |
|---|---|---|---|
| 1 | 1h | Cuenta AWS + AWS CLI + SAM CLI configurados | `aws sts get-caller-identity` responde |
| 2 | 1h | Generar GeoJSON de 2.000 contenedores en Chapinero | `data/chapinero_containers.geojson` |
| 3 | 1.5h | Desplegar stack SAM (IoT, Lambdas, DynamoDB, S3) | `sam deploy` exitoso |
| 4 | 1h | Provisionar Thing IoT + certificados X.509 | `simulator/certs/*.pem` generados |
| 5 | 2h | Simulador publicando 1.800 ev/h, viendo logs en CloudWatch | Eventos en DynamoDB |
| 6 | 1.5h | Validar Lambda de ingestión bajo carga y ajustar | Latencia p95 < 250ms |

### Día 2 (8h)

| Bloque | Tiempo | Tarea | Entregable |
|---|---|---|---|
| 7 | 2h | Lambda de ruteo con OR-Tools | Rutas optimizadas en DynamoDB |
| 8 | 2h | Dashboard Streamlit con mapa + rutas + KPIs | App corriendo en localhost |
| 9 | 1h | (Opcional) Fine-tuning rápido del modelo | `model/dronewaste_int8.tflite` |
| 10 | 1.5h | Datos pre-cargados de "1 día completo" para gráficas | Métricas históricas en QuickSight/Streamlit |
| 11 | 1.5h | Ensayo + grabación video backup | Video MP4 del flujo completo |

## Pre-requisitos

- Cuenta AWS (cualquier región, recomendado `us-east-1`)
- AWS CLI v2 instalado y configurado (`aws configure`)
- AWS SAM CLI (`pip install aws-sam-cli`)
- Python 3.11
- Docker (para `sam build --use-container`)
- ~15 USD de presupuesto AWS para la demo (la mayor parte gratis con Free Tier)

## Quickstart

> **Primera vez desplegando?** Lee `docs/DEPLOYMENT.md` — cubre desde la cuenta AWS y permisos IAM hasta troubleshooting. La guía rápida aquí asume que ya tienes credenciales AWS configuradas.

```bash
# 1. Clona/descarga este proyecto y entra
cd dronewaste-demo

# 2. Crea entorno virtual e instala dependencias
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 3. Verifica prerrequisitos (AWS CLI, SAM, Docker, credenciales, permisos)
./scripts/preflight.sh

# 4. Genera datos sintéticos de Chapinero
python simulator/generate_containers.py

# 5. Despliega infraestructura AWS (~5-8 min la primera vez)
cd infra && ./deploy.sh && cd ..

# 6. Provisiona certificados del dron
python scripts/provision_drone.py --thing-name dw-drone-01

# 7. Pre-carga estado para que el dashboard se vea poblado al arrancar
python scripts/seed_history.py

# 8. Lanza el simulador (el comando exacto lo imprime el paso 6)
python simulator/drone_sim.py --endpoint ... --rate 30 --duration 1800

# 9. En otra terminal, lanza el dashboard
streamlit run dashboard/app.py
```

## Estructura del proyecto

```
dronewaste-demo/
├── README.md                  # Este archivo
├── requirements.txt           # Deps globales para desarrollo local
├── infra/
│   ├── template.yaml         # SAM template (toda la infra)
│   ├── deploy.sh             # Wrapper de despliegue
│   └── samconfig.toml        # Config de despliegue
├── simulator/
│   ├── drone_sim.py          # Simulador principal (publica MQTT)
│   ├── generate_containers.py # Genera 2k contenedores en Chapinero
│   └── certs/                # Certificados X.509 (gitignored)
├── lambdas/
│   ├── ingest/
│   │   ├── app.py            # Handler de ingestión
│   │   └── requirements.txt
│   └── router/
│       ├── app.py            # Solver D-VRP con OR-Tools
│       └── requirements.txt
├── model/
│   ├── train.py              # Fine-tuning MobileNetV3
│   ├── quantize_export.py    # Exportación TFLite INT8
│   └── benchmark.py          # Latencia en CPU
├── dashboard/
│   ├── app.py                # Streamlit dashboard
│   └── requirements.txt
├── scripts/
│   ├── provision_drone.py    # Crea Thing IoT + certs
│   ├── seed_history.py       # Pre-carga datos históricos
│   └── teardown.sh           # Borra todo
├── data/
│   └── chapinero_containers.geojson
└── docs/
    ├── ARCHITECTURE.md
    └── DEMO_SCRIPT.md         # Guion para presentar
```

## Costos AWS estimados (demo de 2 días)

| Servicio | Uso | Costo USD |
|---|---|---|
| IoT Core | ~50k mensajes | < 0.01 |
| Lambda | ~100k invocaciones | Free Tier |
| DynamoDB | On-demand, < 1 GB | < 0.50 |
| S3 | < 1 GB | < 0.05 |
| CloudWatch Logs | ~500 MB | < 0.50 |
| **Total estimado** | | **< 2 USD** |

## Limpieza al terminar

```bash
./scripts/teardown.sh
```
