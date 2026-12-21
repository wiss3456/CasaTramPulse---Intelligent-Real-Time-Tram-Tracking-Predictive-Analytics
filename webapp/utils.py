"""Transformations pures, testables sans base de données."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Mapping


def feature_collection(features: list[dict]) -> dict:
    return {"type": "FeatureCollection", "features": features}


def vehicle_feature(row: Mapping, *, now: datetime, stale_seconds: int = 20) -> dict:
    observed_at = row['observed_at']
    age_seconds = (now - observed_at).total_seconds()
    stale = age_seconds > stale_seconds or age_seconds < -10
    nearest_distance = row.get('distance_station_m')
    station_close = (
        row['status'] in {'DWELLING', 'TURNAROUND'}
        and nearest_distance is not None
        and float(nearest_distance) <= 50
    )
    station_name = row.get('current_station_display') if station_close else None
    if station_close and station_name is None:
        station_name = (f"Station #{row['direction_sequence']} (OSM {row['osm_node_id']})"
                        if row.get('direction_sequence') is not None else None)
    return {
        'type': 'Feature',
        'id': row['vehicle_id'],
        'geometry': {
            'type': 'Point',
            'coordinates': [float(row['observed_longitude']), float(row['observed_latitude'])],
        },
        'properties': {
            'vehicle_id': row['vehicle_id'],
            'line_id': row['line_id'],
            'trip_id': row['trip_id'],
            'osm_relation_id': row['osm_relation_id'],
            'observed_at': observed_at.isoformat(),
            'speed_kmh': float(row['speed_kmh']),
            'status': row['status'],
            'session_id': str(row['session_id']),
            'stale': stale,
            'age_seconds': round(max(0, age_seconds), 1),
            'at_station': station_close,
            'station_display': station_name,
            'nearest_station_distance_m': (
                round(float(nearest_distance), 1) if nearest_distance is not None else None
            ),
            'distance_along_m': (round(float(row['distance_along_m']), 1)
                                 if row.get('distance_along_m') is not None else None),
            'previous_station': row.get('previous_station_display'),
            'next_station': row.get('next_station_display'),
            'distance_to_next_m': (round(float(row['distance_to_next_m']), 1)
                                   if row.get('distance_to_next_m') is not None else None),
            'progress_source': 'simulator_odometry' if row.get('distance_along_m') is not None
                               else 'not_available',
            'source': 'simulated',
        },
    }


def station_feature(row: Mapping) -> dict:
    seq = int(row['direction_sequence'])
    return {
        'type': 'Feature',
        'geometry': {'type': 'Point', 'coordinates': [float(row['longitude']), float(row['latitude'])]},
        'properties': {
            'line_id': row['line_id'],
            'osm_relation_id': row['osm_relation_id'],
            'osm_node_id': row['osm_node_id'],
            'direction_sequence': seq,
            # tram.stations ne contient pas encore de nom de station officiel.
            'label': row.get('station_display') or f'Station #{seq} (OSM {row["osm_node_id"]})',
        },
    }
