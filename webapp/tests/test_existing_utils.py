from datetime import datetime, timedelta, timezone
from webapp.utils import vehicle_feature, station_feature, feature_collection

NOW = datetime(2026,12,7,19,0,tzinfo=timezone.utc)

def record(*, status='MOVING', age=3, dist=12.0):
    return {
      'vehicle_id':'T1-V001', 'session_id':'00000000-0000-0000-0000-000000000001',
      'line_id':'T1','trip_id':'T1-V001-TRIP00001','osm_relation_id':'4497427',
      'observed_at':NOW-timedelta(seconds=age),
      'observed_longitude':-7.61,'observed_latitude':33.59,
      'speed_kmh':12.4,'status':status,
      'osm_node_id':'12345','direction_sequence':6,'distance_station_m':dist,
    }

def test_active_not_at_station():
    f=vehicle_feature(record(),now=NOW)
    assert f['properties']['stale'] is False
    assert f['properties']['at_station'] is False
    assert f['geometry']['coordinates']==[-7.61,33.59]

def test_dwell_near_station():
    f=vehicle_feature(record(status='DWELLING',dist=3),now=NOW)
    assert f['properties']['at_station'] is True
    assert 'Station #6' in f['properties']['station_display']

def test_far_not_at_station():
    f=vehicle_feature(record(status='TURNAROUND',dist=150),now=NOW)
    assert f['properties']['at_station'] is False

def test_stale():
    f=vehicle_feature(record(age=40),now=NOW)
    assert f['properties']['stale'] is True

def test_station_feature():
    feature=station_feature({'line_id':'T2','osm_relation_id':'1','osm_node_id':'123',
                             'direction_sequence':3,'longitude':-7.6,'latitude':33.5})
    assert feature['properties']['label']=='Station #3 (OSM 123)'
    assert feature['geometry']['coordinates']==[-7.6,33.5]

def test_collection():
    assert feature_collection([])=={'type':'FeatureCollection','features':[]}
