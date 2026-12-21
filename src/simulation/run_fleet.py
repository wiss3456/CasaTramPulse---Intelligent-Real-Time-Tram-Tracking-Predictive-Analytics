"""Simule une flotte sur toutes les directions VALID du reseau Gold.

A lancer depuis la racine du projet :
 python src/simulation/run_fleet.py --vehicles-per-direction 1 --hours 4

"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from run_simulation import (
    NETWORK_DIR, ROOT, Settings, load_route, prepare_route, gps_at,
    simulate_vehicle, validate_outputs,
)

OUT = ROOT / 'data' / 'simulated' / 'fleet'
REPORT = ROOT / 'reports' / 'simulation'


def valid_directions(ready_df: pd.DataFrame, lines: set[str] | None = None) -> list[tuple[str, str]]:
    required = {'line_id', 'osm_relation_id', 'simulation_status'}
    if not required.issubset(ready_df.columns):
        raise ValueError(f'Colonnes manquantes dans simulation_readiness: {sorted(required - set(ready_df.columns))}')
    df = ready_df.loc[ready_df['simulation_status'].eq('VALID'), ['line_id', 'osm_relation_id']].copy()
    df['line_id'] = df['line_id'].astype(str)
    df['osm_relation_id'] = df['osm_relation_id'].astype(str)
    if lines:
        df = df[df['line_id'].isin(lines)]
    return sorted({(r.line_id, r.osm_relation_id) for r in df.itertuples(index=False)}, key=lambda x: (x[0], x[1]))


def build_fleet_schedule(directions: list[tuple[str, str]], vehicles_per_direction: int,
                         start: datetime, headway_s: int) -> list[dict]:
    """Un depart = un trajet et une rame distincte (aucun demi-tour automatique)."""
    if vehicles_per_direction < 1 or headway_s < 1 or start.tzinfo is None:
        raise ValueError('Parametres de depart invalides')
    result = []
    for line, relation in directions:
        for i in range(vehicles_per_direction):
            result.append({
                'line_id': line,
                'osm_relation_id': relation,
                'vehicle_id': f'{line}-R{relation}-{i+1:03d}',
                'departure_time': start + timedelta(seconds=i * headway_s),
            })
    return result


def run_fleet(*, lines: set[str] | None, vehicles_per_direction: int,
              hours: float, with_incidents: bool, seed: int, out: Path = OUT) -> dict:
    if hours <= 0 or vehicles_per_direction < 1:
        raise ValueError('Heures et nombre de rames doivent etre positifs')
    ready = pd.read_parquet(NETWORK_DIR / 'simulation_readiness.parquet')
    directions = valid_directions(ready, lines)
    if not directions:
        raise ValueError('Aucune direction VALID pour les lignes demandees')
    settings = Settings(seed=seed)
    start = datetime(2026, 11, 16, 8, 0, tzinfo=timezone.utc)  # Horloge fictive UTC
    end = start + timedelta(hours=hours)
    schedule = build_fleet_schedule(directions, vehicles_per_direction, start, settings.headway_s)
    gps_all, event_all, trips_all, incidents_all = [], [], [], []
    cache = {}
    for index, planned in enumerate(schedule):
        key = (planned['line_id'], planned['osm_relation_id'])
        if key not in cache:
            route, stops = load_route(*key)
            metric, _ = prepare_route(route, stops)
            cache[key] = route, stops, metric
        route, stops, metric = cache[key]
        inject = with_incidents and index % 4 in (0, 1)
        kind = 'UNEXPECTED_STOP' if index % 4 == 0 else 'SLOWDOWN'
        gps, events, trip, incidents = simulate_vehicle(
            route, stops, planned['vehicle_id'], planned['departure_time'], end,
            settings, inject_incident=inject, incident_kind=kind, random_seed=seed + index,
        )
        for item in gps:
            expected_lon, expected_lat = gps_at(metric, float(item['distance_along_m']))
            if abs(item['longitude'] - expected_lon) > 2e-5 or abs(item['latitude'] - expected_lat) > 2e-5:
                raise RuntimeError(f"GPS hors du parcours Gold: {item['vehicle_id']}")
        gps_all.extend(gps)
        event_all.extend(events)
        trips_all.append(trip)
        incidents_all.extend(incidents)

    # Trie les evenements par horloge commune (meme si le moteur simule les rames une par une).
    gps_all.sort(key=lambda r: (r['timestamp'], r['vehicle_id']))
    event_all.sort(key=lambda r: (r['timestamp'], r['vehicle_id']))
    errors = validate_outputs(gps_all, event_all, trips_all, incidents_all)
    if len({r['vehicle_id'] for r in trips_all}) != len(trips_all):
        errors.append('Identifiants des rames non uniques')
    if errors:
        raise RuntimeError('Validation echouee: ' + '; '.join(errors[:10]))

    out.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(gps_all).to_parquet(out / 'gps_positions.parquet', index=False)
    pd.DataFrame(event_all).to_parquet(out / 'station_events.parquet', index=False)
    pd.DataFrame(trips_all).to_parquet(out / 'vehicle_trips.parquet', index=False)
    fields = ['incident_id', 'vehicle_id', 'line_id', 'osm_relation_id', 'incident_type',
              'start_time', 'end_time', 'distance_along_m', 'source']
    with (out / 'incidents_ground_truth.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for record in incidents_all:
            writer.writerow({key: record.get(key) for key in fields})
    summary = {
        'source': 'simulated', 'directions': len(directions), 'vehicles': len(trips_all),
        'completed_trips': sum(t['trip_status'] == 'COMPLETED' for t in trips_all),
        'incomplete_trips': sum(t['trip_status'] != 'COMPLETED' for t in trips_all),
        'gps_positions': len(gps_all), 'station_events': len(event_all),
        'incidents': len(incidents_all), 'simulation_start_utc': start.isoformat(),
        'simulation_end_utc': end.isoformat(), 'seed': seed,
        'note': 'OSM Gold reel; vitesses, horaires et incidents simules, non officiels',
    }
    (out / 'manifest.json').write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding='utf-8')
    REPORT.mkdir(parents=True, exist_ok=True)
    report_lines = [
        '# CasaTram AI — Flotte multi-lignes', '',
        f"Directions VALiD: {summary['directions']}",
        f"Rames: {summary['vehicles']}",
        f"Trajets termines: {summary['completed_trips']}/{summary['vehicles']}",
        f"Positions GPS: {summary['gps_positions']}",
        f"Evenements stations: {summary['station_events']}",
        f"Incidents: {summary['incidents']}", '',
        '| Rame | Ligne | Relation | Statut | Distance (m) |', '|---|---|---|---|---:|',
    ]
    report_lines += [f"| {t['vehicle_id']} | {t['line_id']} | {t['osm_relation_id']} | {t['trip_status']} | {t['distance_m']:.1f} |" for t in trips_all]
    (REPORT / 'fleet_report.md').write_text('\n'.join(report_lines) + '\n', encoding='utf-8')
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lines', default='T1,T2,T3,T4', help='Lignes separees par virgule')
    parser.add_argument('--vehicles-per-direction', type=int, default=1)
    parser.add_argument('--hours', type=float, default=4.0)
    parser.add_argument('--incident', action='store_true')
    parser.add_argument('--seed', type=int, default=42)
    args = parser.parse_args()
    lines = {s.strip().upper() for s in args.lines.split(',') if s.strip()}
    summary = run_fleet(lines=lines, vehicles_per_direction=args.vehicles_per_direction,
                        hours=args.hours, with_incidents=args.incident, seed=args.seed)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    print('Sorties :', OUT)
    print('Rapport :', REPORT / 'fleet_report.md')


if __name__ == '__main__':
    main()
