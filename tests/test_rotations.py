"""Tests unitaires et d'integration synthetique : pas de dependance aux Parquet Gold."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from shapely.geometry import LineString
from shapely.ops import transform

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "simulation"))
from run_simulation import TO_METRIC
from fleet_rotation import (RotationConfig, load_pairs, make_fleet,
                            simulate_rotations, meters_between, check_rotations)


def sample_loader(line, relation):
    # Trace synthetique de 150 m dans un sens puis dans l'autre.
    points = [(-7.6, 33.5), (-7.5984, 33.5)]
    if relation == "200":
        points.reverse()
    geom = LineString(points)
    length = transform(TO_METRIC, geom).length
    stops = [{"osm_node_id": f"{relation}-{i}", "direction_sequence": i + 1,
              "projected_distance_m": pos}
             for i, pos in enumerate([0, length / 2, length])]
    route = {"line_id": line, "osm_relation_id": relation, "geometry_wkt": geom.wkt}
    return route, stops


def pairs():
    return load_pairs([("T2", "100"), ("T2", "200")], sample_loader, 100)


def test_valid_direction_pair():
    assert "T2" in pairs()
    assert meters_between((-7.6, 33.5), (-7.6, 33.5)) == pytest.approx(0)


def test_missing_opposite_direction():
    with pytest.raises(ValueError, match="2 directions"):
        load_pairs([("T2", "100")], sample_loader, 100)


def test_reject_disconnected_terminals():
    def bad_loader(line, relation):
        if relation == "200":
            route, stops = sample_loader(line, relation)
            route["geometry_wkt"] = LineString([(-7.3, 33.5), (-7.2984, 33.5)]).wkt
            return route, stops
        return sample_loader(line, relation)
    with pytest.raises(ValueError, match="terminus"):
        load_pairs([("T2", "100"), ("T2", "200")], bad_loader, 100)


def test_stable_fleet_ids():
    ts = datetime(2026, 11, 16, 8, tzinfo=timezone.utc)
    fleet = make_fleet(pairs(), ts, RotationConfig(vehicles_per_direction=2))
    assert [v["vehicle_id"] for v in fleet] == ["T2-V001", "T2-V002", "T2-V003", "T2-V004"]
    assert len({v["vehicle_id"] for v in fleet}) == 4


def test_rotations_reuse_vehicle_and_alternate_direction():
    start = datetime(2026, 11, 16, 8, tzinfo=timezone.utc)
    results = simulate_rotations(pairs(), start, start + timedelta(minutes=17),
                                 RotationConfig(turnaround_minutes=2, max_trip_hours=1))
    gps, events, trips, incidents, turns = results
    assert len(trips) >= 4
    same = [t for t in trips if t["vehicle_id"] == "T2-V001"]
    assert len(same) >= 2
    assert len({t["trip_id"] for t in same}) == len(same)
    assert same[0]["osm_relation_id"] != same[1]["osm_relation_id"]
    assert same[1]["departure_time"] - same[0]["arrival_time"] == timedelta(minutes=2)
    assert len(turns) > 0
    assert all(x["source"] == "simulated" for x in gps)
    assert len(events) > 0


def test_station_events_each_trip():
    start = datetime(2026, 11, 16, 8, tzinfo=timezone.utc)
    gps, events, trips, incidents, turns = simulate_rotations(
        pairs(), start, start + timedelta(minutes=9), RotationConfig(max_trip_hours=1))
    for trip in trips:
        if trip["trip_status"] == "COMPLETED":
            this = [e for e in events if e["trip_id"] == trip["trip_id"]]
            assert sum(e["event_type"] == "ARRIVAL" for e in this) == 2
            assert sum(e["event_type"] == "DEPARTURE" for e in this) == 2


def test_incidents_have_unique_trip_ids():
    start = datetime(2026, 11, 16, 8, tzinfo=timezone.utc)
    gps, events, trips, incidents, turns = simulate_rotations(
        pairs(), start, start + timedelta(minutes=18),
        RotationConfig(incident_rate=1, seed=23, max_trip_hours=1))
    assert incidents
    assert len({i["incident_id"] for i in incidents}) == len(incidents)
    assert {i["trip_id"] for i in incidents}.issubset({t["trip_id"] for t in trips})


def test_no_invalid_configuration():
    with pytest.raises(ValueError):
        RotationConfig(turnaround_minutes=-1).validate()
    with pytest.raises(ValueError):
        RotationConfig(incident_rate=2).validate()


def test_detect_backtracking():
    start = datetime(2026, 11, 16, 8, tzinfo=timezone.utc)
    gps, events, trips, incidents, turns = simulate_rotations(
        pairs(), start, start + timedelta(minutes=8), RotationConfig(max_trip_hours=1))
    target = next(t for t in trips if t["trip_status"] == "COMPLETED")
    observations = [r for r in gps if r["trip_id"] == target["trip_id"]]
    observations[-1]["distance_along_m"] = -4
    with pytest.raises(ValueError):
        check_rotations(pairs(), gps, events, trips, incidents, turns)
