"""Contrat des événements de passage en station (simulation, jamais 'officiel')."""
from __future__ import annotations

from datetime import datetime
import math
import uuid


def validate_station_event(payload: dict) -> dict:
    keys = ('event_id', 'session_id', 'trip_id', 'vehicle_id', 'line_id',
            'osm_relation_id', 'direction_sequence', 'osm_node_id',
            'event_type', 'timestamp', 'distance_along_m', 'source')
    if not isinstance(payload, dict) or any(key not in payload for key in keys):
        raise ValueError('Message station JSON incomplet')
    item = dict(payload)
    item['event_id'] = uuid.UUID(str(item['event_id']))
    item['session_id'] = uuid.UUID(str(item['session_id']))
    item['timestamp'] = datetime.fromisoformat(str(item['timestamp']).replace('Z', '+00:00'))
    if item['timestamp'].tzinfo is None:
        raise ValueError('Horodatage sans fuseau')
    if item['line_id'] not in {'T1', 'T2', 'T3', 'T4'}:
        raise ValueError('Ligne inconnue')
    if item['event_type'] not in {'ARRIVAL', 'DEPARTURE'}:
        raise ValueError('Type de passage inconnu')
    if item['source'] != 'simulated':
        raise ValueError('Source inattendue')
    for key in ('trip_id', 'vehicle_id', 'osm_relation_id', 'osm_node_id'):
        if not isinstance(item[key], str) or not item[key].strip():
            raise ValueError(f'{key} vide')
    item['direction_sequence'] = int(item['direction_sequence'])
    if item['direction_sequence'] < 0:
        raise ValueError('Indice de station invalide')
    item['distance_along_m'] = float(item['distance_along_m'])
    if not math.isfinite(item['distance_along_m']) or item['distance_along_m'] < 0:
        raise ValueError('Chainage invalide')
    return item
