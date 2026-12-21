import sys
from pathlib import Path
from datetime import date
import pandas as pd
import pytest

MODULE = Path(__file__).resolve().parents[1] / 'src' / 'gps_pipeline'
sys.path.insert(0,str(MODULE))
from ingest_bronze import validate_folder_name, normalize


def sample():
    return pd.DataFrame([dict(trip_id='trip1',vehicle_id='T2-V001',line_id='T2',osm_relation_id='8275661',
        timestamp='2026-11-16T08:00:00Z',longitude=-7.6,latitude=33.5,speed_kmh=20,
        distance_along_m=100,source='simulated')])

def test_good_row():
    rows=normalize(sample(),'test_run',date(2026,11,16))
    assert len(rows)==1 and rows[0][0]=='test_run' and rows[0][8]==-7.6

def test_missing_column_rejected():
    with pytest.raises(ValueError,match='manquantes'):
        normalize(sample().drop(columns='source'),'r',date(2026,11,16))

def test_null_speed_preserved_in_bronze():
    frame=sample(); frame.loc[0,'speed_kmh']=None
    assert normalize(frame,'r',date(2026,11,16))[0][12] is None

def test_bad_name():
    with pytest.raises(ValueError):validate_folder_name('../reference')

def test_duplicate_rows_preserved_in_bronze():
    rows=normalize(pd.concat([sample(),sample()],ignore_index=True),'r',date(2026,11,16))
    assert rows[0][2]==0 and rows[1][2]==1
