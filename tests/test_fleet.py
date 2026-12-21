"""Tests legers sans fichiers Gold reels."""
import sys
from pathlib import Path
import pandas as pd
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'simulation'))
from run_fleet import build_fleet_schedule, valid_directions
from datetime import datetime, timezone


def test_valid_directions_filter_and_deduplicate():
    df = pd.DataFrame([
        {'line_id': 'T2', 'osm_relation_id': 100, 'simulation_status': 'VALID'},
        {'line_id': 'T2', 'osm_relation_id': 100, 'simulation_status': 'VALID'},
        {'line_id': 'T2', 'osm_relation_id': 101, 'simulation_status': 'REVIEW'},
        {'line_id': 'T1', 'osm_relation_id': 99, 'simulation_status': 'VALID'},
    ])
    assert valid_directions(df, {'T2'}) == [('T2', '100')]


def test_unique_vehicle_ids_and_staggered_start():
    now = datetime(2026, 11, 16, tzinfo=timezone.utc)
    tasks = build_fleet_schedule([('T2','100'),('T2','101')], 2, now, 300)
    assert len(tasks) == 4
    assert len({t['vehicle_id'] for t in tasks}) == 4
    assert (tasks[1]['departure_time'] - tasks[0]['departure_time']).total_seconds() == 300


def test_invalid_count_rejected():
    with pytest.raises(ValueError):
        build_fleet_schedule([('T1','1')], 0, datetime.now(timezone.utc), 300)
