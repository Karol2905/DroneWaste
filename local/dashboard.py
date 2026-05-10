"""
Dashboard local de DroneWaste — lee SQLite en lugar de DynamoDB.

Mismo look-and-feel del dashboard de la versión AWS, pero sin
ninguna dependencia de boto3 ni AWS.

Uso:
    streamlit run local/dashboard.py
"""
import json
import sys
import time
from pathlib import Path

import folium
import pandas as pd
import streamlit as st
from folium.plugins import MarkerCluster
from streamlit_folium import st_folium

# Permitir imports relativos
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from local.db import get_default as get_default_db  # noqa: E402
from local.run import run_router  # noqa: E402

STATE_COLORS = {0: "#9CA3AF", 1: "#10B981", 2: "#FBBF24", 3: "#F97316", 4: "#DC2626"}
STATE_LABELS = {0: "Vacío", 1: "Bajo", 2: "Medio", 3: "Alto", 4: "Desbordado"}

st.set_page_config(
    page_title="DroneWaste — Demo Local",
    page_icon="🚁",
    layout="wide",
)

db = get_default_db()


@st.cache_data(ttl=5)
def load_states():
    items = db.get_all_states()
    if not items:
        return pd.DataFrame(columns=["container_id", "lat", "lon", "state", "last_seen"])
    return pd.DataFrame(items)


@st.cache_data(ttl=5)
def load_latest_route():
    return db.get_latest_route()


# ===== UI =====
st.title("🚁 DroneWaste — Modo Local")
st.caption("Demo MVP · Localidad de Chapinero, Bogotá · TDSE ECI 2026 · Backend: SQLite + Mosquitto")

with st.sidebar:
    st.header("Controles")
    auto_refresh = st.checkbox("Auto-refresh (60s)", value=True)
    if st.button("🔄 Recalcular rutas ahora", type="primary"):
        with st.spinner("Resolviendo D-VRP..."):
            try:
                plan = run_router("manual_dashboard")
                if plan:
                    st.success(f"Plan {plan['route_id']} generado · {plan['vehicles_used']} vehículos · "
                               f"{plan['total_distance_m']/1000:.1f} km")
                else:
                    st.warning("No hay candidatos (estado >= 3) para rutear todavía")
                st.cache_data.clear()
            except Exception as e:
                st.error(f"Error: {e}")
    st.divider()

    st.markdown("### Leyenda de estados")
    for s, label in STATE_LABELS.items():
        st.markdown(
            f"<span style='display:inline-block;width:14px;height:14px;"
            f"background:{STATE_COLORS[s]};border-radius:50%;"
            f"margin-right:8px;vertical-align:middle'></span> "
            f"<b>{s}</b> — {label}",
            unsafe_allow_html=True,
        )
    st.divider()
    st.caption(f"DB: `{db.path}`")
    st.caption(f"Eventos totales: {db.count_events()}")

df = load_states()
plan = load_latest_route()

if df.empty:
    st.warning(
        "No hay observaciones en la base. Asegúrate de tener corriendo:\n\n"
        "1. `docker compose -f local/docker-compose.yml up -d`\n"
        "2. `python local/run.py`\n"
        "3. `python simulator/drone_sim_local.py`\n\n"
        "O ejecuta `python local/seed.py` para datos pre-cargados."
    )
    st.stop()

# ===== KPIs =====
total = len(df)
critical = int((df["state"] >= 3).sum())
overflow = int((df["state"] == 4).sum())

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Contenedores", f"{total:,}")
c2.metric("Críticos (≥3)", critical, delta=f"{critical/total*100:.1f}%")
c3.metric("Desbordados", overflow)
if plan:
    c4.metric("Plan vigente", f"{plan['vehicles_used']} veh.",
              delta=f"{plan['total_distance_m']/1000:.1f} km")
else:
    c4.metric("Plan vigente", "—")
c5.metric("Reducción proy.", "34%", delta="paper §9.1", delta_color="off")

# ===== Tabs =====
tab_map, tab_routes, tab_analytics = st.tabs(["🗺️ Mapa", "🚛 Rutas", "📊 Analítica"])

with tab_map:
    st.subheader("Estado de contenedores")
    fmap = folium.Map(location=[df["lat"].mean(), df["lon"].mean()],
                       zoom_start=14, tiles="cartodbpositron")
    cluster = MarkerCluster(disable_clustering_at_zoom=15).add_to(fmap)

    for _, row in df.iterrows():
        state = int(row["state"])
        color = STATE_COLORS.get(state, "#000")
        folium.CircleMarker(
            location=[row["lat"], row["lon"]],
            radius=5 if state < 3 else 7,
            color=color, fill=True, fillColor=color, fillOpacity=0.85,
            popup=folium.Popup(
                f"<b>{row['container_id']}</b><br>"
                f"Estado: {state} ({STATE_LABELS[state]})<br>"
                f"Última obs: {row.get('last_seen', 'N/A')}<br>"
                f"Confianza: {float(row.get('confidence', 0)):.2f}",
                max_width=250,
            ),
        ).add_to(cluster)

    if plan and plan.get("routes"):
        ROUTE_COLORS = ["#1F77B4", "#FF7F0E", "#2CA02C", "#D62728",
                         "#9467BD", "#8C564B", "#E377C2", "#17BECF"]
        for i, route in enumerate(plan["routes"]):
            coords = [[s["lat"], s["lon"]] for s in route["stops"]]
            folium.PolyLine(
                coords, color=ROUTE_COLORS[i % len(ROUTE_COLORS)],
                weight=4, opacity=0.7,
                tooltip=f"Vehículo {route['vehicle_id']} — "
                        f"{route['distance_m']/1000:.1f} km, {route['load_l']} L",
            ).add_to(fmap)

    st_folium(fmap, width=None, height=600, returned_objects=[])

with tab_routes:
    if not plan:
        st.info("No hay plan todavía. Pulsa 'Recalcular rutas ahora' en la barra lateral.")
    else:
        st.subheader(f"Plan {plan['route_id']}")
        st.caption(f"Generado: {plan['created_at']} · Trigger: `{plan.get('trigger','?')}` · "
                   f"Tiempo solver: {plan.get('solve_seconds','?')}s")
        rc1, rc2, rc3, rc4 = st.columns(4)
        rc1.metric("Vehículos", plan["vehicles_used"])
        rc2.metric("Contenedores", plan["containers_visited"])
        rc3.metric("Distancia", f"{plan['total_distance_m']/1000:.1f} km")
        rc4.metric("Carga", f"{plan['total_load_l']:,} L")

        for route in plan["routes"]:
            with st.expander(
                f"Vehículo {route['vehicle_id']} — "
                f"{len(route['stops'])-2} paradas · "
                f"{route['distance_m']/1000:.2f} km · "
                f"{route['load_l']} L"
            ):
                st.dataframe(pd.DataFrame(route["stops"]),
                              use_container_width=True, hide_index=True)

with tab_analytics:
    st.subheader("Distribución de estados")
    state_counts = df["state"].value_counts().sort_index()
    chart_data = pd.DataFrame({
        "Estado": [STATE_LABELS.get(int(s), str(s)) for s in state_counts.index],
        "Cantidad": state_counts.values,
    })
    st.bar_chart(chart_data, x="Estado", y="Cantidad", height=320)

    if "updates" in df.columns:
        st.subheader("Top 20 contenedores con más actualizaciones")
        st.dataframe(df.nlargest(20, "updates")[["container_id", "state", "updates", "last_seen"]],
                      use_container_width=True, hide_index=True)

    st.subheader("Datos crudos (primeras 100 filas)")
    st.dataframe(df.head(100), use_container_width=True, hide_index=True)

if auto_refresh:
    time.sleep(60)
    st.rerun()
