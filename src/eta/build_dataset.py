"""CasaTram AI — étape 11.1 : création des labels ETA depuis PostgreSQL.

Lecture seule : tram.gps_positions + tram.station_events.
Pas de modification des tables, du réseau Gold ou des volumes Docker.

Exemple :
    python src/eta/build_dataset.py --limit 5000
    python src/eta/build_dataset.py --full
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import psycopg

GPS_TABLE = "tram.gps_positions"
EVENT_TABLE = "tram.station_events"
REQUIRED_GPS = {
    "run_id", "trip_id", "vehicle_id", "line_id", "observed_at",
    "speed_kmh", "distance_along_m", "next_osm_node_id",
}
REQUIRED_EVENTS = {
    "run_id", "trip_id", "osm_node_id", "event_type", "occurred_at",
}
OPTIONAL_MATCH = ("session_id", "vehicle_id", "osm_relation_id")

# Chemins par défaut pour l'enrichissement ETA (étape 11.3)
DEFAULT_INPUT = Path("data/eta/eta_reference_28j_v1_full.parquet")
DEFAULT_STOPS = Path("data/gold/simulation_network/projected_stops.parquet")
DEFAULT_OUTPUT = Path("data/eta/eta_reference_28j_v1_features_v2.parquet")
DEFAULT_REPORT = Path("reports/eta/eta_feature_engineering_v2.json")


def get_columns(conn: psycopg.Connection, table: str) -> set[str]:
    schema, name = table.split(".")
    rows = conn.execute(
        """SELECT column_name FROM information_schema.columns
           WHERE table_schema = %s AND table_name = %s""",
        (schema, name),
    ).fetchall()
    return {row[0] for row in rows}


def build_query(gps_cols: set[str], events_cols: set[str], full: bool) -> str:
    absent_gps = REQUIRED_GPS - gps_cols
    absent_events = REQUIRED_EVENTS - events_cols
    if absent_gps or absent_events:
        raise ValueError(
            "Colonnes manquantes. "
            f"GPS: {sorted(absent_gps)} ; événements: {sorted(absent_events)}. "
            "Compare avec le schéma réel avant d'adapter le script."
        )

    # Les jointures sur session/rame/direction n'ont lieu que si les deux tables les ont.
    extra_conditions = "\n".join(
        f"AND s.{col} = p.{col}"
        for col in OPTIONAL_MATCH
        if col in gps_cols and col in events_cols
    )
    optional_output = {
        "osm_relation_id": "COALESCE(p.osm_relation_id::text, '')" if "osm_relation_id" in gps_cols else "''::text",
        "session_id": "COALESCE(p.session_id::text, '')" if "session_id" in gps_cols else "''::text",
        "status": "COALESCE(p.status::text, '')" if "status" in gps_cols else "''::text",
    }
    source_filter = "AND p.source = 'simulated'" if "source" in gps_cols else ""
    limit_sql = "" if full else "LIMIT %s"
    return f"""
        SELECT
            p.run_id::text AS run_id,
            p.trip_id::text AS trip_id,
            p.vehicle_id::text AS vehicle_id,
            p.line_id::text AS line_id,
            {optional_output['osm_relation_id']} AS osm_relation_id,
            {optional_output['session_id']} AS session_id,
            {optional_output['status']} AS status,
            p.observed_at AS observed_at,
            p.speed_kmh::double precision AS speed_kmh,
            p.distance_along_m::double precision AS distance_along_m,
            p.next_osm_node_id::text AS next_osm_node_id,
            arrival.occurred_at AS arrival_at,
            EXTRACT(EPOCH FROM (arrival.occurred_at - p.observed_at))::double precision
                AS eta_seconds
        FROM {GPS_TABLE} AS p
        JOIN LATERAL (
            SELECT s.occurred_at
            FROM {EVENT_TABLE} AS s
            WHERE s.run_id = p.run_id
              AND s.trip_id = p.trip_id
              AND s.osm_node_id = p.next_osm_node_id
              AND s.event_type = 'ARRIVAL'
              AND s.occurred_at > p.observed_at
              {extra_conditions}
            ORDER BY s.occurred_at
            LIMIT 1
        ) AS arrival ON TRUE
        WHERE p.run_id = %s
          AND p.trip_id IS NOT NULL
          AND p.next_osm_node_id IS NOT NULL
          AND p.distance_along_m IS NOT NULL
          AND p.observed_at IS NOT NULL
          {source_filter}
        ORDER BY p.observed_at, p.trip_id
        {limit_sql}
    """


def append_derived_columns(df: pd.DataFrame) -> pd.DataFrame:
    df["observed_at"] = pd.to_datetime(df["observed_at"], utc=True)
    df["arrival_at"] = pd.to_datetime(df["arrival_at"], utc=True)
    df["eta_seconds"] = pd.to_numeric(df["eta_seconds"], errors="raise")
    df["hour_utc"] = df["observed_at"].dt.hour.astype("int16")
    df["day_of_week_utc"] = df["observed_at"].dt.day_of_week.astype("int16")
    df["service_date_utc"] = df["observed_at"].dt.strftime("%Y-%m-%d")
    return df


# --- Etape 11.3 : enrichissement optionnel du Parquet ETA (sans PostgreSQL) ---
NEW_FEATURES = ['remaining_distance_m', 'speed_mean_30s', 'speed_std_30s',
                'acceleration_mps2', 'stop_duration_s']


def prepare_stops(gold: pd.DataFrame) -> pd.DataFrame:
    required = {'osm_relation_id', 'osm_node_id', 'projected_distance_m'}
    missing = required - set(gold.columns)
    if missing:
        raise ValueError(f'Gold projected_stops sans colonnes requises : {sorted(missing)}')
    s = gold.copy()
    # Ne pas faire confiance aux projections non validées.
    if 'validation_status' in s.columns:
        s = s[s['validation_status'].astype(str).str.upper() == 'VALID'].copy()
    for c in ('osm_relation_id', 'osm_node_id'):
        s[c] = s[c].astype('string').str.strip()
    s['projected_distance_m'] = pd.to_numeric(s['projected_distance_m'], errors='coerce')
    s = s[np.isfinite(s['projected_distance_m']) & s['projected_distance_m'].ge(0)].copy()
    keys = ['osm_relation_id', 'osm_node_id']
    # Un même couple relation/station peut indiquer 2 branches différentes :
    # ne pas lui attribuer arbitrairement une distance !
    distinct_distances = s.groupby(keys, dropna=False)['projected_distance_m'].nunique(dropna=True)
    ambiguous = distinct_distances[distinct_distances > 1]
    if len(ambiguous):
        example = list(ambiguous.index[:3])
        raise ValueError(f'Stations avec projections multiples sur la même direction : {example}. Résoudre dans Gold avant de calculer des distances.')
    return (s[keys + ['projected_distance_m']]
            .drop_duplicates(subset=keys, keep='first')
            .rename(columns={'projected_distance_m': 'station_chainage_m',
                             'osm_node_id': 'next_osm_node_id'}))


def enrich(df: pd.DataFrame, gold: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    required = {'run_id','trip_id','vehicle_id','observed_at','speed_kmh',
                'distance_along_m','next_osm_node_id','osm_relation_id','eta_seconds','arrival_at'}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f'Dataset ETA V1 : colonnes manquantes : {sorted(missing)}')
    data = df.copy().reset_index(drop=True)
    data['observed_at'] = pd.to_datetime(data['observed_at'], utc=True, errors='raise')
    if data['observed_at'].isna().any():
        raise ValueError('observed_at contient des timestamps manquants.')
    for c in ('run_id', 'trip_id', 'vehicle_id', 'osm_relation_id', 'next_osm_node_id'):
        data[c] = data[c].astype('string').fillna('').str.strip()
    if (data['trip_id'] == '').any():
        raise ValueError('trip_id vide : impossibilité de calculer les variables chronologiques correctement.')
    if 'session_id' in data.columns:
        data['session_id'] = data['session_id'].astype('string').fillna('').str.strip()
    data['speed_kmh'] = pd.to_numeric(data['speed_kmh'], errors='coerce')
    data['distance_along_m'] = pd.to_numeric(data['distance_along_m'], errors='coerce')

    ref = prepare_stops(gold)
    data = data.merge(ref, how='left', on=['osm_relation_id','next_osm_node_id'],
                      validate='many_to_one', sort=False)
    raw_remaining = data['station_chainage_m'] - data['distance_along_m']
    # Incohérences importantes => inconnu (et NON distance nulle inventée).
    data['remaining_distance_m'] = raw_remaining.where(raw_remaining >= -5).clip(lower=0)
    covered = int(data['remaining_distance_m'].notna().sum())
    if covered == 0:
        raise ValueError('Aucune distance calculable. Vérifier osm_relation_id et osm_node_id dans projected_stops.parquet et le snapshot Gold correspondant au run.')
    # On garde les lignes sans station Gold fiable ; elles seront imputées par le modèle.

    group_cols = ['run_id', 'trip_id', 'vehicle_id']
    if 'session_id' in data.columns:
        group_cols.append('session_id')
    data = data.sort_values(group_cols + ['observed_at'], kind='mergesort').reset_index(drop=True)
    n = len(data)
    mean = np.full(n, np.nan, dtype=float)
    std = np.full(n, np.nan, dtype=float)
    acc = np.full(n, np.nan, dtype=float)
    stopped = np.zeros(n, dtype=float)
    ns_30 = 30 * 1_000_000_000
    reset_gap_s = 30.0

    for _, idx in data.groupby(group_cols, sort=False, dropna=False).indices.items():
        idx = np.asarray(idx, dtype=int)
        if len(idx) == 0:
            continue

        t = (
            data.loc[idx, 'observed_at']
            .to_numpy(dtype='datetime64[ns]')
            .astype('int64')
        )
        v = data.loc[idx, 'speed_kmh'].to_numpy(dtype=float)
        valid = np.isfinite(v)
        v_clean = np.where(valid, v, 0.0)
        # Seuls les GPS du même trajet, à t ou avant t, entrent dans la fenêtre.
        starts = np.searchsorted(t, t - ns_30, side='left')
        ps = np.r_[0.0, np.cumsum(v_clean)]
        ps2 = np.r_[0.0, np.cumsum(v_clean * v_clean)]
        pc = np.r_[0, np.cumsum(valid.astype(int))]
        counts = pc[np.arange(len(idx)) + 1] - pc[starts]
        sums = ps[np.arange(len(idx)) + 1] - ps[starts]
        sums2 = ps2[np.arange(len(idx)) + 1] - ps2[starts]
        local_mean = np.divide(sums, counts, out=np.full(len(idx), np.nan), where=counts > 0)
        variances = np.maximum(0.0, np.divide(sums2, counts,
                      out=np.full(len(idx), np.nan), where=counts > 0) - local_mean**2)
        mean[idx] = local_mean
        std[idx] = np.sqrt(variances)

        stop_started_at = None
        for j in range(len(idx)):
            if j > 0:
                dt_s = (t[j] - t[j - 1]) / 1e9
                if dt_s > 0 and valid[j] and valid[j-1]:
                    acc[idx[j]] = (v[j] - v[j-1]) / 3.6 / dt_s
                if dt_s > reset_gap_s:
                    stop_started_at = None
            if valid[j] and v[j] <= 0.5:
                if stop_started_at is None:
                    stop_started_at = t[j]
                stopped[idx[j]] = (t[j] - stop_started_at) / 1e9
            else:
                stop_started_at = None

    data['speed_mean_30s'] = mean
    data['speed_std_30s'] = std
    data['acceleration_mps2'] = acc
    data['stop_duration_s'] = stopped
    # Les 16 colonnes d'origine + 5 features. station_chainage_m est une
    # colonne interne non nécessaire au modèle : ne pas la laisser.
    data = data.drop(columns=['station_chainage_m'])
    data = data.sort_values(['observed_at', 'trip_id'], kind='mergesort').reset_index(drop=True)
    report = {
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
        'rows_before': len(df), 'rows_after': len(data),
        'columns': list(data.columns), 'features_added': NEW_FEATURES,
        'remaining_distance_coverage_pct': round(100*covered/len(data), 2),
        'remaining_distance_missing': len(data)-covered,
        'remaining_distance_negative_inconsistent': int((raw_remaining < -5).sum()),
        'feature_nulls': {col:int(data[col].isna().sum()) for col in NEW_FEATURES},
        'rolling_window_seconds': 30, 'stop_threshold_kmh': 0.5,
        'stop_reset_gap_seconds': reset_gap_s,
        'warnings': [
            'Ne pas ajouter arrival_at ou eta_seconds aux entrées ML.',
            'Chaînage Gold de la version du réseau correspondant à la simulation requis.',
            'Les features rolling sont calculées uniquement à partir des GPS passés de la même rame et du même trajet.',
            'Pour le streaming, reproduire exactement ces calculs à l’inférence.',
        ],
    }
    return data, report



def write_enriched_dataset(*, source: Path, stops: Path, output: Path, report: Path,
                           overwrite: bool = False) -> None:
    for path in (source, stops):
        if not path.is_file():
            raise FileNotFoundError(f"Fichier source manquant : {path}")
    if source.resolve() == output.resolve():
        raise ValueError("Refus de remplacer le Parquet source ETA V1.")
    for path in (output, report):
        if path.exists() and not overwrite:
            raise FileExistsError(f"Sortie déjà existante : {path} (utiliser --overwrite si souhaité)")
    print("Lecture du Parquet ETA (aucun accès PostgreSQL) :", source, flush=True)
    print("Lecture du Gold :", stops, flush=True)
    original = pd.read_parquet(source)
    gold = pd.read_parquet(stops)
    enriched, results = enrich(original, gold)
    if len(enriched) != len(original):
        raise ValueError("Nombre de lignes modifié lors du feature engineering.")
    output.parent.mkdir(parents=True, exist_ok=True)
    report.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_name(output.name + ".tmp")
    try:
        enriched.to_parquet(tmp, index=False)
        tmp.replace(output)
    finally:
        if tmp.exists():
            tmp.unlink()
    report.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print("Lignes :", results["rows_after"], "| Colonnes :", len(results["columns"]))
    print("Couverture distance restante :", results["remaining_distance_coverage_pct"], "%")
    print("Dataset enrichi :", output)
    print("Rapport :", report)


def main() -> None:
    parser = argparse.ArgumentParser(description="Labels ETA sur historique GPS simulé")
    parser.add_argument("--run-id", default="reference_28j_v1")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--limit", type=int, default=5000, help="Nombre de lignes étiquetées (défaut 5000)")
    mode.add_argument("--full", action="store_true", help="Exporte toutes les lignes étiquetables")
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--overwrite", action="store_true", help="Autorise le remplacement d'un fichier créé auparavant")
    parser.add_argument("--enrich", action="store_true", help="Enrichit le Parquet ETA V1 avec les 5 variables sans lire PostgreSQL")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help="Parquet ETA V1 existant pour --enrich")
    parser.add_argument("--stops", type=Path, default=DEFAULT_STOPS, help="Référentiel Gold des stations pour --enrich")
    parser.add_argument("--feature-report", type=Path, default=DEFAULT_REPORT, help="Rapport de l'enrichissement")
    args = parser.parse_args()
    if args.enrich:
        if args.full:
            parser.error("--enrich et --full doivent être exécutés séparément")
        target = args.output or DEFAULT_OUTPUT
        write_enriched_dataset(source=args.input, stops=args.stops, output=target,
                               report=args.feature_report, overwrite=args.overwrite)
        return
    if not args.full and args.limit <= 0:
        parser.error("--limit doit être strictement positif")

    dsn = os.environ.get("CASATRAM_DB_DSN")
    if not dsn:
        parser.error("CASATRAM_DB_DSN non définie (voir README_ETAPE11.md)")

    suffix = "full" if args.full else f"sample_{args.limit}"
    output = args.output or Path("data/eta") / f"eta_{args.run_id}_{suffix}.parquet"
    report = Path("reports/eta") / f"eta_{args.run_id}_{suffix}_report.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    report.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() and not args.overwrite:
        parser.error(f"Le fichier {output} existe. Pas d'écrasement sans --overwrite.")

    tmp_output = output.with_name(output.name + ".tmp")
    writer = None
    total = 0
    minimum_eta = float("inf")
    maximum_eta = float("-inf")
    total_eta = 0.0
    first_ts, last_ts = None, None

    try:
        with psycopg.connect(dsn, connect_timeout=15) as conn:
            gps_cols = get_columns(conn, GPS_TABLE)
            event_cols = get_columns(conn, EVENT_TABLE)
            print("Colonnes GPS trouvées :", ", ".join(sorted(gps_cols)))
            print("Colonnes événements trouvées :", ", ".join(sorted(event_cols)))
            print("Lecture uniquement ; aucune table ne sera modifiée.")
            if args.run_id not in [r[0] for r in conn.execute(
                "SELECT DISTINCT run_id::text FROM tram.gps_positions WHERE run_id::text=%s LIMIT 1", (args.run_id,)
            ).fetchall()]:
                raise ValueError(f"Aucune position trouvée pour run_id={args.run_id!r}")
            sql = build_query(gps_cols, event_cols, full=args.full)
            params = (args.run_id,) if args.full else (args.run_id, args.limit)

            with conn.cursor(name="casatram_eta_export") as cur:
                cur.execute(sql, params)
                columns = [c.name for c in cur.description]
                while True:
                    batch = cur.fetchmany(10_000)
                    if not batch:
                        break
                    df = append_derived_columns(pd.DataFrame(batch, columns=columns))
                    # L'heure d'arrivée sert à créer le label, PAS d'entrée au modèle.
                    if (df["eta_seconds"] <= 0).any():
                        raise ValueError("Le dataset comporte un ETA négatif ou nul")
                    tab = pa.Table.from_pandas(df, preserve_index=False)
                    if writer is None:
                        writer = pq.ParquetWriter(str(tmp_output), tab.schema, compression="snappy")
                    else:
                        tab = tab.cast(writer.schema)
                    writer.write_table(tab)
                    total += len(df)
                    minimum_eta = min(minimum_eta, df["eta_seconds"].min())
                    maximum_eta = max(maximum_eta, df["eta_seconds"].max())
                    total_eta += float(df["eta_seconds"].sum())
                    first_ts = min(first_ts or df["observed_at"].min(), df["observed_at"].min())
                    last_ts = max(last_ts or df["observed_at"].max(), df["observed_at"].max())
                    print(f"{total:,} observations étiquetées...", flush=True)

        if writer is None:
            raise RuntimeError(
                "Aucun couple GPS/ARRIVAL trouvé. Contrôler la correspondance "
                "trip_id, next_osm_node_id et osm_node_id, ainsi que les dates."
            )
        writer.close()
        writer = None
        tmp_output.replace(output)
        summary = {
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "run_id": args.run_id,
            "mode": "full" if args.full else f"sample_{args.limit}",
            "rows_labeled": total,
            "eta_min_s": round(float(minimum_eta), 2),
            "eta_max_s": round(float(maximum_eta), 2),
            "eta_mean_s": round(float(total_eta / total), 2),
            "first_observation": first_ts.isoformat() if first_ts is not None else None,
            "last_observation": last_ts.isoformat() if last_ts is not None else None,
            "note": "arrival_at est une cible future ; ne jamais utiliser comme feature ML.",
            "parquet_file": str(output),
        }
        report.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        print("\nSUCCÈS :", output)
        print("RAPPORT :", report)
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    finally:
        if writer is not None:
            writer.close()
        if tmp_output.exists():
            tmp_output.unlink()


if __name__ == "__main__":
    main()
