"""Download and preserve the selected station webpage as a Bronze HTML source."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests


ROOT = Path(__file__).resolve().parents[2]
URL = "https://casablancatram.com/lignes/"
HTML_PATH = ROOT / "data" / "bronze" / "web" / "casablancatram_lignes.html"
MANIFEST_PATH = ROOT / "data" / "bronze" / "metadata" / "web_reference_manifest.json"


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def main() -> None:
    response = requests.get(
        URL,
        headers={"User-Agent": "CasaTramAI research project (station reference extraction)"},
        timeout=30,
    )
    response.raise_for_status()
    content_type = response.headers.get("Content-Type", "").lower()
    if "html" not in content_type:
        raise ValueError(f"Réponse attendue en HTML, Content-Type reçu : {content_type}")
    if not response.content:
        raise ValueError("La page HTML téléchargée est vide.")

    incoming_hash = sha256_bytes(response.content)
    HTML_PATH.parent.mkdir(parents=True, exist_ok=True)
    if HTML_PATH.exists():
        current_hash = sha256_bytes(HTML_PATH.read_bytes())
        if current_hash != incoming_hash:
            raise FileExistsError(
                f"La page Bronze existe déjà avec un contenu différent : {HTML_PATH}. "
                "Archive d'abord l'ancien snapshot pour conserver la traçabilité."
            )
        ingest_status = "ALREADY_IDENTICAL"
    else:
        HTML_PATH.write_bytes(response.content)
        ingest_status = "INGESTED"
    retrieved_at = datetime.now(timezone.utc).isoformat()
    manifest: dict[str, Any] = {
        "project": "CasaTram AI",
        "layer": "Bronze",
        "manifest_version": 1,
        "source_name": "CasaBlancaTram lines page",
        "publisher_status": "independent_secondary_reference; not the operator",
        "source_url": URL,
        "retrieved_at_utc": retrieved_at,
        "bronze_path": HTML_PATH.relative_to(ROOT).as_posix(),
        "sha256": sha256_bytes(response.content),
        "size_bytes": len(response.content),
        "ingest_status": ingest_status,
        "http_status": response.status_code,
        "content_type": content_type,
    }
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[OK] HTML Bronze : {ingest_status} — {HTML_PATH.relative_to(ROOT)}")
    print(f"[OK] SHA-256 : {manifest['sha256']}")
    print(f"[INFO] Manifeste : {MANIFEST_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
