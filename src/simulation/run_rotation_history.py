"""CasaTram AI — historique multi-jours avec rames permanentes et rotations.

Lecture seule: data/gold/simulation_network/*.parquet.
Ne modifie aucun script precedent. Exécuter depuis la racine du projet:
python src/simulation/run_rotation_history.py --lines T2 --days 1 --hours 3

Le meme vehicle_id revient le lendemain; pas de mouvements nocturnes simules.
Chaque trajet a son trip_id. Les GPS de 'verite' restent sur le Gold; une
observation GPS bruitee est ajoutee dans observed_longitude/latitude.
Les horaires, vitesses, incidents et la meteo sont fictifs, non officiels.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pandas as pd

from run_simulation import ROOT, NETWORK_DIR, Settings, load_route, simulate_vehicle
from run_fleet import valid_directions
from fleet_rotation import load_pairs, check_rotations
from pyproj import Transformer

_TO_METERS = Transformer.from_crs("EPSG:4326", "EPSG:32629", always_xy=True)
_TO_GPS = Transformer.from_crs("EPSG:32629", "EPSG:4326", always_xy=True)


def noisy_gps(lon: float, lat: float, sigma_m: float, rng: random.Random):
    """Bruit métrique sur la mesure observée; conserve la position vraie."""
    if sigma_m == 0:
        return lon, lat
    x, y = _TO_METERS.transform(lon, lat)
    return _TO_GPS.transform(x + rng.gauss(0, sigma_m), y + rng.gauss(0, sigma_m))

OUT = ROOT / "data" / "simulated" / "rotation_history"
REPORT = ROOT / "reports" / "simulation" / "rotation_history_summary.csv"
INCIDENT_FIELDS = ["incident_id", "trip_id", "vehicle_id", "line_id", "osm_relation_id",
                   "incident_type", "start_time", "end_time", "distance_along_m", "source"]
TURN_FIELDS = ["vehicle_id", "preceding_trip_id", "line_id", "arrival_time",
               "next_departure_time", "duration_s", "from_relation", "to_relation", "source"]


def speed_factor(hour: int, weather: str) -> float:
    """Hypothèse synthétique : vitesse cible réduite aux heures de pointe / météo."""
    if weather not in {"clear", "rain", "wind"}:
        raise ValueError("Météo fictive invalide")
    peak = 0.82 if 7 <= hour < 9 or 17 <= hour < 19 else 1.0
    return peak * {"clear": 1.0, "rain": 0.88, "wind": 0.94}[weather]


def headway_minutes(hour: int, weekend: bool) -> int:
    """Espacement INITIAL des rames créées à chaque terminus, pas fréquence de réseau garantie."""
    if weekend:
        return 12
    if 7 <= hour < 9 or 17 <= hour < 19:
        return 5
    return 8 if 9 <= hour < 17 else 12


def save_incidents(path: Path, records: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=INCIDENT_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for r in records:
            writer.writerow({k: (v.isoformat() if isinstance(v, datetime) else v)
                             for k, v in r.items()})


def initial_fleet(pairs: dict, vehicles_per_direction: int, state: dict[str, int] | None = None):
    """Identifiants stables; direction du matin = terminus où la rame a fini la veille."""
    if vehicles_per_direction <= 0:
        raise ValueError("Au moins une rame par direction")
    result = []
    for line in sorted(pairs):
        for original_side in (0, 1):
            for i in range(vehicles_per_direction):
                vid = f"{line}-V{original_side * vehicles_per_direction + i + 1:03d}"
                result.append({"vehicle_id": vid, "line_id": line,
                               "side": (state or {}).get(vid, original_side),
                               "offset_index": i})
    return result


def simulate_day(*, pairs: dict, day: date, fleet_state: dict[str, int] | None = None,
                 vehicles_per_direction: int = 1, start_hour: int = 8, hours: float = 3,
                 turnaround_minutes: int = 5, incident_rate: float = 0.1,
                 noise_m: float = 5.0, seed: int = 42, out_root: Path = OUT,
                 max_trip_hours: float = 4.0) -> tuple[dict, dict[str, int]]:
    """Génère une journée indépendante sur disque et conserve les terminus pour demain.

    --hours définit la limite de nouveaux départs, pas la dernière arrivée.
    Les mouvements de nuit/dépôt ne sont pas simulés.
    """
    if (not pairs or vehicles_per_direction < 1 or not (0 <= start_hour <= 23)
            or hours <= 0 or start_hour + hours > 24
            or turnaround_minutes < 0 or max_trip_hours <= 0
            or not 0 <= incident_rate <= 1 or not math.isfinite(noise_m) or noise_m < 0):
        raise ValueError("Paramètres de génération invalides")
    start = datetime.combine(day, time(start_hour), tzinfo=timezone.utc)
    service_end = start + timedelta(hours=hours)
    rng = random.Random(seed)
    weather = rng.choices(["clear", "rain", "wind"], weights=[0.7, 0.2, 0.1], k=1)[0]
    gps_all, events_all, trips_all, incidents_all, turns_all = [], [], [], [], []
    next_state: dict[str, int] = {}
    fleet = initial_fleet(pairs, vehicles_per_direction, fleet_state)
    for vehicle in fleet:
        line, vid = vehicle["line_id"], vehicle["vehicle_id"]
        side = vehicle["side"]
        spacing = headway_minutes(start_hour, day.weekday() >= 5)
        departure = start + timedelta(minutes=spacing * vehicle["offset_index"])
        trip_n = 0
        while departure < service_end:
            trip_n += 1
            item = pairs[line][side]
            trip_id = f"{vid}-{day:%Y%m%d}-TRIP{trip_n:03d}"
            kind = rng.choices(["NONE", "UNEXPECTED_STOP", "SLOWDOWN", "DEPARTURE_DELAY"],
                               weights=[1-incident_rate, incident_rate/3,
                                        incident_rate/3, incident_rate/3], k=1)[0]
            delay = rng.randint(120, 360) if kind == "DEPARTURE_DELAY" else 0
            actual_departure = departure + timedelta(seconds=delay)
            vehicle_seed = rng.randrange(2**31)
            factor = speed_factor(actual_departure.hour, weather)
            settings = Settings(vmax_kmh=40.0 * factor, seed=vehicle_seed)
            gps, events, trip, incidents = simulate_vehicle(
                item["route"], item["stops"], vid, actual_departure,
                actual_departure + timedelta(hours=max_trip_hours), settings,
                inject_incident=kind in {"UNEXPECTED_STOP", "SLOWDOWN"},
                incident_kind=kind if kind in {"UNEXPECTED_STOP", "SLOWDOWN"} else "UNEXPECTED_STOP",
                random_seed=vehicle_seed,
            )
            if kind == "DEPARTURE_DELAY":
                incidents.append({
                    "incident_id": f"INC-{trip_id}-001", "trip_id": trip_id,
                    "vehicle_id": vid, "line_id": line, "osm_relation_id": item["relation"],
                    "incident_type": "DEPARTURE_DELAY", "start_time": departure,
                    "end_time": actual_departure, "distance_along_m": item["measures"][0],
                    "source": "simulated",
                })
            for j, incident in enumerate(incidents, 1):
                incident["trip_id"] = trip_id
                incident["incident_id"] = f"INC-{trip_id}-{j:03d}"
            for ev in events:
                ev["trip_id"] = trip_id
                ev["weather_scenario"] = weather
            for row in gps:
                row["trip_id"] = trip_id
                lon, lat = float(row["longitude"]), float(row["latitude"])
                obs_lon, obs_lat = noisy_gps(lon, lat, noise_m, rng)
                row.update({"true_longitude": lon, "true_latitude": lat,
                            "observed_longitude": obs_lon, "observed_latitude": obs_lat,
                            "gps_noise_sigma_m": noise_m, "weather_scenario": weather,
                            "source": "simulated"})
            trip.update({"trip_id": trip_id, "trip_sequence": trip_n,
                         "scheduled_departure_time": departure,
                         "weather_scenario": weather, "speed_factor": factor})
            gps_all.extend(gps)
            events_all.extend(events)
            trips_all.append(trip)
            incidents_all.extend(incidents)
            if trip["trip_status"] != "COMPLETED":
                # Trajet incomplet : ne pas déplacer la rame pour le lendemain.
                raise RuntimeError(f"Trajet incomplet : {trip_id}; augmenter --max-trip-hours")
            arrival = trip["arrival_time"]
            if arrival is None or arrival < actual_departure:
                raise RuntimeError(f"Heures de trajet invalides : {trip_id}")
            next_departure = arrival + timedelta(minutes=turnaround_minutes)
            # Elle termine ce trajet à l'autre terminus: la prochaine direction est inversée.
            next_side = 1 - side
            next_state[vid] = next_side
            if next_departure < service_end:
                turns_all.append({"vehicle_id": vid, "preceding_trip_id": trip_id,
                                  "line_id": line, "arrival_time": arrival,
                                  "next_departure_time": next_departure,
                                  "duration_s": turnaround_minutes * 60,
                                  "from_relation": item["relation"],
                                  "to_relation": pairs[line][next_side]["relation"],
                                  "source": "simulated"})
            departure, side = next_departure, next_side
        if vid not in next_state:
            next_state[vid] = side
    gps_all.sort(key=lambda x: (x["timestamp"], x["vehicle_id"], x["trip_id"]))
    events_all.sort(key=lambda x: (x["timestamp"], x["vehicle_id"], x["trip_id"]))
    trips_all.sort(key=lambda x: (x["departure_time"], x["vehicle_id"]))
    check_rotations(pairs, gps_all, events_all, trips_all, incidents_all, turns_all)
    destination = out_root / f"date={day.isoformat()}"
    destination.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(gps_all).to_parquet(destination / "gps_positions.parquet", index=False)
    pd.DataFrame(events_all).to_parquet(destination / "station_events.parquet", index=False)
    pd.DataFrame(trips_all).to_parquet(destination / "vehicle_trips.parquet", index=False)
    pd.DataFrame(turns_all, columns=TURN_FIELDS).to_parquet(destination / "turnarounds.parquet", index=False)
    save_incidents(destination / "incidents_ground_truth.csv", incidents_all)
    summary = {"date": day.isoformat(), "source": "simulated", "weather_scenario": weather,
               "unique_vehicles": len(fleet), "trips": len(trips_all),
               "completed_trips": sum(t["trip_status"] == "COMPLETED" for t in trips_all),
               "gps_positions": len(gps_all), "station_events": len(events_all),
               "turnarounds": len(turns_all), "incidents": len(incidents_all),
               "seed": seed, "service_start_utc": start.isoformat(),
               "last_departure_before_utc": service_end.isoformat(),
               "note": "OSM Gold; simulation fictive, pas de donnees officielles."}
    (destination / "manifest.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary, next_state


def run(*, lines: set[str], start_date: date, days: int, vehicles_per_direction: int = 1,
        start_hour: int = 8, hours: float = 3, turnaround_minutes: int = 5,
        incident_rate: float = 0.1, noise_m: float = 5, seed: int = 42,
        out_root: Path = OUT, max_trip_hours: float = 4.0,
        terminal_tolerance_m: float = 250.0, report_path: Path = REPORT,
        protect_existing: bool = False) -> list[dict]:
    if days < 1 or not lines:
        raise ValueError("--days et --lines invalides")

# Empêcher l'écrasement d'un historique de référence
    if protect_existing and out_root.exists():
        raise FileExistsError(
        f"Cet historique existe déjà : {out_root}\n"
        "Choisissez un autre nom pour préserver les données."
    )

    ready = pd.read_parquet(NETWORK_DIR / "simulation_readiness.parquet")
    directions = valid_directions(ready, lines)
    if not directions:
        raise ValueError("Aucune direction Gold VALID")
    pairs = load_pairs(directions, load_route, terminal_tolerance_m)
    results = []
    # On maintient le côté du terminus d'une journée à la suivante.
    state = None
    for i in range(days):
        summary, state = simulate_day(
            pairs=pairs, day=start_date + timedelta(days=i), fleet_state=state,
            vehicles_per_direction=vehicles_per_direction, start_hour=start_hour,
            hours=hours, turnaround_minutes=turnaround_minutes,
            incident_rate=incident_rate, noise_m=noise_m,
            seed=seed + i, out_root=out_root, max_trip_hours=max_trip_hours)
        results.append(summary)
        print(f"{summary['date']} : {summary['trips']} trajets; "
              f"{summary['gps_positions']} GPS; {summary['incidents']} incidents")
    
    report_path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    pd.DataFrame(results).to_csv(
        report_path,
        index=False
    )

    return results


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--lines", default="T1,T2,T3,T4")
    p.add_argument("--start-date", default="2026-11-16")
    p.add_argument("--days", type=int, default=1)
    p.add_argument("--vehicles-per-direction", type=int, default=1)
    p.add_argument("--start-hour", type=int, default=8)
    p.add_argument("--hours", type=float, default=3)
    p.add_argument("--turnaround-minutes", type=int, default=5)
    p.add_argument("--incident-rate", type=float, default=0.1)
    p.add_argument("--noise-m", type=float, default=5.0)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--max-trip-hours", type=float, default=4.0)
    p.add_argument("--terminal-tolerance-m", type=float, default=250.0)
    p.add_argument("--reference-name",  default=None, help="Nom unique d'un historique définitif à conserver")

    
    a = p.parse_args()

    import re

    # Mode référence : conserver durablement les données
    if a.reference_name:

        if not re.fullmatch(
            r"[A-Za-z0-9_-]+",
            a.reference_name
        ):
            p.error(
                "Le nom doit contenir uniquement des lettres, "
                "chiffres, tirets ou underscores."
            )

        output_dir = (
            ROOT / "data" / "simulated" / "reference"
            / a.reference_name
        )

        report_file = output_dir / "simulation_summary.csv"
        protect = True

    # Mode test : fonctionnement actuel
    else:
        output_dir = OUT
        report_file = REPORT
        protect = False

    run(
        lines={
            x.strip().upper()
            for x in a.lines.split(",")
            if x.strip()
        },
        start_date=date.fromisoformat(a.start_date),
        days=a.days,
        vehicles_per_direction=a.vehicles_per_direction,
        start_hour=a.start_hour,
        hours=a.hours,
        turnaround_minutes=a.turnaround_minutes,
        incident_rate=a.incident_rate,
        noise_m=a.noise_m,
        seed=a.seed,
        max_trip_hours=a.max_trip_hours,
        terminal_tolerance_m=a.terminal_tolerance_m,
        out_root=output_dir,
        report_path=report_file,
        protect_existing=protect
    )

    print("Sorties :", output_dir)
    print("Rapport :", report_file)



if __name__ == "__main__":
    main()
