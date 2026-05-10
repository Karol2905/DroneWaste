"""
Simulador de dron DroneWaste.

Reemplaza al dron físico DJI + Raspberry Pi:
- Itera sobre los contenedores del GeoJSON
- Simula el "vuelo": evolución del nivel de llenado en el tiempo
- Publica eventos MQTT a AWS IoT Core con autenticación X.509
- Inyecta variabilidad realista del paper (sección 7.3):
    * Ráfagas de ~300 eventos en 20s (zonas densas)
    * Silencios de hasta 90s (sin cobertura 4G)
    * Frecuencia de desbordamiento calibrada

Uso:
    python simulator/drone_sim.py \
        --endpoint xxx-ats.iot.us-east-1.amazonaws.com \
        --cert simulator/certs/dw-drone-01.cert.pem \
        --key simulator/certs/dw-drone-01.private.key \
        --root-ca simulator/certs/AmazonRootCA1.pem \
        --thing-name dw-drone-01 \
        --containers data/chapinero_containers.geojson \
        --rate 30 \
        --duration 3600
"""

import argparse
import json
import logging
import random
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from awscrt import io, mqtt
from awsiot import mqtt_connection_builder

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("drone_sim")

# Estados según Cuadro 3 del paper
STATES = {
    0: "VACIO",
    1: "BAJO",
    2: "MEDIO",
    3: "ALTO",
    4: "DESBORDADO",
}

# Probabilidad inicial de cada estado al arrancar la simulación
INITIAL_DIST = [0.30, 0.25, 0.20, 0.15, 0.10]


class ContainerSim:
    """Modelo simple de evolución de llenado por contenedor."""

    def __init__(self, props: dict):
        self.id = props["container_id"]
        self.lat = props["lat"]
        self.lon = props["lon"]
        self.capacity_l = props.get("capacity_l", 240)
        self.high_demand = props.get("high_demand", False)
        # Estado inicial muestreado de la distribución
        self.state = random.choices(range(5), weights=INITIAL_DIST)[0]
        # Tasa de llenado por hora simulada (0–1 de capacidad)
        base_rate = 0.06  # 6% por hora
        self.fill_rate_per_hr = base_rate * (1.7 if self.high_demand else 1.0) * random.uniform(0.6, 1.4)
        # Tracking de progreso fraccionario dentro del estado
        self.fill_fraction = self.state / 4.0

    def advance(self, dt_seconds: float, accel: float = 60.0):
        """
        Avanza el modelo de llenado.

        Args:
            dt_seconds: tiempo real transcurrido desde la última llamada
            accel: factor de aceleración temporal (60 = 1s real = 1 min simulado).
                   Para una demo de 30 min, usa 60 para ver llenados realistas.
        """
        sim_minutes = dt_seconds * accel / 60.0  # convierte a "minutos simulados"
        self.fill_fraction = min(1.0, self.fill_fraction + (self.fill_rate_per_hr / 60.0) * sim_minutes)
        # Mapeo a estado discreto
        self.state = min(4, int(self.fill_fraction * 5))

    def reset(self):
        """Después de recolectar, vuelve a vacío."""
        self.state = 0
        self.fill_fraction = 0.0


class DroneSimulator:
    def __init__(self, args):
        self.args = args
        self.thing_name = args.thing_name
        self.containers: list[ContainerSim] = []
        self.connected = False
        self.published = 0
        self.failed = 0
        self.start_ts = time.time()
        self.last_advance = self.start_ts
        self._stopping = False

    def load_containers(self):
        with open(self.args.containers) as f:
            fc = json.load(f)

        for feat in fc["features"]:
            props = feat["properties"]
            if props.get("is_depot"):
                continue
            lon, lat = feat["geometry"]["coordinates"]
            props_full = {**props, "lat": lat, "lon": lon}
            self.containers.append(ContainerSim(props_full))

        log.info("Cargados %d contenedores", len(self.containers))

    def connect_mqtt(self):
        event_loop_group = io.EventLoopGroup(1)
        host_resolver = io.DefaultHostResolver(event_loop_group)
        client_bootstrap = io.ClientBootstrap(event_loop_group, host_resolver)

        self.mqtt_conn = mqtt_connection_builder.mtls_from_path(
            endpoint=self.args.endpoint,
            cert_filepath=self.args.cert,
            pri_key_filepath=self.args.key,
            ca_filepath=self.args.root_ca,
            client_bootstrap=client_bootstrap,
            client_id=self.thing_name,
            keep_alive_secs=30,
            on_connection_interrupted=lambda *a, **k: log.warning("Conexión interrumpida"),
            on_connection_resumed=lambda *a, **k: log.info("Conexión reanudada"),
        )

        log.info("Conectando a %s ...", self.args.endpoint)
        self.mqtt_conn.connect().result(timeout=15)
        self.connected = True
        log.info("Conectado como %s", self.thing_name)

    def publish_observation(self, container: ContainerSim, simulate_inference: bool = True):
        """Publica una observación al tópico dronewaste/{drone}/observations."""
        # Simulación de la latencia de inferencia del modelo cuantizado
        confidence = round(random.uniform(0.85, 0.98), 3)
        # Tasa de error de clasificación calibrada con paper sec. 7.2 (precisión 91%)
        observed_state = container.state
        if random.random() < 0.09:
            # Confunde con estado adyacente
            observed_state = max(0, min(4, container.state + random.choice([-1, 1])))

        payload = {
            "schema_version": "1.0",
            "drone_id": self.thing_name,
            "container_id": container.id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "lat": round(container.lat, 6),
            "lon": round(container.lon, 6),
            "state": observed_state,
            "state_label": STATES[observed_state],
            "confidence": confidence,
            "inference_latency_ms": round(random.uniform(80, 145), 1),
            "battery_pct": round(max(20.0, 100 - (time.time() - self.start_ts) / 60), 1),
        }

        topic = f"dronewaste/{self.thing_name}/observations"
        try:
            self.mqtt_conn.publish(
                topic=topic,
                payload=json.dumps(payload),
                qos=mqtt.QoS.AT_LEAST_ONCE,
            )
            self.published += 1
            if self.published % 50 == 0:
                rate = self.published / max(1, time.time() - self.start_ts)
                log.info("Publicados %d eventos (%.1f ev/s, %.0f ev/h)",
                         self.published, rate, rate * 3600)
        except Exception as e:
            self.failed += 1
            log.error("Error publicando %s: %s", container.id, e)

    def run(self):
        """Loop principal con patrones de tráfico realistas."""
        log.info("Iniciando simulación: rate=%d ev/s objetivo, duration=%ds",
                 self.args.rate, self.args.duration)

        end_ts = self.start_ts + self.args.duration
        next_burst_ts = self.start_ts + random.uniform(60, 180)
        next_silence_ts = self.start_ts + random.uniform(120, 300)
        in_silence_until = 0.0

        while time.time() < end_ts and not self._stopping:
            now = time.time()

            # Avanzar el modelo de llenado de todos los contenedores
            self._advance_fill_model(now)

            # Modo silencio (zona sin cobertura)
            if now < in_silence_until:
                time.sleep(0.5)
                continue

            # Programar siguiente silencio
            if now > next_silence_ts:
                duration = random.uniform(30, 90)
                in_silence_until = now + duration
                next_silence_ts = now + random.uniform(300, 600)
                log.info("Entrando en silencio por %.0fs (sin cobertura simulada)", duration)
                continue

            # Modo ráfaga (zona densa)
            in_burst = now > next_burst_ts and (now - next_burst_ts) < 20
            if now > next_burst_ts + 20:
                next_burst_ts = now + random.uniform(180, 360)

            current_rate = self.args.rate * (5 if in_burst else 1)

            # Seleccionar contenedor (preferir alta demanda)
            container = self._select_container()
            self.publish_observation(container)

            # Sleep
            time.sleep(1.0 / current_rate)

        self._summary()

    def _advance_fill_model(self, now):
        dt = now - self.last_advance
        if dt < 1.0:
            return
        for c in self.containers:
            c.advance(dt, accel=self.args.accel)
        self.last_advance = now

    def _select_container(self) -> ContainerSim:
        if random.random() < 0.65:
            high = [c for c in self.containers if c.high_demand]
            if high:
                return random.choice(high)
        return random.choice(self.containers)

    def _summary(self):
        elapsed = time.time() - self.start_ts
        log.info("=" * 60)
        log.info("Simulación finalizada")
        log.info("  Tiempo:        %.0fs", elapsed)
        log.info("  Publicados:    %d", self.published)
        log.info("  Fallidos:      %d", self.failed)
        log.info("  Tasa real:     %.1f ev/s = %.0f ev/h",
                 self.published / max(1, elapsed),
                 self.published / max(1, elapsed) * 3600)
        # Distribución de estados final
        from collections import Counter
        dist = Counter(c.state for c in self.containers)
        log.info("  Estados finales: %s", dict(sorted(dist.items())))

    def stop(self, *_):
        log.info("Señal de parada recibida")
        self._stopping = True

    def disconnect(self):
        if self.connected:
            log.info("Desconectando MQTT...")
            self.mqtt_conn.disconnect().result(timeout=10)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--endpoint", required=True, help="IoT ATS endpoint")
    p.add_argument("--cert", required=True)
    p.add_argument("--key", required=True)
    p.add_argument("--root-ca", required=True)
    p.add_argument("--thing-name", default="dw-drone-01")
    p.add_argument("--containers", default="data/chapinero_containers.geojson")
    p.add_argument("--rate", type=int, default=30,
                   help="Eventos por segundo objetivo en régimen normal (30 = 1.800/h)")
    p.add_argument("--duration", type=int, default=3600,
                   help="Duración en segundos")
    p.add_argument("--accel", type=float, default=60.0,
                   help="Factor de aceleración del modelo de llenado (60 = 1s real ~ 1 min simulado)")
    args = p.parse_args()

    if not Path(args.containers).exists():
        log.error("Contenedores no encontrados: %s", args.containers)
        log.error("Ejecuta primero: python simulator/generate_containers.py")
        sys.exit(1)

    sim = DroneSimulator(args)
    signal.signal(signal.SIGINT, sim.stop)
    signal.signal(signal.SIGTERM, sim.stop)

    sim.load_containers()
    sim.connect_mqtt()
    try:
        sim.run()
    finally:
        sim.disconnect()


if __name__ == "__main__":
    main()
