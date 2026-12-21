"""Validate the Bronze OSM copy and saved HTML reference snapshot."""

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
RAW_OSM = ROOT / "data" / "raw" / "osm_casablanca_tram.json"
BRONZE_OSM = ROOT / "data" / "bronze" / "osm" / RAW_OSM.name
BRONZE_MANIFEST = ROOT / "data" / "bronze" / "metadata" / "bronze_manifest.json"
WEB_MANIFEST = ROOT / "data" / "bronze" / "metadata" / "web_reference_manifest.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8192), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    errors: list[str] = []
    print("=== VALIDATION BRONZE ===")

    if not RAW_OSM.is_file() or not BRONZE_OSM.is_file():
        errors.append("Source brute ou copie Bronze OSM absente.")
    elif sha256(RAW_OSM) != sha256(BRONZE_OSM):
        errors.append("Source brute et copie Bronze OSM differentes.")
    else:
        payload = json.loads(BRONZE_OSM.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("elements"), list):
            errors.append("Le JSON Bronze OSM ne contient pas une liste elements valide.")
        else:
            print(f"[OK] OSM : {len(payload['elements'])} elements.")

    if not BRONZE_MANIFEST.is_file():
        errors.append("Manifeste Bronze absent.")
    else:
        manifest = json.loads(BRONZE_MANIFEST.read_text(encoding="utf-8"))
        print(f"[OK] Manifeste Bronze present ({len(manifest.get('sources', []))} source(s)).")

    if not WEB_MANIFEST.is_file():
        errors.append("Manifeste HTML absent; lancer src/bronze/ingest_web_reference.py.")
    else:
        manifest = json.loads(WEB_MANIFEST.read_text(encoding="utf-8"))
        snapshot = ROOT / manifest.get("bronze_path", "")
        if not snapshot.is_file():
            errors.append("Snapshot HTML declare dans le manifeste absent.")
        elif sha256(snapshot) != manifest.get("sha256"):
            errors.append("Empreinte du snapshot HTML differente du manifeste.")
        else:
            print(f"[OK] Snapshot HTML : {snapshot.relative_to(ROOT)}")

    for error in errors:
        print(f"[ERREUR] {error}")
    if not errors:
        print("[OK] Validation Bronze terminee.")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
