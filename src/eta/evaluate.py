"""Évaluer sans réentraînement les modèles ETA sur de nouvelles rotations."""
import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn

from .build_dataset import enrich, append_derived_columns, DEFAULT_STOPS, DEFAULT_INPUT
from .train_compare_models import baseline_predict, scores

KEY = ["vehicle_id", "trip_id", "line_id", "osm_relation_id", "next_osm_node_id"]


def labeled_day(gps, events, run):
    """Chaque observation est associée à la première ARRIVAL strictement future."""
    x = gps.rename(columns={"timestamp": "observed_at"}).copy()
    y = events.loc[events.event_type.eq("ARRIVAL")].rename(
        columns={"timestamp": "arrival_at", "osm_node_id": "next_osm_node_id"}
    ).copy()
    x = x.loc[x.next_osm_node_id.notna() & x.distance_along_m.notna()].copy()
    for frame, time in [(x, "observed_at"), (y, "arrival_at")]:
        frame[time] = pd.to_datetime(frame[time], utc=True).astype("datetime64[ns, UTC]")
        for key in KEY:
            frame[key] = frame[key].astype("string").str.strip()
    x = x[KEY + ["observed_at", "status", "speed_kmh", "distance_along_m"]]
    z = pd.merge_asof(x.sort_values("observed_at"),
                      y[KEY + ["arrival_at"]].sort_values("arrival_at"),
                      by=KEY, left_on="observed_at", right_on="arrival_at",
                      direction="forward", allow_exact_matches=False)
    if z.empty or z.arrival_at.isna().any():
        raise ValueError(f"{run} : arrivée introuvable ou journée vide. Vérifier le simulateur.")
    z["eta_seconds"] = (z.arrival_at - z.observed_at).dt.total_seconds()
    z["run_id"], z["session_id"] = run, ""
    return append_derived_columns(z)


def predict(artifact, frame):
    if artifact["sklearn_version"] != sklearn.__version__:
        raise ValueError("Utiliser la même version de scikit-learn que pour l'entraînement.")
    if artifact["model_name"] == "BaselineStation":
        return baseline_predict(frame, artifact["model"])
    return np.maximum(0, artifact["model"].predict(frame[artifact["features"]]))


def evaluate(directory, output, candidates):
    if output.exists():
        raise FileExistsError(output)
    parts, seeds = [], []
    for gps in sorted(directory.glob("date=*/gps_positions.parquet")):
        info = json.loads(gps.with_name("manifest.json").read_text(encoding="utf-8"))
        seeds.append(info["seed"])
        parts.append(labeled_day(pd.read_parquet(gps), pd.read_parquet(
            gps.with_name("station_events.parquet")), directory.name))
    if not parts:
        raise ValueError("Aucun Parquet de simulation trouvé.")
    data = pd.concat(parts, ignore_index=True)
    reference = pd.read_parquet(DEFAULT_INPUT, columns=["trip_id", "arrival_at"])
    if (data.observed_at.min() <= reference.arrival_at.max()
            or set(data.trip_id).intersection(reference.trip_id.astype(str))):
        raise ValueError("Chevauchement des dates ou des trajets avec la référence.")
    if len(set(seeds)) != len(seeds):
        raise ValueError("Des journées ont la même graine.")
    data, quality = enrich(data, pd.read_parquet(DEFAULT_STOPS))
    if quality["remaining_distance_missing"]:
        raise ValueError("Projections Gold incomplètes sur la nouvelle simulation.")
    result = {"source": directory.name, "days": len(parts), "seeds": seeds,
              "rows": len(data), "trips": int(data.trip_id.nunique()),
              "simulated_only": True, "metrics": {}}
    for name in candidates:
        path = Path("models/eta") / f"eta_best_multimodel_{name}.joblib"
        # Charger uniquement les modèles de son propre entraînement local.
        artifact = joblib.load(path)
        pred = predict(artifact, data)
        def metrics(x):
            p = pred[x.index.to_numpy()]
            return dict(scores(x.eta_seconds, p), n=len(x),
                        p90_abs_s=round(float(np.quantile(abs(x.eta_seconds - p), .90)), 3))
        result["metrics"][name] = {
            "model": artifact["model_name"], "all": metrics(data),
            "by_line": {str(k): metrics(x) for k, x in data.groupby("line_id")},
            "by_status": {str(k): metrics(x) for k, x in data.groupby("status")}}
        print(name, artifact["model_name"], metrics(data))
    output.parent.mkdir(exist_ok=True, parents=True)
    with output.open("x", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False, allow_nan=False)
    print("Rapport indépendant sauvegardé dans", output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--models", nargs="+", default=["v1", "v2_corrige"])
    args = parser.parse_args()
    evaluate(args.directory, args.output, args.models)
