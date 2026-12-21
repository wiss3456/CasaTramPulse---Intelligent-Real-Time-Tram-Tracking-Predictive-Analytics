"""CasaTram AI — simulateur GPS déterministe, sans streaming ni IA.

Entrées (lecture seule) : data/gold/simulation_network/{direction_paths,projected_stops,simulation_readiness}.parquet
Sorties : data/simulated/{gps_positions,vehicle_trips,station_events}.parquet,
          data/simulated/incidents_ground_truth.csv, reports/simulation/simulation_report.md
Exécution depuis la racine : python src/simulation/run_simulation.py --line T2 --vehicles 2 --hours 3
"""
from __future__ import annotations

import argparse
import csv
import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd
from pyproj import Transformer
from shapely import from_wkt
from shapely.geometry import LineString
from shapely.ops import transform

ROOT = Path(__file__).resolve().parents[2]
NETWORK_DIR = ROOT / "data" / "gold" / "simulation_network"
OUTPUT_DIR = ROOT / "data" / "simulated"
REPORT_DIR = ROOT / "reports" / "simulation"
TO_METRIC = Transformer.from_crs("EPSG:4326", "EPSG:32629", always_xy=True).transform
TO_GPS = Transformer.from_crs("EPSG:32629", "EPSG:4326", always_xy=True).transform


@dataclass(frozen=True)
class Settings:
    dt_s: float = 1.0           # Pas de calcul interne (secondes)
    gps_every_s: int = 10       # Fréquence d'émission GPS
    vmax_kmh: float = 40.0      # Hypothèses synthétiques, non officielles
    acceleration_mps2: float = 0.8
    braking_mps2: float = 1.0
    dwell_s: int = 30           # Arrêt normal à chaque station
    headway_s: int = 300       # Intervalle entre départs successifs
    incident_duration_s: int = 90
    seed: int = 42

    def validate(self) -> None:
        if self.dt_s != 1.0:
            raise ValueError("Ce prototype requiert un pas interne de 1 seconde")
        if self.gps_every_s < 1 or self.headway_s < 1 or self.dwell_s < 0:
            raise ValueError("Intervalles/durée invalides")
        if min(self.vmax_kmh, self.acceleration_mps2, self.braking_mps2) <= 0:
            raise ValueError("Vitesses/accélérations doivent être positives")


def load_route(line: str, relation: str | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Charge uniquement une direction déclarée VALID dans la validation finale."""
    paths = pd.read_parquet(NETWORK_DIR / "direction_paths.parquet")
    stops = pd.read_parquet(NETWORK_DIR / "projected_stops.parquet")
    ready = pd.read_parquet(NETWORK_DIR / "simulation_readiness.parquet")
    allowed = ready[(ready["line_id"].astype(str) == line) & (ready["simulation_status"] == "VALID")]
    if relation is not None:
        allowed = allowed[allowed["osm_relation_id"].astype(str) == str(relation)]
    if allowed.empty:
        raise ValueError(f"Aucune direction VALID disponible pour {line} / {relation}")
    # Choix reproductible d'une direction lorsque --relation est omis.
    relation_id = sorted(allowed["osm_relation_id"].astype(str))[0]
    route_df = paths[paths["osm_relation_id"].astype(str) == relation_id]
    stop_df = stops[stops["osm_relation_id"].astype(str) == relation_id]
    if len(route_df) != 1 or len(stop_df) < 2:
        raise ValueError("Parcours absent/multiple ou moins de deux arrêts")
    stop_df = stop_df.sort_values("direction_sequence", key=lambda col: pd.to_numeric(col))
    if "validation_status" in stop_df and not stop_df["validation_status"].eq("VALID").all():
        raise ValueError("Un arrêt projeté nécessite encore une revue")
    route = route_df.iloc[0].to_dict()
    return route, stop_df.to_dict("records")


def prepare_route(route: dict[str, Any], stops: list[dict[str, Any]]):
    """Prépare une géométrie métrique et des chaînages croissants, sans inventer de station."""
    geom = from_wkt(str(route["geometry_wkt"]))
    if not isinstance(geom, LineString) or geom.is_empty or not geom.is_valid:
        raise ValueError("La géométrie doit être une LineString valide et continue")
    metric = transform(TO_METRIC, geom)
    measures = [float(s["projected_distance_m"]) for s in stops]
    if not all(math.isfinite(x) for x in measures):
        raise ValueError("Chaînages non finis")
    if measures[0] < 0 or measures[-1] > metric.length + 0.2:
        raise ValueError("Arrêts hors du parcours")
    if any(b <= a for a, b in zip(measures, measures[1:])):
        raise ValueError("Les arrêts doivent être dans l'ordre de circulation")
    return metric, measures


def gps_at(metric_path: LineString, distance_m: float) -> tuple[float, float]:
    """Retourne (longitude, latitude) sur le tracé métrique."""
    if not math.isfinite(distance_m) or not 0 <= distance_m <= metric_path.length + 1e-5:
        raise ValueError("Distance hors du parcours")
    point = transform(TO_GPS, metric_path.interpolate(min(distance_m, metric_path.length)))
    return float(point.x), float(point.y)


def simulate_vehicle(
    route: dict[str, Any], stops: list[dict[str, Any]],
    vehicle_id: str, start_time: datetime, end_time: datetime,
    settings: Settings, *, inject_incident: bool = False,
    random_seed: int = 42, incident_kind: str = "UNEXPECTED_STOP"
) -> tuple[list[dict], list[dict], dict, list[dict]]:
    """Simule un aller simple de la première à la dernière station, sans retour fictif."""
    settings.validate()
    if start_time.tzinfo is None or end_time.tzinfo is None:
        raise ValueError("Horodatages timezone-aware requis")
    if end_time <= start_time:
        raise ValueError("Fin avant début")
    metric, measures = prepare_route(route, stops)
    rng = random.Random(random_seed)
    distance = measures[0]
    speed = 0.0
    next_idx = 1
    dwell_remaining = 0
    mode = "MOVING"
    incident_started = False
    incident_remaining = 0
    incident_open: dict | None = None
    incident_trigger = measures[0] + 0.45 * (measures[-1] - measures[0])
    slowdown_start = measures[0] + 0.60 * (measures[-1] - measures[0])
    slowdown_end = measures[0] + 0.70 * (measures[-1] - measures[0])
    slowdown_active = False
    vmax = settings.vmax_kmh / 3.6
    t = start_time
    tick = 0
    gps_rows: list[dict] = []
    station_events: list[dict] = []
    incidents: list[dict] = []
    finish_time: datetime | None = None

    def station_event(kind: str, idx: int, when: datetime):
        station_events.append({"vehicle_id": vehicle_id, "line_id": str(route["line_id"]),
            "osm_relation_id": str(route["osm_relation_id"]), "osm_node_id": str(stops[idx]["osm_node_id"]),
            "direction_sequence": int(stops[idx]["direction_sequence"]), "event_type": kind,
            "timestamp": when, "distance_along_m": round(distance, 3), "source": "simulated"})

    station_event("DEPARTURE", 0, t)
    while t <= end_time:
        # Pas de bruit dans la position vraie simulée : elle reste sur les rails.
        lon, lat = gps_at(metric, distance)
        if tick % settings.gps_every_s == 0 or mode == "FINISHED":
            gps_rows.append({"vehicle_id": vehicle_id, "trip_id": vehicle_id + "-trip-001",
                "line_id": str(route["line_id"]), "osm_relation_id": str(route["osm_relation_id"]),
                "timestamp": t, "longitude": lon, "latitude": lat,
                "distance_along_m": round(distance, 3), "speed_kmh": round(speed * 3.6, 3),
                "status": "STOPPED" if mode == "INCIDENT" else mode, "next_osm_node_id": str(stops[next_idx]["osm_node_id"]) if next_idx < len(stops) else None,
                "source": "simulated"})
        if mode == "FINISHED":
            finish_time = t
            break
        t_next = t + timedelta(seconds=1)
        if mode == "DWELLING":
            dwell_remaining -= 1
            if dwell_remaining <= 0:
                station_event("DEPARTURE", next_idx - 1, t_next)
                mode = "MOVING"
        elif mode == "INCIDENT":
            incident_remaining -= 1
            if incident_remaining <= 0:
                mode = "MOVING"
                incident_open["end_time"] = t_next
                incidents.append(incident_open)
                incident_open = None
        else:
            remaining = measures[next_idx] - distance
            # Incident déclenché une fois, entre deux stations, pour une rame choisie.
            if inject_incident and incident_kind == "UNEXPECTED_STOP" and not incident_started and distance >= incident_trigger and remaining > 10:
                incident_started = True
                incident_remaining = settings.incident_duration_s
                incident_open = {"incident_id": f"INC-{vehicle_id}-001", "vehicle_id": vehicle_id,
                    "line_id": str(route["line_id"]), "osm_relation_id": str(route["osm_relation_id"]),
                    "incident_type": "UNEXPECTED_STOP", "start_time": t, "end_time": None,
                    "distance_along_m": round(distance, 3), "source": "simulated"}
                speed = 0.0
                mode = "INCIDENT"
            else:
                if inject_incident and incident_kind == "SLOWDOWN":
                    if not slowdown_active and distance >= slowdown_start and not incident_started:
                        slowdown_active = True
                        incident_started = True
                        incident_open = {"incident_id": f"INC-{vehicle_id}-001", "vehicle_id": vehicle_id,
                            "line_id": str(route["line_id"]), "osm_relation_id": str(route["osm_relation_id"]),
                            "incident_type": "SLOWDOWN", "start_time": t, "end_time": None,
                            "distance_along_m": round(distance, 3), "source": "simulated"}
                    if slowdown_active and distance >= slowdown_end:
                        slowdown_active = False
                        incident_open["end_time"] = t
                        incidents.append(incident_open)
                        incident_open = None
                local_vmax = min(vmax, 8.0 / 3.6) if slowdown_active else vmax
                # Freinage anticipé : v^2/(2*b), avec un petit tampon de sécurité.
                target_speed = min(local_vmax, math.sqrt(max(0, 2 * settings.braking_mps2 * max(0, remaining - 0.5))))
                if speed < target_speed:
                    new_speed = min(target_speed, speed + settings.acceleration_mps2)
                else:
                    new_speed = max(target_speed, speed - settings.braking_mps2)
                travel = min(remaining, (speed + new_speed) / 2)
                if remaining <= 0.6 and new_speed < 1.0:
                    travel = remaining  # Terminer l’approche de quelques centimètres.
                distance += max(0.0, travel)
                speed = new_speed
                if distance >= measures[next_idx] - 0.02:
                    distance = measures[next_idx]
                    speed = 0.0
                    station_event("ARRIVAL", next_idx, t_next)
                    next_idx += 1
                    if next_idx == len(stops):
                        mode = "FINISHED"
                    else:
                        dwell_remaining = settings.dwell_s + rng.randint(0, 5)
                        mode = "DWELLING"
                else:
                    mode = "BRAKING" if target_speed < local_vmax * 0.99 else "MOVING"
        t = t_next
        tick += 1

    if incident_open is not None:
        incident_open["end_time"] = min(t, end_time)
        incidents.append(incident_open)
    trip = {"trip_id": vehicle_id + "-trip-001", "vehicle_id": vehicle_id,
        "line_id": str(route["line_id"]), "osm_relation_id": str(route["osm_relation_id"]),
        "departure_time": start_time, "arrival_time": finish_time,
        "trip_status": "COMPLETED" if finish_time is not None else "INCOMPLETE",
        "distance_m": round(distance - measures[0], 3), "source": "simulated"}
    return gps_rows, station_events, trip, incidents


def validate_outputs(gps: list[dict], events: list[dict], trips: list[dict], incidents: list[dict]) -> list[str]:
    errors = []
    by_vehicle = {}
    for r in gps:
        by_vehicle.setdefault(r["vehicle_id"], []).append(r)
        if (not (-90 <= r["latitude"] <= 90 and -180 <= r["longitude"] <= 180)
            or not math.isfinite(r["speed_kmh"]) or r["speed_kmh"] < 0):
            errors.append(f"Coordonnées/vitesse invalides : {r['vehicle_id']}")
        if r["source"] != "simulated":
            errors.append("Source GPS différente de simulated")
    for vid, rows in by_vehicle.items():
        for a, b in zip(rows, rows[1:]):
            if b["timestamp"] <= a["timestamp"]:
                errors.append(f"Timestamps non croissants pour {vid}")
            if b["distance_along_m"] + 0.01 < a["distance_along_m"]:
                errors.append(f"Rame qui recule : {vid}")
    for tr in trips:
        if tr["trip_status"] == "COMPLETED" and tr["arrival_time"] is None:
            errors.append(f"Arrivée manquante {tr['vehicle_id']}")
    for inc in incidents:
        if inc["end_time"] < inc["start_time"]:
            errors.append(f"Incident négatif : {inc['incident_id']}")
    for ev in events:
        if ev["source"] != "simulated":
            errors.append("Source événement incorrecte")
    return errors


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--line", default="T2", help="Ligne à simuler")
    ap.add_argument("--relation", default=None, help="Relation OSM directionnelle (optionnelle)")
    ap.add_argument("--vehicles", type=int, default=2)
    ap.add_argument("--hours", type=float, default=3.0)
    ap.add_argument("--incident", action="store_true", help="Immobilisation sur la rame 1 et ralentissement sur la rame 2")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    if args.vehicles < 1 or args.hours <= 0:
        ap.error("--vehicles et --hours doivent être positifs")
    settings = Settings(seed=args.seed)
    route, stops = load_route(args.line, args.relation)
    start = datetime(2026, 11, 13, 8, 0, tzinfo=timezone.utc)  # Date fictive fixe => simulation reproductible
    end = start + timedelta(hours=args.hours)
    all_gps, all_events, all_trips, all_incidents = [], [], [], []
    for i in range(args.vehicles):
        vid = f"{args.line}-{i+1:03d}"
        depart = start + timedelta(seconds=i * settings.headway_s)
        if depart > end:
            continue
        gps, events, trip, incidents = simulate_vehicle(
            route, stops, vid, depart, end, settings,
            inject_incident=args.incident and i < 2, random_seed=args.seed + i,
            incident_kind="UNEXPECTED_STOP" if i == 0 else "SLOWDOWN")
        all_gps += gps
        all_events += events
        all_trips.append(trip)
        all_incidents += incidents
    errors = validate_outputs(all_gps, all_events, all_trips, all_incidents)
    # Contrôle supplémentaire : les positions vraies restent sur le tracé Gold.
    metric_path, _ = prepare_route(route, stops)
    for record in all_gps:
        expected_lon, expected_lat = gps_at(metric_path, record["distance_along_m"])
        if abs(expected_lon - record["longitude"]) > 2e-5 or abs(expected_lat - record["latitude"]) > 2e-5:
            errors.append(f"Position hors du parcours : {record['vehicle_id']} à {record['timestamp']}")
        if record["speed_kmh"] > settings.vmax_kmh + 0.01:
            errors.append(f"Vitesse excessive : {record['vehicle_id']}")
    if errors:
        raise RuntimeError("Simulation invalide :\n" + "\n".join(errors[:20]))
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(all_gps).to_parquet(OUTPUT_DIR / "gps_positions.parquet", index=False)
    pd.DataFrame(all_events).to_parquet(OUTPUT_DIR / "station_events.parquet", index=False)
    pd.DataFrame(all_trips).to_parquet(OUTPUT_DIR / "vehicle_trips.parquet", index=False)
    with (OUTPUT_DIR / "incidents_ground_truth.csv").open("w", encoding="utf-8", newline="") as f:
        columns = ["incident_id", "vehicle_id", "line_id", "osm_relation_id", "incident_type", "start_time", "end_time", "distance_along_m", "source"]
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for inc in all_incidents:
            writer.writerow({**inc, "start_time": inc["start_time"].isoformat(), "end_time": inc["end_time"].isoformat()})
    report = ["# CasaTram AI — Simulation GPS", "", f"Ligne : {args.line}",
              f"Relation : {route['osm_relation_id']}", f"Rames : {len(all_trips)}",
              f"Positions GPS : {len(all_gps)}", f"Événements station : {len(all_events)}",
              f"Incidents injectés : {len(all_incidents)}", "",
              "## Résultats par rame", "",
              "| Rame | État | Distance (m) |", "|---|---|---:|"]
    report += [f"| {r['vehicle_id']} | {r['trip_status']} | {r['distance_m']:.1f} |" for r in all_trips]
    report += ["", "Données exclusivement simulées ; horaires et paramètres de mouvement non officiels.",
               "La validation est technique et ne certifie pas la fidélité opérationnelle."]
    (REPORT_DIR / "simulation_report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    print(f"Rames={len(all_trips)}, positions={len(all_gps)}, événements={len(all_events)}, incidents={len(all_incidents)}")
    print(f"Trajets terminés={sum(r['trip_status']=='COMPLETED' for r in all_trips)}/{len(all_trips)}")
    print("Rapport :", REPORT_DIR / "simulation_report.md")


if __name__ == "__main__":
    main()
