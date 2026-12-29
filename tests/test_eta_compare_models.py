"""Tests sur données purement synthétiques ; pas de connexion à PostgreSQL."""
import importlib.util
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / 'src' / 'eta' / 'train_compare_models.py'
spec = importlib.util.spec_from_file_location('eta_benchmark', SRC)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)


def synthetic_data(days=9, trips_per_day=3, rows_per_trip=6):
    records = []
    base = pd.Timestamp('2026-11-01', tz='UTC')
    for d in range(days):
        for t in range(trips_per_day):
            for i in range(rows_per_trip):
                observed = base + pd.Timedelta(days=d, hours=t, seconds=10*i)
                eta = 220 - 10*i + 15*t + d
                records.append({
                    'run_id': 'reference_28j_v1', 'trip_id': f'trip-{d}-{t}',
                    'vehicle_id': f'veh-{t}', 'line_id': f'T{1+t%4}',
                    'osm_relation_id': f'route-{t%2}', 'status': 'MOVING',
                    'session_id': '', 'observed_at': observed,
                    'speed_kmh': 18 + t + i, 'distance_along_m': 250*i,
                    'next_osm_node_id': f'stop-{t}',
                    'arrival_at': observed + pd.Timedelta(seconds=eta),
                    'eta_seconds': float(eta), 'hour_utc': observed.hour,
                    'day_of_week_utc': observed.dayofweek,
                    'service_date_utc': observed.strftime('%Y-%m-%d'),
                })
    return pd.DataFrame(records)


def test_split_without_trip_overlap():
    df = module.prepare(synthetic_data())
    train, val, test, summary = module.split_days(df)
    assert min(len(train), len(val), len(test)) > 0
    train_t = set(train['trip_id']); val_t = set(val['trip_id']); test_t = set(test['trip_id'])
    assert not (train_t & val_t or train_t & test_t or val_t & test_t)
    assert summary['train_rows'] + summary['validation_rows'] + summary['test_rows'] == len(df)


def test_no_future_or_identifiers_in_features():
    assert 'eta_seconds' not in module.FEATURES
    assert 'arrival_at' not in module.FEATURES
    assert 'trip_id' not in module.FEATURES
    assert 'vehicle_id' not in module.FEATURES


def test_models_fit_and_compare_on_synthetic():
    # Fit intégral des modèles sur un petit jeu indépendant, sans PostgreSQL.
    results = module.run_comparison(synthetic_data(), max_train_rows=0)
    assert len(results['ranking']) == 4
    assert set(results['ranking']['modele']) == {'BaselineStation','Ridge','RandomForest','HistGradientBoosting'}
    for metric in ['MAE_validation_s', 'RMSE_validation_s', 'MAE_test_s', 'RMSE_test_s']:
        assert np.isfinite(results['ranking'][metric]).all()
    assert results['winner'] in results['models']
    assert sum(results['ranking']['selection_validation']) == 1


def test_label_integrity_checked():
    df = synthetic_data()
    df.loc[0, 'eta_seconds'] = 1.0
    with pytest.raises(ValueError, match='Incohérence'):
        module.prepare(df)
def test_eta_temporal_features_microseconds():
    """
    Vérifie les calculs temporels avec des timestamps
    stockés en microsecondes.
    """
    from src.eta.build_dataset import enrich

    timestamps = pd.date_range(
        start="2026-11-16 08:00:00",
        periods=6,
        freq="10s",
        tz="UTC"
    ).as_unit("us")

    df = pd.DataFrame({
        "run_id": ["test_run"] * 6,
        "trip_id": ["trip_001"] * 6,
        "vehicle_id": ["T1-V001"] * 6,
        "line_id": ["T1"] * 6,
        "session_id": ["session_001"] * 6,
        "osm_relation_id": ["4497427"] * 6,
        "next_osm_node_id": ["2235605654"] * 6,
        "observed_at": timestamps,
        "speed_kmh": [0, 28.8, 0, 0, 0, 0],
        "distance_along_m": [100, 140, 180, 180, 180, 180],
        "eta_seconds": [100, 90, 80, 70, 60, 50],
        "arrival_at": [
            timestamps[0] + pd.Timedelta(seconds=100)
        ] * 6
    })

    gold = pd.DataFrame({
        "osm_relation_id": ["4497427"],
        "osm_node_id": ["2235605654"],
        "projected_distance_m": [500.0],
        "validation_status": ["VALID"]
    })

    result, report = enrich(df, gold)

    # Conservation des observations
    assert len(result) == 6

    # Accélération de 0 à 28.8 km/h en 10 secondes
    assert result.loc[1, "acceleration_mps2"] == pytest.approx(0.8)

    # Décélération de 28.8 à 0 km/h
    assert result.loc[2, "acceleration_mps2"] == pytest.approx(-0.8)

    # Durée d'arrêt entre la seconde 20 et la seconde 50
    assert result.loc[5, "stop_duration_s"] == pytest.approx(30.0)

    # Fenêtre temporelle glissante de 30 secondes
    assert result.loc[5, "speed_mean_30s"] == pytest.approx(0.0)

    # Distance restante
    assert result.loc[0, "remaining_distance_m"] == pytest.approx(400.0)

    # Couverture géographique
    assert report["remaining_distance_coverage_pct"] == 100.0
