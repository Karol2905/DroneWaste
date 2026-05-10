# Modo Local — Quickstart

Versión 100% local de DroneWaste. Cero AWS, cero costos, todo corre en tu máquina.

## Arquitectura

```
┌─────────────────────┐     MQTT      ┌──────────────┐
│ drone_sim_local.py  │ ────────────► │  Mosquitto   │
│ (Terminal 1)        │               │  localhost   │
└─────────────────────┘               └──────┬───────┘
                                             │ subscribe
                                             ▼
                                      ┌──────────────┐
                                      │   run.py     │
                                      │ (Terminal 2) │
                                      │              │
                                      │ ┌──ingest──┐ │  upsert + insert
                                      │ │  worker  │ │ ───────────┐
                                      │ └────┬─────┘ │            │
                                      │      │ trigger             ▼
                                      │ ┌────▼─────┐ │      ┌──────────┐
                                      │ │  router  │ │ ──► │ SQLite   │
                                      │ │  worker  │ │      │ local    │
                                      │ │ OR-Tools │ │      └─────▲────┘
                                      │ └──────────┘ │            │
                                      └──────────────┘            │
                                                                  │ read
                                                          ┌───────┴──────┐
                                                          │ dashboard.py │
                                                          │ (Terminal 3) │
                                                          │  Streamlit   │
                                                          └──────────────┘
```

| Componente AWS | Reemplazo local |
|---|---|
| AWS IoT Core | Mosquitto (Docker o nativo) |
| Lambda dronewaste-ingest | Hilo `ingest_worker` en `local/run.py` |
| Lambda dronewaste-router | Hilo `router_worker` en `local/run.py` |
| DynamoDB tabla state | Tabla `container_state` en SQLite |
| DynamoDB tabla routes | Tabla `routes` en SQLite |
| S3 events bucket | Tabla `events` en SQLite |
| QuickSight | Streamlit (`local/dashboard.py`) |

## Prerrequisitos

- Python 3.11+
- Docker (para Mosquitto), o Mosquitto nativo (`brew install mosquitto` / `sudo apt install mosquitto`)

> **Sin Docker ni Mosquitto**: salta a la sección [Sin broker MQTT](#sin-broker-mqtt) más abajo.

## Quickstart (5 min)

### 1. Instalar dependencias

```bash
cd dronewaste-demo
python -m venv .venv
source .venv/bin/activate         # Linux/macOS
# .venv\Scripts\activate           # Windows PowerShell
pip install -r local/requirements.txt
```

### 2. Generar contenedores de Chapinero (si no lo hiciste antes)

```bash
python simulator/generate_containers.py
```

### 3. Lanzar Mosquitto

**Con Docker (recomendado):**
```bash
docker compose -f local/docker-compose.yml up -d
docker logs dronewaste-mosquitto -f &     # opcional, para ver logs
```

**Con Mosquitto nativo (alternativa):**
```bash
# macOS
brew services start mosquitto
# Linux
sudo systemctl start mosquitto
# O en foreground para ver logs:
mosquitto -p 1883 -v
```

Verifica que escuche: `nc -zv localhost 1883` debe responder `succeeded`.

### 4. Pre-cargar estado para el dashboard (opcional)

```bash
python local/seed.py
```

Inserta los 2.000 contenedores con un estado inicial realista para que el dashboard arranque poblado.

### 5. Lanzar el orchestrator (Terminal 2)

```bash
python local/run.py
```

Verás:
```
DB lista en .../local/dronewaste.sqlite
============================================================
DroneWaste local arrancado
  MQTT broker:  localhost:1883
  Topic:        dronewaste/+/observations
  SQLite:       .../local/dronewaste.sqlite
============================================================
[ingest] arrancando, conectando a localhost:1883
[ingest] conectado rc=0, suscribiendo a dronewaste/+/observations
[router] arrancando
```

### 6. Lanzar el simulador (Terminal 1)

```bash
python simulator/drone_sim_local.py --rate 30 --duration 1800
```

Verás:
```
Cargados 2000 contenedores
Conectando a localhost:1883 ...
Conectado al broker (rc=0)
Iniciando simulación: rate=30 ev/s, duration=1800s
Publicados 50 eventos (29.4 ev/s, 105840 ev/h)
...
```

Y en la **Terminal 2** del orchestrator empezarás a ver:
```
Overflow detectado en CHAP-01815 — reruteo encolado
[router] coalescidos 11 triggers extra (debounce)
[router] overflow — candidatos=27
[router] OK plan-20260509-234509-... · vehículos=1 · contenedores=27 · 18.5km · 3.00s
[stats] received=347 valid=347 errors=0 overflows=22 events_db=347
```

### 7. Lanzar el dashboard (Terminal 3)

```bash
streamlit run local/dashboard.py
```

Abre `http://localhost:8501`. Verás:
- **🗺️ Mapa**: 2.000 contenedores en Chapinero, codificados por color según estado
- **🚛 Rutas**: el plan optimizado vigente (con detalles por vehículo)
- **📊 Analítica**: distribución de estados, top contenedores actualizados
- **Sidebar → Recalcular rutas ahora**: dispara el solver manualmente

## Variables de entorno

Puedes ajustar el comportamiento sin tocar código:

| Variable | Default | Para qué |
|---|---|---|
| `MQTT_HOST` | localhost | Host del broker MQTT |
| `MQTT_PORT` | 1883 | Puerto MQTT |
| `DRONEWASTE_DB_PATH` | local/dronewaste.sqlite | Ruta de la SQLite |
| `LOG_LEVEL` | INFO | DEBUG / INFO / WARNING |
| `SOLVER_TIME_LIMIT_S` | 30 | Tiempo máx del solver D-VRP (paper sec. 3.2 obj. 3) |
| `NUM_VEHICLES` | 12 | Vehículos disponibles para el ruteo |
| `VEHICLE_CAPACITY_L` | 12000 | Capacidad por vehículo en litros |
| `DEPOT_LAT` / `DEPOT_LON` | 4.6720 / -74.0660 | Patio de la flota |

El simulador acepta además `--accel` (default 60): factor de aceleración temporal.
- `--accel 60`: 1 segundo real = 1 minuto simulado (recomendado para demo de 30 min)
- `--accel 120`: x2 más rápido (útil para pruebas)
- `--accel 1`: tiempo real (los contenedores apenas cambian)

Ejemplo: para correr con un solver más rápido y menos vehículos:
```bash
SOLVER_TIME_LIMIT_S=3 NUM_VEHICLES=4 python local/run.py
```

## Sin broker MQTT

Si no tienes Docker ni Mosquitto, instala Mosquitto nativo es trivial:

```bash
# macOS
brew install mosquitto && brew services start mosquitto

# Ubuntu/Debian
sudo apt install -y mosquitto

# Windows: descarga el instalador de https://mosquitto.org/download/
```

Mosquitto pesa ~3 MB y es la implementación de referencia de MQTT. No tiene dependencias.

## Troubleshooting

### "Connection refused" al conectar el simulador
Mosquitto no está corriendo. Verifica con `nc -zv localhost 1883` o `docker ps | grep mosquitto`.

### El dashboard dice "No hay observaciones"
- Confirma que `local/run.py` está corriendo y conectado (debe haber logs `[ingest] conectado`).
- Confirma que el simulador está publicando (debe ver `Publicados N eventos`).
- Comprueba la BD: `python -c "from local.db import get_default; print(get_default().count_events())"` debe ser > 0.
- El path de la SQLite debe ser el mismo entre `run.py` y `dashboard.py`. Por defecto ambos usan `local/dronewaste.sqlite`.

### El solver tarda mucho
Reduce `SOLVER_TIME_LIMIT_S=3` y/o filtra solo `state >= 4` (modifica `db.get_critical_candidates(min_state=4)` en `run.py`).

### Los logs muestran "[ingest] sin broker (Connection refused)"
Mosquitto no está escuchando en el puerto. Reinícialo: `docker compose -f local/docker-compose.yml restart`.

## Migrar a AWS cuando quieras

Cuando estés listo para llevarlo a la nube:

1. La lógica de negocio (`solve_vrp`, validaciones) ya está duplicada exacta entre `local/run.py` y las Lambdas. Si refactorizas a `core/`, ambos modos comparten el mismo código.
2. El payload MQTT es idéntico. Solo cambia el cliente: `paho.mqtt` (local) → `awsiotsdk` (AWS) con X.509.
3. La capa de datos: `local/db.py` (SQLite) → `boto3.dynamodb` (en las Lambdas).
4. Despliega con `cd infra && ./deploy.sh` (ver `docs/DEPLOYMENT.md`).

## Limpieza

```bash
# Detener procesos
# Ctrl+C en las 3 terminales

# Detener Mosquitto
docker compose -f local/docker-compose.yml down
# o: brew services stop mosquitto / sudo systemctl stop mosquitto

# Borrar datos locales
rm -f local/dronewaste.sqlite local/dronewaste.sqlite-*
```
