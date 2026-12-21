"""Copy the raw OSM response into Bronze without transforming it."""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
RAW_PATH = ROOT / "data" / "raw" / "osm_casablanca_tram.json"
BRONZE_PATH = ROOT / "data" / "bronze" / "osm" / RAW_PATH.name
MANIFEST_PATH = ROOT / "data" / "bronze" / "metadata" / "bronze_manifest.json"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_osm_metadata(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"JSON OSM illisible : {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("elements"), list):
        raise ValueError("Le JSON OSM doit contenir une liste 'elements'.")
    return payload


def main() -> int:
    errors: list[str] = []
    records: list[dict[str, Any]] = []
    osm_metadata: dict[str, Any] = {}

    if not RAW_PATH.is_file():
        errors.append(f"Source OSM requise absente : {RAW_PATH}")
    else:
        try:
            osm_metadata = load_osm_metadata(RAW_PATH)
            source_hash = sha256_file(RAW_PATH)
            BRONZE_PATH.parent.mkdir(parents=True, exist_ok=True)
            if BRONZE_PATH.exists():
                bronze_hash = sha256_file(BRONZE_PATH)
                if bronze_hash != source_hash:
                    errors.append("La copie Bronze OSM diffère de la source brute; elle n'a pas été écrasée.")
                    status = "CONFLICT"
                else:
                    status = "ALREADY_IDENTICAL"
            else:
                shutil.copy2(RAW_PATH, BRONZE_PATH)
                status = "INGESTED"
            if status != "CONFLICT":
                records.append({
                    "source_name": "OpenStreetMap / Overpass API",
                    "format": "JSON",
                    "source_path": RAW_PATH.relative_to(ROOT).as_posix(),
                    "bronze_path": BRONZE_PATH.relative_to(ROOT).as_posix(),
                    "source_url": "https://www.openstreetmap.org/",
                    "status": status,
                    "sha256": source_hash,
                    "size_bytes": RAW_PATH.stat().st_size,
                })
        except (OSError, ValueError) as exc:
            errors.append(str(exc))

    manifest = {
        "project": "CasaTram AI",
        "layer": "Bronze",
        "manifest_version": 1,
        "ingested_at_utc": datetime.now(timezone.utc).isoformat(),
        "osm_metadata": {
            "generator": osm_metadata.get("generator"),
            "timestamp_osm_base": osm_metadata.get("osm3s", {}).get("timestamp_osm_base"),
            "copyright": osm_metadata.get("osm3s", {}).get("copyright"),
        } if osm_metadata else {},
        "sources": records,
        "errors": errors,
    }
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("=== INGESTION BRONZE OSM ===")
    for record in records:
        print(f"[OK] {record['source_name']} : {record['status']}")
    print(f"Manifeste : {MANIFEST_PATH.relative_to(ROOT)}")
    for error in errors:
        print(f"[ERREUR] {error}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
