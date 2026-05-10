# Guion de la Demo DroneWaste

## Antes de empezar (T - 10 min)

Ten tres terminales abiertas, todas en `dronewaste-demo/` con el venv activado:

| Terminal | Comando | Para mostrar |
|---|---|---|
| **A** | `streamlit run dashboard/app.py` | Dashboard en pantalla completa |
| **B** | `python simulator/drone_sim.py ...` | Eventos saliendo del dron |
| **C** | (libre) | Para invocar router manual / tail logs |

Carga datos previamente con `python scripts/seed_history.py` para que el dashboard se vea poblado al arrancar.

Abre tres pestañas en navegador adicional:
1. AWS IoT Core console → Test client (ya suscrito a `dronewaste/+/observations`)
2. AWS Lambda console → función `dronewaste-demo-ingest` → CloudWatch Logs
3. AWS DynamoDB console → tabla `dronewaste-demo-state` (en pestaña "Explore items")

---

## Acto 1 — El problema (3 min)

**Mostrar slide del paper con la Tabla 2** (indicadores Bogotá: 6.500 ton/día, 900 vehículos, $320M, 4.500 desbordamientos/mes).

> *"Bogotá pierde más de 100 millones de dólares al año por rutear camiones a contenedores que no necesitan recolección, mientras 4.500 contenedores se desbordan cada mes generando un riesgo sanitario evitable. La causa raíz es la misma: nadie sabe el estado real de los contenedores."*

Punto clave: las soluciones existentes (Bigbelly, Enevo) requieren equipar cada contenedor con sensores → 4-6 millones USD para Bogotá.

---

## Acto 2 — La arquitectura (4 min)

**Mostrar Figura 1 del paper** y explicar las 4 capas:

1. Drones de bajo costo con visión embebida (MobileNetV3 INT8)
2. AWS IoT Core como punto de entrada con MQTT + X.509
3. Procesamiento serverless (Lambda → DynamoDB + S3)
4. Optimización D-VRP con OR-Tools y dashboard de operación

> *"La hipótesis del paper es que un solo dron monitorea 200-400 contenedores por hora de vuelo. Para 50.000 contenedores en Bogotá necesitamos ~120 drones a $1.800 cada uno: 216 mil USD vs 4-6 millones de los sensores fijos. Y eso es lo que vamos a ver funcionando ahora mismo."*

---

## Acto 3 — Demo en vivo (10 min)

### Paso 3.1 — Drone publicando observaciones

En **Terminal B**, lanza:

```bash
python simulator/drone_sim.py \
  --endpoint <TU-ENDPOINT>-ats.iot.us-east-1.amazonaws.com \
  --cert simulator/certs/dw-drone-01.cert.pem \
  --key simulator/certs/dw-drone-01.private.key \
  --root-ca simulator/certs/AmazonRootCA1.pem \
  --thing-name dw-drone-01 \
  --rate 30 --duration 1800
```

Muestra los logs subiendo: `Publicados 50, 100, 150 ...` a ~30 ev/s = 1.800 ev/h.

Cambia a la consola IoT Core con el Test Client suscrito → mensajes JSON entrando en vivo.

> *"Cada mensaje es: container_id, lat/lon, estado (0-4), latencia de inferencia simulada en 90ms (la del paper). En producción esto sale del modelo MobileNetV3 cuantizado a INT8 corriendo en una Raspberry Pi acoplada al dron."*

### Paso 3.2 — Ingesta llegando a DynamoDB

Cambia a la consola de DynamoDB → tabla `state` → "Run scan" → muestra que `last_seen` está actualizándose en vivo.

> *"La función Lambda dronewaste-ingest validó el payload, actualizó el estado del contenedor en DynamoDB, archivó el evento en S3 particionado por hora, y todo en menos de 200 ms — la métrica de la Tabla 5 del paper."*

Abre CloudWatch Logs en el navegador y muestra: `ingest done | processed=1 errors=0 latency=87ms`.

### Paso 3.3 — Dashboard

Cambia al **dashboard Streamlit** (ya abierto). Muestra:
- Mapa con los 2.000 contenedores codificados por color
- KPIs: contenedores críticos, desbordados
- Distribución de estados

> *"Verde son contenedores con poco residuo, naranja están casi llenos, rojo están desbordados. Todo viene de DynamoDB en tiempo real, refresco cada 10 segundos."*

### Paso 3.4 — El momento clave: reoptimización dinámica

**Esto es el clímax.** Pulsa el botón **"Recalcular rutas ahora"** en la barra lateral.

> *"Acabo de invocar la Lambda dronewaste-router. Ahora mismo está corriendo OR-Tools, resolviendo un D-VRP con todos los contenedores en estado Alto y Desbordado, con capacidad de los camiones, depot en el patio, time limit de 30 segundos."*

Cuando termine (~5-30s), las **rutas aparecen dibujadas sobre el mapa** con un color por vehículo.

Cambia a la pestaña "🚛 Rutas" y muestra:
- Vehículos usados, contenedores visitados, distancia total
- Detalle de paradas por vehículo

> *"En el ruteo estático actual, los 900 camiones de Bogotá hacen 38.000 km/día. Con esta lógica el paper proyecta una reducción del 34%: 12.900 km menos cada día, 24.000 toneladas de CO2 menos al año, equivalente a sacar 5.200 carros de circulación."*

### Paso 3.5 — Sub-narrativa: gatillo automático por desbordamiento

> *"Lo que acabo de hacer manualmente, el sistema lo hace automáticamente cuando detecta un desbordamiento."*

Si el simulador ya detectó algún estado=4, los logs de la Lambda de ingest mostrarán:
```
Reruteo disparado para CHAP-XXXX
```

Muestra el log en CloudWatch para reforzar este punto.

---

## Acto 4 — Cierre (3 min)

Vuelve a la slide con los **resultados proyectados** (Tabla 6):

| Indicador | Reducción |
|---|---|
| Km flota/día | −34% |
| CO2/año | −28% |
| Desbordamientos/mes | −89% |
| Costo operativo | −34% |

> *"Con un TCO de 468 mil dólares a 5 años contra un ahorro proyectado de 110 millones por año, el payback es menor a dos días. Eso es el resultado de un cambio arquitectural: en lugar de equipar cada contenedor con un sensor, mover el sensor (el dron) entre contenedores."*

Cierra con las líneas de trabajo futuro de la sección 10.2 (gemelos digitales, vehículos eléctricos, ciudades intermedias).

---

## Plan B — Si algo falla en vivo

- **No hay conexión AWS**: ten un video MP4 grabado del flujo completo (graba el día anterior con `kazam` o equivalente).
- **El simulador no conecta**: muestra el dashboard con los datos del `seed_history.py` (estáticos) y el plan de rutas pre-generado.
- **El solver tarda más de 30s**: bajaste `--solver-time-limit` o tienes muchos contenedores. Reduce el filtro a estado >= 4 únicamente.
- **Streamlit muestra "No hay observaciones"**: la región de boto3 no coincide. Exporta `AWS_REGION=us-east-1` en el shell de Streamlit antes de lanzarlo.

---

## Tiempos estimados

| Acto | Duración |
|---|---|
| 1. Problema | 3 min |
| 2. Arquitectura | 4 min |
| 3. Demo en vivo | 10 min |
| 4. Cierre | 3 min |
| Q&A | 5-10 min |
| **Total** | **25-30 min** |
