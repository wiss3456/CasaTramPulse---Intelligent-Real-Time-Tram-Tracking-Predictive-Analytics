"""Tests synthétiques indépendants des fichiers Gold et de Parquet."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import pytest
from shapely.geometry import LineString

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "simulation"))
from run_simulation import Settings, prepare_route, gps_at, simulate_vehicle, validate_outputs


def fixture_route():
    geom = LineString([(-7.6, 33.5), (-7.595, 33.5)])
    route = {"line_id": "T2", "osm_relation_id": "123", "geometry_wkt": geom.wkt}
    # Environ 460 m (longueur exacte fournie par prepare_route).
    from run_simulation import transform, TO_METRIC
    length = transform(TO_METRIC, geom).length
    stops = [
        {"osm_node_id": "A", "direction_sequence": 1, "projected_distance_m": 0.0},
        {"osm_node_id": "B", "direction_sequence": 2, "projected_distance_m": length / 2},
        {"osm_node_id": "C", "direction_sequence": 3, "projected_distance_m": length},
    ]
    return route, stops


def run_test(incident=False):
    route, stops = fixture_route()
    start = datetime(2026, 11, 13, 8, tzinfo=timezone.utc)
    return simulate_vehicle(route, stops, "T2-001", start, start + timedelta(minutes=25),
                            Settings(), inject_incident=incident)


def test_route_stops_order_required():
    route, stops = fixture_route()
    stops[1]["projected_distance_m"] = -2
    with pytest.raises(ValueError, match="ordre"):
        prepare_route(route, stops)


def test_position_at_start():
    route, stops = fixture_route()
    metric, _ = prepare_route(route, stops)
    lon, lat = gps_at(metric, 0)
    assert lon == pytest.approx(-7.6, abs=1e-6)
    assert lat == pytest.approx(33.5, abs=1e-6)


def test_simulated_trip_completes_and_stops():
    gps, events, trip, incidents = run_test()
    assert trip["trip_status"] == "COMPLETED"
    assert [e["event_type"] for e in events] == ["DEPARTURE", "ARRIVAL", "DEPARTURE", "ARRIVAL"]
    assert len(gps) > 10
    assert not incidents
    assert not validate_outputs(gps, events, [trip], incidents)


def test_incident_is_labeled_and_reproducible():
    a = run_test(incident=True)
    b = run_test(incident=True)
    assert a == b
    gps, events, trip, incidents = a
    assert len(incidents) == 1
    assert incidents[0]["incident_type"] == "UNEXPECTED_STOP"
    assert trip["trip_status"] == "COMPLETED"
    assert not validate_outputs(gps, events, [trip], incidents)


def test_negative_speed_or_backtracking_fails_validation():
    gps, events, trip, incidents = run_test()
    gps[1]["speed_kmh"] = -1
    assert validate_outputs(gps, events, [trip], incidents)


def test_bad_time_window_rejected():
    route, stops = fixture_route()
    start = datetime(2026, 11, 13, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="Fin"):
        simulate_vehicle(route, stops, "T2-001", start, start, Settings())


def test_slowdown_has_ground_truth():
    route, stops = fixture_route()
    start = datetime(2026, 11, 13, 8, tzinfo=timezone.utc)
    gps, events, trip, incidents = simulate_vehicle(
        route, stops, "T2-002", start, start + timedelta(minutes=25), Settings(),
        inject_incident=True, incident_kind="SLOWDOWN")
    assert len(incidents) == 1
    assert incidents[0]["incident_type"] == "SLOWDOWN"
    assert incidents[0]["end_time"] > incidents[0]["start_time"]
    assert trip["trip_status"] == "COMPLETED"
