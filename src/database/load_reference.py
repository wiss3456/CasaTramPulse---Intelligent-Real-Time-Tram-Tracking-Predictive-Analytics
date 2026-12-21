"""Charge un historique CasaTram AI protégé (Parquet + CSV) dans PostGIS.

Exécuter depuis la racine: python src/database/load_reference.py --reference-name reference_28j_v1
Toutes les écritures d'un run sont transactionnelles et sans écrasement.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
from datetime import date, datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
GOLD = ROOT / "data" / "gold" / "simulation_network"
REFERENCE = ROOT / "data" / "simulated" / "reference"
SCHEMA = ROOT / "db" / "001_schema.sql"

REQUIRED = {
    "gps_positions": {"trip_id", "vehicle_id", "line_id", "osm_relation_id", "timestamp", "longitude", "latitude", "speed_kmh", "distance_along_m", "source"},
    "vehicle_trips": {"trip_id", "vehicle_id", "line_id", "osm_relation_id", "departure_time", "trip_status", "source"},
    "station_events": {"trip_id", "vehicle_id", "osm_relation_id", "osm_node_id", "direction_sequence", "event_type", "timestamp", "source"},
    "turnarounds": {"preceding_trip_id", "vehicle_id", "arrival_time", "next_departure_time", "duration_s", "from_relation", "to_relation"},
}


def discover_days(reference_dir: Path) -> list[Path]:
    """Validation des partitions avant toute insertion."""
    if not reference_dir.is_dir():
        raise FileNotFoundError(f"Historique introuvable : {reference_dir}")
    days = sorted(p for p in reference_dir.iterdir() if p.is_dir() and p.name.startswith("date="))
    if not days:
        raise ValueError("Aucun dossier date=YYYY-MM-DD dans la référence")
    dates = []
    for folder in days:
        try:
            dates.append(date.fromisoformat(folder.name[5:]))
        except ValueError as exc:
            raise ValueError(f"Date invalide : {folder.name}") from exc
        needed = [folder / (name + ".parquet") for name in REQUIRED]
        needed += [folder / "manifest.json", folder / "incidents_ground_truth.csv"]
        absent = [p.name for p in needed if not p.exists()]
        if absent:
            raise FileNotFoundError(f"{folder}: fichiers manquants {absent}")
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        if manifest.get("date") != dates[-1].isoformat() or manifest.get("source") != "simulated":
            raise ValueError(f"Manifest incohérent : {folder}")
    if any((b - a).days != 1 for a,b in zip(dates,dates[1:])):
        raise ValueError("Les dates de référence doivent être consécutives")
    return days


def network_hash(gold: Path) -> str:
    """Empreinte du réseau : change si l'un des trois Parquet change."""
    h = hashlib.sha256()
    for name in ("direction_paths.parquet", "projected_stops.parquet", "simulation_readiness.parquet"):
        p = gold / name
        if not p.is_file():
            raise FileNotFoundError(p)
        h.update(name.encode())
        with p.open("rb") as stream:
            for part in iter(lambda: stream.read(1024 * 1024), b""):
                h.update(part)
    return h.hexdigest()


def required_columns(df: pd.DataFrame, table: str) -> None:
    missing = REQUIRED[table] - set(df.columns)
    if missing:
        raise ValueError(f"{table}: colonnes manquantes : {sorted(missing)}")


def scalar(value):
    if value is None:
        return None
    if isinstance(value, (list, dict)):
        raise ValueError("Valeur imbriquée inattendue")
    if pd.isna(value):
        return None
    if hasattr(value, "item") and not isinstance(value, (datetime, date)):
        try:
            return value.item()
        except (TypeError, ValueError):
            pass
    return value


def text_value(value, required=True):
    value = scalar(value)
    if value is None and not required:
        return None
    if value is None or str(value).strip() == "":
        raise ValueError("Champ identifiant obligatoire manquant")
    return str(value)


def timestamp(value, required=True):
    value = scalar(value)
    if value is None:
        if required:
            raise ValueError("Timestamp requis manquant")
        return None
    d = pd.Timestamp(value)
    if pd.isna(d) or d.tzinfo is None:
        raise ValueError(f"Timestamp sans fuseau horaire : {value!r}")
    return d.to_pydatetime()


def number(value, required=True):
    value = scalar(value)
    if value is None:
        if required:
            raise ValueError("Nombre obligatoire manquant")
        return None
    v = float(value)
    if not math.isfinite(v):
        raise ValueError(f"Nombre non fini : {value}")
    return v


def verified_source(row):
    if text_value(row.get("source")) != "simulated":
        raise ValueError("Source non simulée dans le jeu de données")
    return "simulated"


def copy_records(cur, table: str, columns: list[str], records):
    """COPY rapide, sans construire une requête INSERT par position GPS."""
    sql = f"COPY tram.{table} ({', '.join(columns)}) FROM STDIN"
    with cur.copy(sql) as writer:
        for record in records:
            writer.write_row(tuple(record))


def load_network(cur, fingerprint: str) -> set[str]:
    paths = pd.read_parquet(GOLD / "direction_paths.parquet")
    stops = pd.read_parquet(GOLD / "projected_stops.parquet")
    readiness = pd.read_parquet(GOLD / "simulation_readiness.parquet")
    valid = readiness[readiness["simulation_status"].astype(str) == "VALID"]
    relations = set(valid["osm_relation_id"].astype(str))
    if not relations:
        raise ValueError("Aucune direction Gold VALID")
    found = set()
    for row in paths.to_dict("records"):
        rid = text_value(row.get("osm_relation_id"))
        if rid not in relations:
            continue
        wkt = text_value(row.get("geometry_wkt"))
        cur.execute("""INSERT INTO tram.routes(network_sha256,osm_relation_id,line_id,geom)
                       VALUES (%s,%s,%s,ST_GeomFromText(%s,4326))
                       ON CONFLICT DO NOTHING""", (fingerprint, rid, text_value(row["line_id"]), wkt))
        found.add(rid)
    if found != relations:
        raise ValueError(f"Parcours VALID introuvables : {relations - found}")
    for row in stops.to_dict("records"):
        rid = text_value(row.get("osm_relation_id"))
        if rid not in relations:
            continue
        cur.execute("""INSERT INTO tram.stations
            (network_sha256,osm_relation_id,direction_sequence,osm_node_id,projected_distance_m,longitude,latitude)
            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (fingerprint, rid, int(row["direction_sequence"]), text_value(row["osm_node_id"]),
             number(row["projected_distance_m"]), number(row["projected_longitude"]),
             number(row["projected_latitude"])))
    return relations


def day_frames(folder: Path):
    frames = {name: pd.read_parquet(folder / f"{name}.parquet") for name in REQUIRED}
    for name, df in frames.items():
        required_columns(df, name)
    with (folder / "incidents_ground_truth.csv").open(encoding="utf-8-sig", newline="") as stream:
        incidents = list(csv.DictReader(stream))
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    for table, field in (("gps_positions","gps_positions"), ("vehicle_trips","trips"),
                         ("station_events","station_events"), ("turnarounds","turnarounds")):
        if len(frames[table]) != int(manifest[field]):
            raise ValueError(f"{folder}: {table} != manifest")
    if len(incidents) != int(manifest["incidents"]):
        raise ValueError(f"{folder}: incidents != manifest")
    for name in ("gps_positions", "vehicle_trips", "station_events"):
        if not frames[name].empty and not frames[name]["source"].eq("simulated").all():
            raise ValueError(f"{folder}: source incorrecte dans {name}")
    return frames, incidents, manifest


def ingest(reference_dir: Path, run_id: str, dsn: str) -> dict:
    try:
        import psycopg
    except ImportError as exc:
        raise RuntimeError("Installe psycopg : python -m pip install 'psycopg[binary]'") from exc
    days = discover_days(reference_dir)
    fingerprint = network_hash(GOLD)
    summary = {"gps_positions":0,"trips":0,"station_events":0,"incidents":0,"turnarounds":0}
    seen_trips = set()
    # Tout le chargement est atomique : s'il échoue, PostgreSQL annule ce run entier.
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(SCHEMA.read_text(encoding="utf-8"))
            cur.execute("SELECT 1 FROM tram.simulation_runs WHERE run_id=%s",(run_id,))
            if cur.fetchone():
                raise ValueError(f"Run déjà importé : {run_id}. Choisir une autre référence.")
            first, last = date.fromisoformat(days[0].name[5:]), date.fromisoformat(days[-1].name[5:])
            seed = json.loads((days[0] / "manifest.json").read_text(encoding="utf-8")).get("seed")
            cur.execute("""INSERT INTO tram.simulation_runs
                (run_id,network_sha256,source_dir,start_date,end_date,days,seed,status)
                VALUES (%s,%s,%s,%s,%s,%s,%s,'LOADING')""",
                (run_id,fingerprint,str(reference_dir.resolve()),first,last,len(days),seed))
            valid_relations = load_network(cur,fingerprint)
            for folder in days:
                frames, incidents, _ = day_frames(folder)
                trips = frames["vehicle_trips"].to_dict("records")
                gps = frames["gps_positions"].to_dict("records")
                events = frames["station_events"].sort_values(["trip_id","timestamp","direction_sequence"]).to_dict("records")
                turns = frames["turnarounds"].to_dict("records")
                # Précontrôles indispensables avant INSERT/COPY
                ids = [text_value(t["trip_id"]) for t in trips]
                if len(ids) != len(set(ids)) or (set(ids) & seen_trips):
                    raise ValueError(f"{folder}: trip_id dupliqué")
                seen_trips.update(ids)
                for table_name, rows in (("gps",gps),("events",events),("turnarounds",turns),("incidents",incidents)):
                    parent_key = "preceding_trip_id" if table_name == "turnarounds" else "trip_id"
                    for row in rows:
                        if text_value(row[parent_key]) not in set(ids):
                            raise ValueError(f"{folder}: {table_name} référence un trajet absent : {row[parent_key]}")
                vehicles = sorted({(text_value(t["vehicle_id"]),text_value(t["line_id"])) for t in trips})
                for vid, line in vehicles:
                    cur.execute("""INSERT INTO tram.vehicles(run_id,vehicle_id,line_id) VALUES(%s,%s,%s)
                                   ON CONFLICT (run_id,vehicle_id) DO NOTHING""",(run_id,vid,line))
                for tr in trips:
                    rid = text_value(tr["osm_relation_id"])
                    if rid not in valid_relations:
                        raise ValueError(f"Relation non valide : {rid}")
                    cur.execute("""INSERT INTO tram.vehicle_trips
                      (run_id,trip_id,vehicle_id,line_id,osm_relation_id,departure_time,arrival_time,
                       scheduled_departure_time,trip_status,distance_m,weather_scenario,source)
                      VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                      (run_id,text_value(tr["trip_id"]),text_value(tr["vehicle_id"]),text_value(tr["line_id"]),rid,
                       timestamp(tr["departure_time"]),timestamp(tr.get("arrival_time"),False),
                       timestamp(tr.get("scheduled_departure_time"),False),text_value(tr["trip_status"]),
                       number(tr.get("distance_m"),False),text_value(tr.get("weather_scenario"),False),verified_source(tr)))
                def gps_records():
                    for r in gps:
                        yield (run_id,text_value(r["trip_id"]),text_value(r["vehicle_id"]),text_value(r["line_id"]),
                               text_value(r["osm_relation_id"]),timestamp(r["timestamp"]),
                               number(r.get("true_longitude",r["longitude"])),number(r.get("true_latitude",r["latitude"])),
                               number(r.get("observed_longitude",r["longitude"])),number(r.get("observed_latitude",r["latitude"])),
                               number(r["distance_along_m"]),number(r["speed_kmh"]),text_value(r.get("status"),False),
                               text_value(r.get("next_osm_node_id"),False),text_value(r.get("weather_scenario"),False),verified_source(r))
                copy_records(cur,"gps_positions",["run_id","trip_id","vehicle_id","line_id","osm_relation_id","observed_at", "true_longitude","true_latitude","observed_longitude","observed_latitude", "distance_along_m","speed_kmh","status","next_osm_node_id","weather_scenario","source"],gps_records())
                def event_records():
                    previous, n = None, 0
                    for r in events:
                        trip_id = text_value(r["trip_id"])
                        n = n+1 if trip_id==previous else 1
                        previous=trip_id
                        yield (run_id,trip_id,n,text_value(r["vehicle_id"]),text_value(r["osm_relation_id"]),
                               text_value(r["osm_node_id"]),int(r["direction_sequence"]),text_value(r["event_type"]),
                               timestamp(r["timestamp"]),number(r.get("distance_along_m"),False),verified_source(r))
                copy_records(cur,"station_events",["run_id","trip_id","event_seq","vehicle_id","osm_relation_id","osm_node_id","direction_sequence","event_type","occurred_at","distance_along_m","source"],event_records())
                def turn_records():
                    for r in turns:
                        yield (run_id,text_value(r["preceding_trip_id"]),text_value(r["vehicle_id"]),
                               timestamp(r["arrival_time"]),timestamp(r["next_departure_time"]),
                               number(r["duration_s"]),text_value(r["from_relation"]),text_value(r["to_relation"]))
                copy_records(cur,"turnarounds",["run_id","preceding_trip_id","vehicle_id","arrival_time","next_departure_time","duration_s","from_relation","to_relation"],turn_records())
                def incident_records():
                    for r in incidents:
                        yield (run_id,text_value(r["incident_id"]),text_value(r["trip_id"]),text_value(r["vehicle_id"]),
                               text_value(r["incident_type"]),timestamp(r["start_time"]),timestamp(r["end_time"]),
                               number(r.get("distance_along_m"),False),verified_source(r))
                copy_records(cur,"incidents_ground_truth",["run_id","incident_id","trip_id","vehicle_id","incident_type","start_time","end_time","distance_along_m","source"],incident_records())
                for field, count in (("gps_positions",len(gps)),("trips",len(trips)),("station_events",len(events)),("incidents",len(incidents)),("turnarounds",len(turns))):
                    summary[field] += count
                print(f"{folder.name}: {len(trips)} trajets, {len(gps)} GPS, {len(incidents)} incidents")
            cur.execute("""UPDATE tram.simulation_runs SET status='COMPLETE',completed_at=now(),
                         positions_count=%s,trips_count=%s,events_count=%s,incidents_count=%s
                         WHERE run_id=%s""",(summary["gps_positions"],summary["trips"],summary["station_events"],summary["incidents"],run_id))
    return {"run_id":run_id,"network_sha256":fingerprint,**summary}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-name", required=True, help="Nom du dossier sous data/simulated/reference/")
    a = parser.parse_args()
    if not a.reference_name or not all(c.isascii() and (c.isalnum() or c in "-_") for c in a.reference_name):
        parser.error("Nom de référence invalide (lettres, chiffres, tirets, underscore)")
    dsn = os.environ.get("CASATRAM_DB_DSN")
    if not dsn:
        parser.error("Définir la variable CASATRAM_DB_DSN avant import")
    result = ingest(REFERENCE / a.reference_name,a.reference_name,dsn)
    print(json.dumps(result,indent=2,ensure_ascii=False))


if __name__ == "__main__":
    main()
