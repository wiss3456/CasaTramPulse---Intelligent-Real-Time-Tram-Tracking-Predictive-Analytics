"""Comparaison de régressions ETA supervisées sur des données SIMULÉES.

Lecture du Parquet ETA 11.1 seulement. Ne modifie ni PostgreSQL, ni OSM, ni Gold.
Le modèle est sélectionné UNIQUEMENT par la MAE de validation.
Le test final est conservé pour la comparaison, jamais pour l'ajustement.
"""
from __future__ import annotations
import re
import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, OrdinalEncoder, StandardScaler

SEED = 42
NUMERIC = ['speed_kmh', 'distance_along_m', 'hour_utc', 'day_of_week_utc']
CATEGORICAL = ['line_id', 'osm_relation_id', 'next_osm_node_id', 'status']
FEATURES = NUMERIC + CATEGORICAL
NEW_FEATURES = ['remaining_distance_m', 'speed_mean_30s', 'speed_std_30s', 'acceleration_mps2', 'stop_duration_s']
REQUIRED = set(FEATURES) | {'run_id', 'trip_id', 'observed_at', 'arrival_at', 'eta_seconds'}
LEAKAGE_COLUMNS = ['arrival_at', 'eta_seconds', 'run_id', 'trip_id', 'vehicle_id', 'session_id', 'observed_at', 'service_date_utc']


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    missing = REQUIRED - set(df.columns)
    if missing:
        raise ValueError('Colonnes indispensables manquantes : ' + ', '.join(sorted(missing)))
    if df.empty:
        raise ValueError('Dataset ETA vide.')
    df = df.copy()
    df['observed_at'] = pd.to_datetime(df['observed_at'], utc=True, errors='raise')
    df['arrival_at'] = pd.to_datetime(df['arrival_at'], utc=True, errors='raise')
    df['eta_seconds'] = pd.to_numeric(df['eta_seconds'], errors='coerce')
    if df[['observed_at', 'arrival_at', 'trip_id', 'eta_seconds']].isna().any().any():
        raise ValueError('Valeurs nulles dans les colonnes essentielles (heures/trajet/ETA).')
    if not np.isfinite(df['eta_seconds'].to_numpy()).all() or (df['eta_seconds'] <= 0).any():
        raise ValueError('ETA nul, négatif ou non fini.')
    expected = (df['arrival_at'] - df['observed_at']).dt.total_seconds().to_numpy()
    if not np.allclose(expected, df['eta_seconds'].to_numpy(), rtol=0, atol=1e-5):
        raise ValueError('Incohérence des labels : eta_seconds != arrival_at - observed_at.')
    # Recalculer les caractéristiques temporelles depuis le GPS, pas depuis une arrivée future.
    df['hour_utc'] = df['observed_at'].dt.hour
    df['day_of_week_utc'] = df['observed_at'].dt.day_of_week
    df['service_date_utc'] = df['observed_at'].dt.strftime('%Y-%m-%d')
    for col in NUMERIC:
        df[col] = pd.to_numeric(df[col], errors='coerce').replace([np.inf, -np.inf], np.nan)
    for col in CATEGORICAL:
        df[col] = df[col].fillna('UNKNOWN').astype(str).replace('', 'UNKNOWN')
    # Assigner chaque trajet à la date de sa première position pour ne pas le couper.
    keys = ['run_id', 'trip_id']
    if 'session_id' in df.columns and df['session_id'].fillna('').astype(str).ne('').any():
        keys.insert(1, 'session_id')
    df['_trip_start'] = df.groupby(keys, dropna=False)['observed_at'].transform('min')
    df['_trip_date'] = df['_trip_start'].dt.strftime('%Y-%m-%d')
    # Si un trajet dépasse la date de coupure, le groupe reste entier.
    return df


def split_days(df: pd.DataFrame):
    dates = sorted(df['_trip_date'].unique())
    if len(dates) < 6:
        raise ValueError(f"Seulement {len(dates)} dates : utiliser le fichier --full (28 jours), pas --limit 5000.")
    n = len(dates)
    train_end = max(1, min(n - 2, math.floor(n * 0.70)))
    val_end = max(train_end + 1, min(n - 1, math.floor(n * 0.85)))
    train_days, val_days, test_days = dates[:train_end], dates[train_end:val_end], dates[val_end:]
    train = df[df['_trip_date'].isin(train_days)].copy()
    val = df[df['_trip_date'].isin(val_days)].copy()
    test = df[df['_trip_date'].isin(test_days)].copy()
    if min(len(train), len(val), len(test)) == 0:
        raise ValueError('Partitions train/validation/test vides.')
    keys = ['run_id', 'trip_id'] + (['session_id'] if 'session_id' in df.columns and df['session_id'].fillna('').astype(str).ne('').any() else [])
    def trips(d):
        return set(map(tuple, d[keys].fillna('').astype(str).to_numpy()))
    assert not(trips(train) & trips(val) or trips(train) & trips(test) or trips(val) & trips(test)), 'Trajet partagé !'
    return train, val, test, {
        'dates_unique_total': len(dates),
        'train_dates': [train_days[0], train_days[-1]],
        'validation_dates': [val_days[0], val_days[-1]],
        'test_dates': [test_days[0], test_days[-1]],
        'train_rows': len(train), 'validation_rows': len(val), 'test_rows': len(test),
    }


def build_baseline(train: pd.DataFrame) -> dict:
    # Ne prend aucune information de validation ni de test.
    gb = ['line_id', 'osm_relation_id', 'next_osm_node_id']
    return {
        'by_station': train.groupby(gb, dropna=False)['eta_seconds'].median().to_dict(),
        'by_line': train.groupby('line_id', dropna=False)['eta_seconds'].median().to_dict(),
        'overall': float(train['eta_seconds'].median()),
    }


def baseline_predict(df: pd.DataFrame, baseline: dict) -> np.ndarray:
    out = []
    for line, route, station in zip(df['line_id'], df['osm_relation_id'], df['next_osm_node_id']):
        v = baseline['by_station'].get((line, route, station))
        if v is None:
            v = baseline['by_line'].get(line, baseline['overall'])
        out.append(float(v))
    return np.asarray(out, dtype=float)


def ohe_preprocessor(*, ridge: bool = False) -> ColumnTransformer:
    num = Pipeline([
        ('imputer', SimpleImputer(strategy='median')),
        *([('scale', StandardScaler())] if ridge else []),
    ])
    cat = OneHotEncoder(handle_unknown='ignore', sparse_output=True)
    return ColumnTransformer([
        ('numeric', num, NUMERIC),
        ('categorical', cat, CATEGORICAL),
    ], sparse_threshold=1.0)


def hgb_preprocessor() -> ColumnTransformer:
    # HistGradientBoosting peut traiter chaque code de catégorie comme une catégorie
    # (non ordonnée) ; max_categories évite de dépasser max_bins.
    cat = Pipeline([
        ('imputer', SimpleImputer(strategy='most_frequent')),
        ('ordinal', OrdinalEncoder(handle_unknown='use_encoded_value', unknown_value=-1, max_categories=200)),
    ])
    return ColumnTransformer([
        ('numeric', SimpleImputer(strategy='median'), NUMERIC),
        ('categorical', cat, CATEGORICAL),
    ], sparse_threshold=0.0)


def build_models() -> dict:
    return {
        'Ridge': Pipeline([
            ('preprocessing', ohe_preprocessor(ridge=True)),
            ('regressor', Ridge(alpha=10, solver='lsqr')),
        ]),
        'RandomForest': Pipeline([
            ('preprocessing', ohe_preprocessor()),
            ('regressor', RandomForestRegressor(
                n_estimators=90, max_depth=15, min_samples_leaf=5,
                max_features=0.8, random_state=SEED, n_jobs=2,
            )),
        ]),
        'HistGradientBoosting': Pipeline([
            ('preprocessing', hgb_preprocessor()),
            ('regressor', HistGradientBoostingRegressor(
                max_iter=160, learning_rate=0.07, max_leaf_nodes=20,
                min_samples_leaf=25, l2_regularization=1.0,
                categorical_features=list(range(len(NUMERIC), len(FEATURES))),
                early_stopping=False, random_state=SEED,
            )),
        ]),
    }


def scores(y: np.ndarray, prediction: np.ndarray) -> dict:
    p = np.maximum(0, np.asarray(prediction, dtype=float))
    y = np.asarray(y, dtype=float)
    return {
        'MAE_s': round(float(mean_absolute_error(y, p)), 3),
        'RMSE_s': round(float(np.sqrt(mean_squared_error(y, p))), 3),
        'R2': round(float(r2_score(y, p)), 5) if len(y) > 1 else None,
        'MAE_min': round(float(mean_absolute_error(y, p)) / 60, 3),
    }


def run_comparison(df: pd.DataFrame, *, max_train_rows: int = 40000) -> dict:
    df = prepare(df)
    train, val, test, split = split_days(df)
    if max_train_rows < 0:
        raise ValueError('--max-train-rows doit être >= 0.')
    if max_train_rows and len(train) > max_train_rows:
        train_fit = train.sample(n=max_train_rows, random_state=SEED).copy()
    else:
        train_fit = train
    if len(train_fit) < 50:
        raise ValueError('Moins de 50 lignes pour entraîner les modèles.')
    print(f'Dataset={len(df):,} | Train={len(train):,} | Train utilisé={len(train_fit):,} | Val={len(val):,} | Test={len(test):,}', flush=True)
    baseline = build_baseline(train_fit)
    baseline_val = np.maximum(0, baseline_predict(val, baseline))
    baseline_test = np.maximum(0, baseline_predict(test, baseline))
    models = {'BaselineStation': baseline}
    val_predictions = {'BaselineStation': baseline_val}
    validation = {'BaselineStation': scores(val['eta_seconds'], baseline_val)}
    for name, model in build_models().items():
        print('Entraînement :', name, flush=True)
        model.fit(train_fit[FEATURES], train_fit['eta_seconds'])
        models[name] = model
        pred = np.maximum(0, model.predict(val[FEATURES]))
        val_predictions[name] = pred
        validation[name] = scores(val['eta_seconds'], pred)
        print(f"  MAE validation : {validation[name]['MAE_s']} s", flush=True)
    # Sélection sans lire le test.
    winner = min(validation, key=lambda name: validation[name]['MAE_s'])
    print('Meilleur modèle sur validation :', winner, flush=True)
    test_predictions = {'BaselineStation': baseline_test}
    final = {'BaselineStation': scores(test['eta_seconds'], baseline_test)}
    for name, model in models.items():
        if name == 'BaselineStation':
            continue
        p = np.maximum(0, model.predict(test[FEATURES]))
        test_predictions[name] = p
        final[name] = scores(test['eta_seconds'], p)
    table = pd.DataFrame([
        {
            'modele': name, 'MAE_validation_s': validation[name]['MAE_s'],
            'RMSE_validation_s': validation[name]['RMSE_s'],
            'R2_validation': validation[name]['R2'],
            'MAE_test_s': final[name]['MAE_s'],
            'RMSE_test_s': final[name]['RMSE_s'],
            'R2_test': final[name]['R2'],
            'selection_validation': (name == winner),
        }
        for name in models
    ]).sort_values('MAE_validation_s', ignore_index=True)
    by_line = {}
    for name, preds in test_predictions.items():
        by_line[name] = {}
        for line in sorted(test['line_id'].unique()):
            mask = test['line_id'].to_numpy() == line
            by_line[name][line] = scores(test.loc[mask, 'eta_seconds'].to_numpy(), preds[mask])
    predictions_example = test[['line_id', 'trip_id', 'observed_at', 'next_osm_node_id', 'eta_seconds']].head(100).copy()
    for name, preds in test_predictions.items():
        predictions_example[f'pred_{name}_s'] = np.round(preds[:100], 1)
    report = {
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
        'dataset_rows': len(df),
        'columns': [c for c in df.columns if not c.startswith('_')],
        'features': FEATURES, 'target': 'eta_seconds',
        'excluded_from_features': LEAKAGE_COLUMNS,
        'type': 'supervised_regression',
        'simulated_data_only': True,
        'train_fit_rows': len(train_fit),
        'split': split,
        'selected_by_validation_mae': winner,
        'validation': validation, 'test': final, 'test_by_line': by_line,
        'sklearn_version': sklearn.__version__,
        'notes': [
            'La baseline et les algorithmes apprennent uniquement sur train_fit.',
            'Le modèle est choisi via validation. Le test ne sert pas à ajuster ses hyperparamètres.',
            'arrival_at et eta_seconds ne sont pas des caractéristiques X.',
            (
            'Distance restante et variables temporelles incluses.'
            if 'remaining_distance_m' in FEATURES
            else 'Variables du modèle V1 sans enrichissement temporel.'
        ),
            'Les performances sont évaluées sur du GPS simulé, pas sur de vrais tramways.',
        ],
    }
    return {'report': report, 'ranking': table, 'models': models,
            'winner': winner, 'test_predictions': predictions_example}


def main() -> None:
    p = argparse.ArgumentParser(description='Benchmark ETA supervisé sur historique simulé')
    p.add_argument('--input', type=Path, default=None)
    p.add_argument('--features-v2', action='store_true', help='Utiliser les 5 nouvelles features V2 et produire des sorties V2')
    p.add_argument('--max-train-rows', type=int, default=40000,
                   help='Limite de lignes pour entraînement commun (0 = toutes, défaut 40000)')
    p.add_argument('--overwrite', action='store_true', help='Autoriser le remplacement des sorties du benchmark')
    p.add_argument(
        '--output-tag',
        type=str,
        default=None,
        help='Version des fichiers de sortie, exemple : v2_corrige'
    )
    args = p.parse_args()
    # Réutilise les mêmes fonctions d'entraînement ; V1 reste disponible sans --features-v2.
    if args.features_v2:
        global NUMERIC, FEATURES, REQUIRED
        NUMERIC = NUMERIC + NEW_FEATURES
        FEATURES = NUMERIC + CATEGORICAL
        REQUIRED = set(FEATURES) | {'run_id', 'trip_id', 'observed_at', 'arrival_at', 'eta_seconds'}
    if args.input is None:
        args.input = (
            Path('data/eta/eta_reference_28j_v1_features_v2.parquet')
            if args.features_v2
            else Path('data/eta/eta_reference_28j_v1_full.parquet')
        )

    if not args.input.is_file():
        p.error(
            f'Dataset introuvable : {args.input}'
        )

    # Definition de la version des fichiers de sortie
    suffix = args.output_tag or (
        'v2' if args.features_v2 else 'v1'
    )

    # Validation du nom de version
    if not re.fullmatch(r'[A-Za-z0-9_-]+', suffix):
        p.error(
            "Le tag doit contenir uniquement des lettres, "
            "des chiffres, des tirets ou des underscores."
        )

    # Protection du modele V1
    if args.features_v2 and suffix.lower() == 'v1':
        p.error(
            "Impossible d'utiliser le tag v1 avec les features V2."
        )
        args.input = (Path('data/eta/eta_reference_28j_v1_features_v2.parquet')
                      if args.features_v2 else Path('data/eta/eta_reference_28j_v1_full.parquet'))
    if not args.input.is_file():
        p.error(f'Dataset introuvable : {args.input} ; exécuter build_dataset.py --full.')
        suffix = args.output_tag or (
        'v2' if args.features_v2 else 'v1'
    )

    if not re.fullmatch(r'[A-Za-z0-9_-]+', suffix):
        p.error(
            "Le tag doit contenir uniquement des lettres, "
            "des chiffres, des tirets ou des underscores."
        )

    if args.features_v2 and suffix.lower() == 'v1':
        p.error("Impossible d'utiliser le tag v1 avec les features V2.")
    outs = [
        Path(f'models/eta/eta_best_multimodel_{suffix}.joblib'),
        Path(f'reports/eta/eta_models_comparison_{suffix}.csv'),
        Path(f'reports/eta/eta_models_comparison_{suffix}.json'),
        Path(f'reports/eta/eta_models_test_examples_{suffix}.csv'),
    ]
    existing = [str(path) for path in outs if path.exists()]
    if existing and not args.overwrite:
        p.error('Fichiers déjà présents ; pas d\'écrasement sans --overwrite : ' + ', '.join(existing))
    print('Lecture du dataset ETA (aucune écriture en base) :', args.input, flush=True)
    df = pd.read_parquet(args.input)
    results = run_comparison(df, max_train_rows=args.max_train_rows)
    results['report']['model_version'] = suffix

    results['report']['input_dataset'] = str(args.input)

    results['report']['feature_set'] = (
        'V2' if args.features_v2 else 'V1'
    )
    if args.features_v2:
        results['report']['notes'].append(
            'Attention : le test V1 a déjà été consulté ; les métriques V2 sur ce même test sont exploratoires. '
            'Une validation indépendante est nécessaire avant de conclure au gain de performance.'
        )
    for path in outs:
        path.parent.mkdir(parents=True, exist_ok=True)
    selected = results['winner']
    artifact = {
        'model_name': selected, 'model': results['models'][selected],
        'features': FEATURES, 'target': 'eta_seconds',
        'simulated_data_only': True, 'sklearn_version': sklearn.__version__,
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
    }
    joblib.dump(artifact, outs[0])
    results['ranking'].to_csv(outs[1], index=False)
    outs[2].write_text(json.dumps(results['report'], indent=2, ensure_ascii=False, default=str), encoding='utf-8')
    results['test_predictions'].to_csv(outs[3], index=False)
    print('\nCLASSEMENT (sélection par MAE validation) :', flush=True)
    print(results['ranking'].to_string(index=False), flush=True)
    print('\nFICHIERS :', *outs, sep='\n  ', flush=True)
    print('\nNOTE : modèles entraînés exclusivement sur données simulées.', flush=True)


if __name__ == '__main__':
    main()
