"""Comparaison locale et export Markdown / SVG en se basant sur les mesures du projet."""
import argparse
from pathlib import Path
from html import escape
from importlib.metadata import version
import json
import pandas as pd

REPS = Path("reports/eta")


def compare(dest, lock=False):
    csvs = {tag: REPS / f"eta_models_comparison_{tag}.csv"
            for tag in ("v1", "v2", "v2_corrige")}
    frames = {}
    for tag, path in csvs.items():
        if tag == "v2" and not path.is_file():
            continue
        frame = pd.read_csv(path).sort_values("MAE_validation_s")
        if frame.empty or frame.MAE_validation_s.isna().any():
            raise ValueError(f"Rapport invalide {path}")
        frames[tag] = frame
    report = json.loads(csvs["v2_corrige"].with_suffix(".json").read_text(encoding="utf-8"))
    if "remaining_distance_m" not in report["features"]:
        raise ValueError("Le modèle corrigé doit inclure les variables V2.")
    if report.get("input_dataset") and "v2_corrige" not in report["input_dataset"]:
        raise ValueError("Vérifier la provenance du Parquet corrigé dans le rapport.")
    if report["train_fit_rows"] != report["split"]["train_rows"]:
        raise ValueError("Relancer sur tout le train, avec un nouveau tag si nécessaire.")
    if lock and report["sklearn_version"] != version("scikit-learn"):
        raise ValueError("La version scikit-learn a changé depuis l'entraînement.")
    if lock and not Path("models/eta/eta_best_multimodel_v2_corrige.joblib").is_file():
        raise FileNotFoundError("Modèle corrigé absent.")
    v1, v2 = (frames[k].iloc[0] for k in ("v1","v2_corrige"))
    gain = 100 * (1 - v2.MAE_validation_s/v1.MAE_validation_s)
    msg = f"Évolution de la MAE de validation de {v1.MAE_validation_s:.3f} à {v2.MAE_validation_s:.3f} s. Gain relatif {gain:+.2f} %."
    print(msg, "Modèle V2 sélectionné", v2.modele)
    md = ["# ETA vers la prochaine station", "", "Données GPS simulées. Le test historique a déjà été consulté. Seule la validation sert à sélectionner le modèle.",
          "", msg, "", "![MAE sur validation](validation.svg)", "",
          "| Version | Modèle | MAE validation (s) | MAE test (s) | RMSE test (s) | R² test |",
          "|---|---|---:|---:|---:|---:|"]
    for tag, frame in frames.items():
        for r in frame.itertuples():
            md.append(f"| {tag} | {r.modele} | {r.MAE_validation_s:.3f} | {r.MAE_test_s:.3f} | {r.RMSE_test_s:.3f} | {r.R2_test:.4f} |")
    md += ["", "La V2 originale contient une erreur d’unité temporelle. Elle est affichée pour le diagnostic uniquement.",
           "Le gain relatif est positif lorsque l’erreur diminue. La validation indépendante est présentée séparément."]
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 420" font-family="Arial,sans-serif" fill="#102e43">',
           '<rect width="800" height="420" fill="#f6fafc"/>',
           '<text x="26" y="39" font-size="22" font-weight="bold">Erreur absolue moyenne sur validation · secondes</text>',
           '<text x="26" y="70" fill="#416690">V1</text><text x="98" y="70" fill="#007968">V2 corrigée</text>']
    scale = 465 / max(float(frames[k].MAE_validation_s.max()) for k in ("v1","v2_corrige"))
    for i,name in enumerate(frames["v2_corrige"].modele):
        y = 100 + 77*i
        svg.append(f'<text x="26" y="{y+23}" font-size="16">{escape(name)}</text>')
        for tag,color,dy in [("v1","#416690",0), ("v2_corrige","#007968",25)]:
            value = float(frames[tag].set_index("modele").loc[name,"MAE_validation_s"])
            w = value * scale
            svg.append(f'<rect x="222" y="{y+dy}" width="{w:.2f}" height="19" rx="3" fill="{color}"/>')
            svg.append(f'<text x="{230+w:.2f}" y="{y+dy+15}" font-size="15">{value:.3f}</text>')
    dest.mkdir(parents=True, exist_ok=False)
    (dest / "README.md").write_text("\n".join(md)+"\n",encoding="utf-8")
    (dest / "validation.svg").write_text("\n".join(svg+["</svg>"])+"\n",encoding="utf-8")
    if lock:
        pkgs = ["numpy","pandas","scipy","joblib","scikit-learn","threadpoolctl"]
        pins = "".join(f"{pkg}=={version(pkg)}\n" for pkg in pkgs)
        with Path("webapp/requirements-eta.txt").open("x",encoding="utf-8") as f:
            f.write(pins)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=Path("docs/eta"))
    parser.add_argument("--lock", action="store_true", help="Figer les versions ML pour Docker")
    args = parser.parse_args()
    compare(args.dest, args.lock)
