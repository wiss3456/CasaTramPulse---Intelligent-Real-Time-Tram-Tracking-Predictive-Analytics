import pandas as pd
import pytest
from src.eta.evaluate import labeled_day


def test_only_future_arrival_same_trip_and_station():
    base = pd.Timestamp("2026-12-28", tz="UTC")
    row = dict(vehicle_id="a", trip_id="t", line_id="T1", osm_relation_id="4")
    gps = pd.DataFrame([dict(row, timestamp=base, next_osm_node_id="5",
                             distance_along_m=10., status="MOVING", speed_kmh=15.)])
    events = pd.DataFrame([{**row, "trip_id": trip, "osm_node_id": stop,
                            "event_type": "ARRIVAL",
                            "timestamp": base + pd.Timedelta(seconds=sec)}
                           for trip, stop, sec in [("t","5",0), ("x","5",1),
                                                   ("t","9",2), ("t","5",7), ("t","5",12)]])
    assert labeled_day(gps, events, "new").eta_seconds.tolist() == [7.]
    with pytest.raises(ValueError):
        labeled_day(gps, events.iloc[:3], "new")
