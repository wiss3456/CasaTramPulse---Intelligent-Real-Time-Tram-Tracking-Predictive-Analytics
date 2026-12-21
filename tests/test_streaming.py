
from __future__ import annotations

from datetime import datetime, timezone
import random
import uuid

import pytest
from shapely.geometry import LineString
from shapely.ops import transform

from src.streaming.contracts import validate
from src.streaming.live_simulator import Route, Vehicle, _TO_METRIC, make_fleet


def sample_event():
    return {
        'event_id': str(uuid.uuid4()), 'session_id': str(uuid.uuid4()),
        'vehicle_id': 'T2-V001', 'trip_id': 'T2-V001-TRIP00001',
        'line_id': 'T2', 'osm_relation_id': '8275661',
        'timestamp': datetime.now(timezone.utc).isoformat(),
        'longitude': -7.61, 'latitude': 33.58,
        'speed_kmh': 25, 'status': 'MOVING', 'source': 'simulated',
    }


def test_validation_accepted():
    event = validate(sample_event())
    assert event['line_id'] == 'T2'
    assert isinstance(event['event_id'], uuid.UUID)
    assert event['timestamp'].tzinfo is not None


@pytest.mark.parametrize('name,value', [
    ('latitude', 95), ('speed_kmh', -5), ('longitude', 200),
    ('source', 'official'), ('line_id', 'T9'),
])
def test_invalid_payload(name, value):
    event = sample_event()
    event[name] = value
    with pytest.raises(ValueError):
        validate(event)


def make_route(line, relation):
    metric = transform(_TO_METRIC, LineString([(-7.61, 33.58), (-7.608, 33.58)]))
    length = metric.length
    return Route(line, relation, metric, (0, length/2, length))


def test_fleet_eight_vehicles():
    routes = {line: (make_route(line, str(i * 2)), make_route(line, str(i * 2 + 1)))
              for i, line in enumerate(('T1', 'T2', 'T3', 'T4'))}
    fleet = make_fleet(routes)
    assert len(fleet) == 8
    assert len({v.vehicle_id for v in fleet}) == 8


def test_vehicle_stops_and_turns():
    routes = (make_route('T2', '100'), make_route('T2', '101'))
    vehicle = Vehicle('T2-V001', 'T2', routes, random.Random(1))
    for _ in range(30):
        vehicle.tick(5)
        if vehicle.status == 'DWELLING':
            break
    assert vehicle.status == 'DWELLING'
    assert vehicle.speed_kmh == 0
    vehicle.tick(30)
    assert vehicle.status == 'MOVING'
    for _ in range(30):
        vehicle.tick(5)
        if vehicle.status == 'TURNAROUND':
            break
    assert vehicle.status == 'TURNAROUND'
    vehicle.tick(120)
    assert vehicle.side == 1
    assert vehicle.trip_number == 2
    lon, lat = vehicle.observed_position(0)
    assert -8 < lon < -7 and 33 < lat < 34
