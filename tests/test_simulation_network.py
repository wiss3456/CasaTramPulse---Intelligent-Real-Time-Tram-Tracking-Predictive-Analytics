"""Tests unitaires indépendants des données réelles et du stockage Parquet."""


from pathlib import Path
import sys

import pytest
from shapely.geometry import LineString, MultiLineString

# Racine du projet CasaTram AI
ROOT = Path(__file__).resolve().parents[1]

# Dossier contenant les modules Python à tester
MODULE = ROOT / "src" / "gold" / "simulation_network"

sys.path.insert(0, str(MODULE))

from build_direction_paths import assemble_route
from project_stations import choose_monotonic, projection_candidates
from build_interstation_paths import extract_section
from positioning import position_at_distance



def segment(seq,start,end):
    return {"line_id":"T2","osm_relation_id":"1","direction":"forward",
            "segment_sequence":str(seq),"start_longitude":str(start[0]),"start_latitude":str(start[1]),
            "end_longitude":str(end[0]),"end_latitude":str(end[1]),"osm_way_id":"33", "segment_id":str(seq)}


def test_contiguous_segments():
    s=assemble_route([segment(1,(-7.6,33.5),(-7.599,33.5)),segment(2,(-7.599,33.5),(-7.598,33.5))])
    assert s['geometry_status']=='VALID' and s['gap_count']==0


def test_gap_is_not_filled():
    s=assemble_route([segment(1,(-7.6,33.5),(-7.599,33.5)),segment(2,(-7.598,33.5),(-7.597,33.5))])
    assert s['geometry_status']=='REVIEW' and s['gap_count']==1
    assert 'MULTILINESTRING' in s['geometry_wkt']


def test_duplicate_segment_reported():
    s=assemble_route([segment(1,(-7.6,33.5),(-7.6,33.5)),segment(2,(-7.6,33.5),(-7.599,33.5))])
    assert s['geometry_status']=='REVIEW'


def test_monotonic_dynamic_programming():
    selected,good=choose_monotonic([
        [{'measure':10.,'distance':0.}],
        [{'measure':9.,'distance':0.},{'measure':20.,'distance':2.}],
        [{'measure':30.,'distance':0.}]])
    assert good and [x['measure'] for x in selected]==[10,20,30]


def test_no_feasible_projection():
    selected,good=choose_monotonic([[{'measure':20.,'distance':0.}],[{'measure':10.,'distance':0.}]])
    assert not good and selected==[]


def test_extract_section_uses_route():
    line=LineString([(0,0),(100,0),(100,100)])
    section=extract_section(line,50,150)
    assert abs(section.length-100)<1e-8 and len(section.coords)==3


def test_reversed_interstation_rejected():
    with pytest.raises(ValueError):extract_section(LineString([(0,0),(10,0)]),8,3)


def test_positioning_rejects_disconnected_geometry():
    with pytest.raises(ValueError):position_at_distance(MultiLineString([[(0,0),(0.1,0)],[(1,1),(1.1,1)]]).wkt,2.)


def test_positioning_rejects_out_of_bounds():
    wkt=LineString([(-7.6,33.5),(-7.599,33.5)]).wkt
    with pytest.raises(ValueError):position_at_distance(wkt,-1)
    with pytest.raises(ValueError):position_at_distance(wkt,float('nan'))


def test_positioning_valid():
    wkt=LineString([(-7.6,33.5),(-7.599,33.5)]).wkt
    lon,lat=position_at_distance(wkt,0)
    assert abs(lon+7.6)<1e-6 and abs(lat-33.5)<1e-6


def test_small_gap_not_silently_connected():
    # Points distincts, distants d'environ 0,1 m : toujours REVIEW.
    s=assemble_route([segment(1,(-7.6,33.5),(-7.599,33.5)),
                      segment(2,(-7.599,33.500001),(-7.598,33.5))])
    assert s['geometry_status']=='REVIEW' and s['gap_count']==1
