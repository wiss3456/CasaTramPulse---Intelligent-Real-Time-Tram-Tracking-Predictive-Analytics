"""Exécute l'étape Gold 3B, sans toucher à Bronze/Silver/Gold de référence."""
from __future__ import annotations

import argparse
try:
    from . import build_direction_paths, project_stations, build_interstation_paths, validate_simulation_network
except ImportError:
    import build_direction_paths, project_stations, build_interstation_paths, validate_simulation_network


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    args=parser.parse_args()
    # Le pipeline complet est exécuté sur les huit relations par défaut.
    # Le pipeline est exécuté sur toutes les relations pour éviter les sorties partielles.
    paths=build_direction_paths.build_paths()
    if not paths:raise RuntimeError('Aucune relation reconstruite')
    build_direction_paths.write_outputs(paths)
    projected,statuses=project_stations.project_all()
    project_stations.OUT_DIR.mkdir(parents=True,exist_ok=True)
    project_stations.REPORT_DIR.mkdir(parents=True,exist_ok=True)
    import pandas as pd
    pd.DataFrame(projected).to_parquet(project_stations.PROJECTED_FILE,index=False)
    pd.DataFrame(statuses).to_parquet(project_stations.DIRECTION_STATUS_FILE,index=False)
    sections,section_issues=build_interstation_paths.build_interstations()
    pd.DataFrame(sections).to_parquet(build_interstation_paths.TARGET,index=False)
    readiness,issues=validate_simulation_network.run()
    print(f"Parcours={len(paths)}, arrêts projetés={len(projected)}, interstations={len(sections)}")
    print(f"VALID={sum(r['simulation_status']=='VALID' for r in readiness)}/{len(readiness)}, problèmes={len(issues)}")
    if section_issues:
        print(f"Paires/relations non construites: {len(section_issues)} (voir rapport d'audit)")

if __name__=='__main__':main()
