"""Contrat de donnees GPS en streaming (sans effet de bord)."""
from __future__ import annotations

from datetime import datetime
import math
import uuid

def validate(event: dict) -> dict:
    required = ('event_id', 'session_id', 'vehicle_id', 'trip_id', 'line_id',
                'osm_relation_id', 'timestamp', 'longitude', 'latitude',
                'speed_kmh', 'status', 'source')
    if not isinstance(event, dict) or any(k not in event for k in required):
        raise ValueError('Message JSON incomplet')
    data = dict(event)
    data['event_id'] = uuid.UUID(str(data['event_id']))
    data['session_id'] = uuid.UUID(str(data['session_id']))
    data['timestamp'] = datetime.fromisoformat(str(data['timestamp']).replace('Z', '+00:00'))
    if data['timestamp'].tzinfo is None:
        raise ValueError('Timestamp sans fuseau horaire')
    for key in ('longitude', 'latitude', 'speed_kmh'):
        data[key] = float(data[key])
        if not math.isfinite(data[key]):
            raise ValueError(f'{key} non fini')
    if not (-180 <= data['longitude'] <= 180 and -90 <= data['latitude'] <= 90):
        raise ValueError('Coordonnees GPS invalides')
    if not 0 <= data['speed_kmh'] <= 100:
        raise ValueError('Vitesse GPS invalide')
    if data['line_id'] not in {'T1', 'T2', 'T3', 'T4'} or data['source'] != 'simulated':
        raise ValueError('Ligne ou provenance invalide')
    for name in ('vehicle_id', 'trip_id', 'osm_relation_id', 'status'):
        if not isinstance(data[name], str) or not data[name].strip():
            raise ValueError(f'Champ {name} vide')
    return data

