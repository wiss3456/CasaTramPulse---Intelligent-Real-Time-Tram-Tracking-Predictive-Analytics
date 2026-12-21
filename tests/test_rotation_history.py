"""Tests de l'étape 4D, indépendants des Parquet Gold."""
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from shapely.geometry import LineString
from shapely.ops import transform

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "simulation"))
from run_simulation import TO_METRIC
from fleet_rotation import load_pairs
from run_rotation_history import (simulate_day, initial_fleet, speed_factor,
                                  headway_minutes, noisy_gps)
import random


def fake_loader(line, relation):
    points = [(-7.6, 33.5), (-7.5984, 33.5)]
    if relation == "200":
        points.reverse()
    geometry = LineString(points)
    length = transform(TO_METRIC, geometry).length
    route = {"line_id": line, "osm_relation_id": relation,
             "geometry_wkt": geometry.wkt}
    stops = [{"osm_node_id": f"{relation}-{i}", "direction_sequence": i + 1,
              "projected_distance_m": distance}
             for i, distance in enumerate([0, length / 2, length])]
    return route, stops


def sample_pairs():
    return load_pairs([("T2", "100"), ("T2", "200")], fake_loader, 100)


def configure_test_parquet(monkeypatch):
    """Sans moteur Parquet local, valide la logique via un stockage temporaire Pickle.

    Dans le projet de l'utilisateur, pyarrow est utilisé normalement.
    """
    try:
        import pyarrow  # noqa: F401
    except ImportError:
        monkeypatch.setattr(pd.DataFrame, "to_parquet", lambda df, path, index=False: df.to_pickle(path))
        monkeypatch.setattr(pd, "read_parquet", lambda path: pd.read_pickle(path))


def test_weather_and_peak():
    assert speed_factor(8, "rain") < speed_factor(11, "rain")
    assert speed_factor(11, "clear") == 1
    assert headway_minutes(8, False) == 5
    assert headway_minutes(8, True) == 12


def test_stable_ids_and_sides():
    ps = sample_pairs()
    fleet = initial_fleet(ps, 1, {"T2-V001": 1})
    assert [x["vehicle_id"] for x in fleet] == ["T2-V001", "T2-V002"]
    assert fleet[0]["side"] == 1


def test_noise_reproducible():
    a = noisy_gps(-7.6, 33.5, 5, random.Random(2))
    b = noisy_gps(-7.6, 33.5, 5, random.Random(2))
    assert a == b
    assert a != (-7.6, 33.5)
    assert noisy_gps(-7.6, 33.5, 0, random.Random(2)) == (-7.6, 33.5)


def test_day_rotations_and_events(tmp_path, monkeypatch):
    configure_test_parquet(monkeypatch)
    summary, state = simulate_day(pairs=sample_pairs(), day=date(2026, 11, 16),
        hours=.20, max_trip_hours=1, turnaround_minutes=1, incident_rate=0,
        noise_m=0, out_root=tmp_path)
    d = tmp_path / "date=2026-11-16"
    gps = pd.read_parquet(d / "gps_positions.parquet")
    trips = pd.read_parquet(d / "vehicle_trips.parquet")
    events = pd.read_parquet(d / "station_events.parquet")
    assert summary["trips"] >= 2
    assert len(gps) == summary["gps_positions"]
    assert trips["trip_id"].is_unique
    assert set(trips["vehicle_id"]) == {"T2-V001", "T2-V002"}
    assert gps["source"].eq("simulated").all()
    assert (gps["observed_longitude"] == gps["true_longitude"]).all()
    assert len(events) > 0
    assert set(state) == {"T2-V001", "T2-V002"}


def test_next_day_reuses_same_vehicles(tmp_path, monkeypatch):
    configure_test_parquet(monkeypatch)
    pairs = sample_pairs()
    first, state = simulate_day(pairs=pairs, day=date(2026, 11, 16),
        hours=.12, max_trip_hours=1, incident_rate=0, noise_m=0, out_root=tmp_path)
    second, state2 = simulate_day(pairs=pairs, day=date(2026, 11, 17), fleet_state=state,
        hours=.12, max_trip_hours=1, incident_rate=0, noise_m=0, out_root=tmp_path)
    a = pd.read_parquet(tmp_path / "date=2026-11-16" / "vehicle_trips.parquet")
    b = pd.read_parquet(tmp_path / "date=2026-11-17" / "vehicle_trips.parquet")
    assert set(a.vehicle_id) == set(b.vehicle_id)
    assert not set(a.trip_id).intersection(b.trip_id)


def test_invalid_configuration(tmp_path):
    with pytest.raises(ValueError):
        simulate_day(pairs=sample_pairs(), day=date(2026, 11, 16), hours=0, out_root=tmp_path)
