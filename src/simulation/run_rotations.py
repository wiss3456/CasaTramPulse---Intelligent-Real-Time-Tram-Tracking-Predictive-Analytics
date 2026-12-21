"""CasaTram AI 4C bis — rotations permanentes sur les deux sens de chaque ligne.

Exemple : python src/simulation/run_rotations.py --lines T2 --hours 5
Gold est lu uniquement, et les resultats sont ecrits dans data/simulated/rotations/.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from run_simulation import NETWORK_DIR, ROOT, load_route
from run_fleet import valid_directions
from fleet_rotation import RotationConfig, load_pairs, simulate_rotations

OUTPUT = ROOT / "data" / "simulated" / "rotations"
REPORT = ROOT / "reports" / "simulation" / "rotation_report.md"
INCIDENT_FIELDS = ["incident_id", "trip_id", "vehicle_id", "line_id", "osm_relation_id",
                   "incident_type", "start_time", "end_time", "distance_along_m", "source"]
TURN_FIELDS = ["vehicle_id", "preceding_trip_id", "line_id", "arrival_time",
               "next_departure_time", "duration_s", "from_relation", "to_relation", "source"]


def csv_write(path: Path, fields: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: v.isoformat() if isinstance(v, datetime) else v
                             for k, v in row.items()})


def run(*, lines: set[str], hours: float, vehicles_per_direction: int,
        turnaround_minutes: int, terminal_tolerance_m: float, incident_rate: float,
        start_str: str, seed: int, output: Path = OUTPUT) -> dict:
    if hours <= 0:
        raise ValueError("--hours doit etre positif")
    ready = pd.read_parquet(NETWORK_DIR / "simulation_readiness.parquet")
    directions = valid_directions(ready, lines)
    if not directions:
        raise ValueError("Aucune direction Gold VALID dans les lignes choisies")
    pairs = load_pairs(directions, load_route, terminal_tolerance_m)
    start = datetime.fromisoformat(start_str.replace("Z", "+00:00"))
    if start.tzinfo is None:
        raise ValueError("--start doit inclure un fuseau horaire (+00:00 ou Z)")
    start = start.astimezone(timezone.utc)
    config = RotationConfig(vehicles_per_direction=vehicles_per_direction,
                            turnaround_minutes=turnaround_minutes,
                            terminal_tolerance_m=terminal_tolerance_m,
                            incident_rate=incident_rate, seed=seed)
    gps, events, trips, incidents, turns = simulate_rotations(
        pairs, start, start + timedelta(hours=hours), config)
    # Un dossier specifique evite de remplacer les sorties precedentes de run_fleet.py.
    output.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(gps).to_parquet(output / "gps_positions.parquet", index=False)
    pd.DataFrame(events).to_parquet(output / "station_events.parquet", index=False)
    pd.DataFrame(trips).to_parquet(output / "vehicle_trips.parquet", index=False)
    pd.DataFrame(turns, columns=TURN_FIELDS).to_parquet(output / "turnarounds.parquet", index=False)
    csv_write(output / "incidents_ground_truth.csv", INCIDENT_FIELDS, incidents)
    summary = {
        "source": "simulated", "lines": sorted(pairs), "directions": len(directions),
        "unique_vehicles": len(set(t["vehicle_id"] for t in trips)),
        "trips": len(trips),
        "completed_trips": sum(t["trip_status"] == "COMPLETED" for t in trips),
        "incomplete_trips": sum(t["trip_status"] != "COMPLETED" for t in trips),
        "turnarounds": len(turns), "gps_positions": len(gps),
        "station_events": len(events), "incidents": len(incidents),
        "service_start_utc": start.isoformat(),
        "last_departure_before_utc": (start + timedelta(hours=hours)).isoformat(),
        "seed": seed,
        "note": "Reseau OSM Gold, horaires et vitesses fictifs. Rotation sans liaison GPS inventee entre terminus.",
    }
    (output / "manifest.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    lines_report = ["# CasaTram AI — Rotations de rames", "", "Donnees exclusivement simulees.", "",
                    f"Rames permanentes : {summary['unique_vehicles']}",
                    f"Trajets : {summary['trips']} ({summary['completed_trips']} termines)",
                    f"Retournements programmes : {summary['turnarounds']}",
                    f"Positions GPS : {summary['gps_positions']}", "",
                    "| vehicle_id | trip_id | relation | statut | depart | arrivee |",
                    "|---|---|---|---|---|---|"]
    for tr in trips:
        arrival = tr["arrival_time"].isoformat() if tr["arrival_time"] else "—"
        lines_report.append(f"| {tr['vehicle_id']} | {tr['trip_id']} | {tr['osm_relation_id']} | "
                            f"{tr['trip_status']} | {tr['departure_time'].isoformat()} | {arrival} |")
    REPORT.write_text("\n".join(lines_report) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lines", default="T2", help="T2 ou T1,T2,T3,T4")
    parser.add_argument("--hours", type=float, default=5)
    parser.add_argument("--vehicles-per-direction", type=int, default=1)
    parser.add_argument("--turnaround-minutes", type=int, default=5)
    parser.add_argument("--terminal-tolerance-m", type=float, default=250)
    parser.add_argument("--incident-rate", type=float, default=0.0)
    parser.add_argument("--start", default="2026-11-16T08:00:00+00:00")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    result = run(lines={x.strip().upper() for x in args.lines.split(",") if x.strip()},
                 hours=args.hours, vehicles_per_direction=args.vehicles_per_direction,
                 turnaround_minutes=args.turnaround_minutes,
                 terminal_tolerance_m=args.terminal_tolerance_m,
                 incident_rate=args.incident_rate, start_str=args.start, seed=args.seed)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print("Sorties :", OUTPUT)
    print("Rapport :", REPORT)


if __name__ == "__main__":
    main()
