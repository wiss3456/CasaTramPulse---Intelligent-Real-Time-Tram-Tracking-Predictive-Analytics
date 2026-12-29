"""Contrôles de cohérence du jeu ETA produit par build_dataset.py."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import pandas as pd


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("parquet", type=Path)
    args = parser.parse_args()
    if not args.parquet.exists():
        parser.error(f"Fichier introuvable : {args.parquet}")
    df = pd.read_parquet(args.parquet)
    if df.empty:
        raise ValueError("Dataset vide")
    required = {"run_id", "trip_id", "line_id", "observed_at", "arrival_at", "eta_seconds", "next_osm_node_id"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Colonnes manquantes : {sorted(missing)}")
    df["observed_at"] = pd.to_datetime(df["observed_at"], utc=True)
    df["arrival_at"] = pd.to_datetime(df["arrival_at"], utc=True)
    target_recomputed = (df["arrival_at"] - df["observed_at"]).dt.total_seconds()
    inconsistent = ((target_recomputed - df["eta_seconds"]).abs() > 1e-5).sum()
    negative = (df["eta_seconds"] <= 0).sum()
    nulls = df[["run_id", "trip_id", "observed_at", "arrival_at", "eta_seconds"]].isna().sum().to_dict()
    summary = {
        "file": str(args.parquet),
        "rows": len(df),
        "trips": int(df["trip_id"].nunique()),
        "lines": df["line_id"].value_counts().to_dict(),
        "days": int(df["observed_at"].dt.date.nunique()),
        "first_timestamp_utc": str(df["observed_at"].min()),
        "last_timestamp_utc": str(df["observed_at"].max()),
        "eta_seconds": {k: round(float(v), 2) for k, v in df["eta_seconds"].describe().to_dict().items()},
        "eta_over_two_hours": int((df["eta_seconds"] > 7200).sum()),
        "nonpositive_eta": int(negative),
        "inconsistent_label": int(inconsistent),
        "missing_essential": {k: int(v) for k, v in nulls.items()},
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if negative or inconsistent or any(nulls.values()):
        raise SystemExit("ERREUR : des anomalies de labellisation sont présentes.")
    if summary["eta_over_two_hours"]:
        print("ATTENTION : ETA > 2 h. Contrôle métier conseillé, pas de suppression automatique.")
    print("OK : labels calculés et cohérents sur cet échantillon.")


if __name__ == "__main__":
    main()
