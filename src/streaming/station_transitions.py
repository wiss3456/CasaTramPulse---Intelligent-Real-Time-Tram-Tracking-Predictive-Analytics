"""Construit les événements ARRIVAL/DEPARTURE à partir du vrai simulateur.

Les événements de passage sont des faits SIMULÉS, et non des déductions GPS.
Ils ne doivent pas être fournis comme indices du futur au modèle IA.
"""
from __future__ import annotations

from dataclasses import dataclass
import uuid


@dataclass(frozen=True)
class Snapshot:
    status: str
    trip_id: str
    relation_id: str


def snapshot(vehicle) -> Snapshot:
    return Snapshot(vehicle.status, vehicle.trip_id, vehicle.route.relation_id)


def event_from_transition(vehicle, before: Snapshot | None, *, session_id: uuid.UUID,
                          timestamp: str) -> dict | None:
    route = vehicle.route
    if not route.station_node_ids or not route.station_sequences:
        raise ValueError('Le reseau Gold doit contenir les ID des stations')

    if before is None:  # au démarrage d'une nouvelle session, départ de la station 0
        event_type, idx = 'DEPARTURE', 0
    elif vehicle.status == 'DWELLING' and before.status != 'DWELLING':
        event_type, idx = 'ARRIVAL', vehicle.station_target - 1
    elif vehicle.status == 'TURNAROUND' and before.status != 'TURNAROUND':
        event_type, idx = 'ARRIVAL', len(route.stations_m) - 1
    elif before.status == 'DWELLING' and vehicle.status == 'MOVING':
        event_type, idx = 'DEPARTURE', vehicle.station_target - 1
    elif before.status == 'TURNAROUND' and vehicle.status == 'MOVING':
        # Nouveau trajet, premier départ dans la direction opposée
        event_type, idx = 'DEPARTURE', 0
    else:
        return None
    if not 0 <= idx < len(route.stations_m):
        raise ValueError(f'Indice station hors limites : {vehicle.vehicle_id} {idx}')
    return {
        'event_id': str(uuid.uuid5(session_id, f'{vehicle.trip_id}:{event_type}:{idx}')),
        'session_id': str(session_id),
        'trip_id': vehicle.trip_id,
        'vehicle_id': vehicle.vehicle_id,
        'line_id': vehicle.line_id,
        'osm_relation_id': route.relation_id,
        'direction_sequence': route.station_sequences[idx],
        'osm_node_id': route.station_node_ids[idx],
        'event_type': event_type,
        'timestamp': timestamp,
        'distance_along_m': round(route.stations_m[idx], 3),
        'source': 'simulated',
    }
