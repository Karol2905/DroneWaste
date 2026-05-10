"""
Simulador del dron — versión local.

Variante de drone_sim.py que publica a un broker MQTT sin TLS ni X.509
(Mosquitto local en lugar de AWS IoT Core).

Uso típico:
    python simulator/drone_sim_local.py --rate 30 --duration 1800

Suposiciones:
- Mosquitto corriendo en localhost:1883 (ver local/docker-compose.yml)
- data/chapinero_containers.geojson existe (ver simulator/generate_containers.py)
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

import paho.mqtt.client as mqtt

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("drone_sim_local")

STATES = {0: "VACIO", 1: "BAJO", 2: "MEDIO", 3: "ALTO", 4: "DESBORDADO"}
INITIAL_DIST = [0.30, 0.25, 0.20, 0.15, 0.10]


class ContainerSim:
    def __init__(self, props: dict):
        self.id = props["container_id"]
        self.lat = props["lat"]
        self.lon = props["lon"]
        self.high_demand = props.get("high_demand", False)
        self.state = random.choices(range(5), weights=INITIAL_DIST)[0]
        base_rate = 0.06
        self.fill_rate_per_hr = base_rate * (1.7 if self.high_demand else 1.0) * random.uniform(0.6, 1.4)
        self.fill_fraction = self.state / 4.0

    def advance(self, dt_seconds: float, accel: float = 60.0):
        """
        Avanza el modelo de llenado.

        accel = 60 -> 1s real equivale a 1 minuto simulado, lo cual genera
        cambios de estado visibles en una demo de 30 min.
        """
        sim_minutes = dt_seconds * accel / 60.0
        self.fill_fraction = min(1.0, self.fill_fraction + (self.fill_rate_per_hr / 60.0) * sim_minutes)
        self.state = min(4, int(self.fill_fraction * 5))


class LocalDroneSimulator:
    def __init__(self, args):
        self.args = args
        self.containers: list[ContainerSim] = []
        self.published = 0
        self.failed = 0
        self.start_ts = time.time()
        self.last_advance = self.start_ts
        self._stop = False
        self.client: mqtt.Client | None = None

    def load_containers(self):
        with open(self.args.containers) as f:
            fc = json.load(f)
        for feat in fc["features"]:
            props = feat["properties"]
            if props.get("is_depot"):
                continue
            lon, lat = feat["geometry"]["coordinates"]
            self.containers.append(ContainerSim({**props, "lat": lat, "lon": lon}))
        log.info("Cargados %d contenedores", len(self.containers))

    def connect(self):
        self.client = mqtt.Client(client_id=self.args.thing_name, protocol=mqtt.MQTTv311)
        self.client.on_connect = lambda c, u, f, rc: log.info("Conectado al broker (rc=%s)", rc)
        self.client.on_disconnect = lambda c, u, rc: log.warning("Desconectado (rc=%s)", rc)
        log.info("Conectando a %s:%d ...", self.args.host, self.args.port)
        self.client.connect(self.args.host, self.args.port, keepalive=30)
        self.client.loop_start()

    def disconnect(self):
        if self.client:
            self.client.loop_stop()
            self.client.disconnect()

    def publish(self, container: ContainerSim):
        observed = container.state
        # Tasa de error 9% (paper sec. 7.2: precisión 91%)
        if random.random() < 0.09:
            observed = max(0, min(4, container.state + random.choice([-1, 1])))

        payload = {
            "schema_version": "1.0",
            "drone_id": self.args.thing_name,
            "container_id": container.id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "lat": round(container.lat, 6),
            "lon": round(container.lon, 6),
            "state": observed,
            "state_label": STATES[observed],
            "confidence": round(random.uniform(0.85, 0.98), 3),
            "inference_latency_ms": round(random.uniform(80, 145), 1),
            "battery_pct": round(max(20.0, 100 - (time.time() - self.start_ts) / 60), 1),
        }

        topic = f"dronewaste/{self.args.thing_name}/observations"
        info = self.client.publish(topic, json.dumps(payload), qos=1)
        if info.rc == mqtt.MQTT_ERR_SUCCESS:
            self.published += 1
            if self.published % 50 == 0:
                rate = self.published / max(1, time.time() - self.start_ts)
                log.info("Publicados %d eventos (%.1f ev/s, %.0f ev/h)",
                         self.published, rate, rate * 3600)
        else:
            self.failed += 1
            log.warning("Publish falló rc=%s para %s", info.rc, container.id)

    def run(self):
        log.info("Iniciando simulación: rate=%d ev/s, duration=%ds",
                 self.args.rate, self.args.duration)
        end_ts = self.start_ts + self.args.duration
        next_burst = self.start_ts + random.uniform(60, 180)
        next_silence = self.start_ts + random.uniform(120, 300)
        in_silence_until = 0.0

        while time.time() < end_ts and not self._stop:
            now = time.time()
            self._advance_fill(now)

            if now < in_silence_until:
                time.sleep(0.5); continue
            if now > next_silence:
                d = random.uniform(30, 90)
                in_silence_until = now + d
                next_silence = now + random.uniform(300, 600)
                log.info("Silencio por %.0fs (sin cobertura simulada)", d)
                continue

            in_burst = next_burst < now < next_burst + 20
            if now > next_burst + 20:
                next_burst = now + random.uniform(180, 360)
            current_rate = self.args.rate * (5 if in_burst else 1)

            container = self._pick_container()
            self.publish(container)
            time.sleep(1.0 / current_rate)

        self._summary()

    def _advance_fill(self, now):
        dt = now - self.last_advance
        if dt < 1.0: return
        for c in self.containers:
            c.advance(dt, accel=self.args.accel)
        self.last_advance = now

    def _pick_container(self) -> ContainerSim:
        if random.random() < 0.65:
            high = [c for c in self.containers if c.high_demand]
            if high:
                return random.choice(high)
        return random.choice(self.containers)

    def _summary(self):
        elapsed = time.time() - self.start_ts
        from collections import Counter
        dist = Counter(c.state for c in self.containers)
        log.info("=" * 60)
        log.info("Fin: %d publicados, %d fallidos, %.1f ev/s",
                 self.published, self.failed, self.published / max(1, elapsed))
        log.info("Estados finales: %s", dict(sorted(dist.items())))

    def stop(self, *_):
        log.info("Stop solicitado")
        self._stop = True


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="localhost", help="Mosquitto host")
    p.add_argument("--port", type=int, default=1883)
    p.add_argument("--thing-name", default="dw-drone-01")
    p.add_argument("--containers", default="data/chapinero_containers.geojson")
    p.add_argument("--rate", type=int, default=30, help="Eventos/segundo objetivo (30 = 1.800/h)")
    p.add_argument("--duration", type=int, default=1800)
    p.add_argument("--accel", type=float, default=60.0,
                   help="Factor de aceleración del modelo de llenado (60 = 1s real ~ 1 min simulado)")
    args = p.parse_args()

    if not Path(args.containers).exists():
        log.error("Falta %s — corre primero: python simulator/generate_containers.py", args.containers)
        sys.exit(1)

    sim = LocalDroneSimulator(args)
    signal.signal(signal.SIGINT, sim.stop)
    signal.signal(signal.SIGTERM, sim.stop)
    sim.load_containers()
    sim.connect()
    try:
        sim.run()
    finally:
        sim.disconnect()


if __name__ == "__main__":
    main()
