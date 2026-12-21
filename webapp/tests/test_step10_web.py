from datetime import datetime, timezone
import csv
import json
import uuid
from webapp.station_names import load_station_names, display_station
from webapp.utils import vehicle_feature

SESSION = uuid.UUID('11111111-2222-3333-4444-555555555555')
NOW = datetime(2026, 12, 7, 20, 0, tzinfo=timezone.utc)


def test_station_names_mapping(tmp_path):
    path = tmp_path / 'reference_stations.csv'
    with path.open('w', encoding='utf-8', newline='') as out:
        writer = csv.DictWriter(out, fieldnames=['line_id','reference_name','osm_coordinate_points_json'])
        writer.writeheader()
        writer.writerow({'line_id':'T1','reference_name':'Casa Voyageurs',
                         'osm_coordinate_points_json': json.dumps([
                             {'osm_relation_id':'4497427','osm_node_id':'n2'}])})
    names = load_station_names(path)
    assert display_station(names,'T1','4497427','n2',2) == 'Casa Voyageurs'
    assert display_station(names,'T1','4497427','not-known',3) == 'Station #3 (OSM not-known)'


def test_enriched_vehicle_feature():
    row = {
      'vehicle_id':'T1-V001','session_id':SESSION,'line_id':'T1',
      'trip_id':'trip1','osm_relation_id':'4497427','observed_at':NOW,
      'observed_longitude':-7.61,'observed_latitude':33.59,
      'speed_kmh':12.5,'status':'MOVING',
      'distance_station_m':None,'distance_along_m':1250.,
      'previous_station_display':'Station A','next_station_display':'Station B',
      'distance_to_next_m':550.,
    }
    p = vehicle_feature(row, now=NOW)['properties']
    assert p['next_station'] == 'Station B'
    assert p['previous_station'] == 'Station A'
    assert p['distance_to_next_m'] == 550.0
    assert p['progress_source'] == 'simulator_odometry'
