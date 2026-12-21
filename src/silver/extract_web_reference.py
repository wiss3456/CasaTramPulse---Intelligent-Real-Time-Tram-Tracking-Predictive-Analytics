"""Extract the saved HTML reference without inferring a travel direction."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup


ROOT = Path(__file__).resolve().parents[2]
HTML_PATH = ROOT / "data" / "bronze" / "web" / "casablancatram_lignes.html"
WEB_MANIFEST = ROOT / "data" / "bronze" / "metadata" / "web_reference_manifest.json"
OUTPUT_DIR = ROOT / "data" / "silver" / "reference"
REPORT_PATH = ROOT / "reports" / "reference" / "web_extraction_report.md"
SOURCE_URL = "https://casablancatram.com/lignes/"
LINE_INFO = {
    # These are source-declared counts recorded separately from extracted counts.
    "T1": {"terminus_start": "Lissasfa", "terminus_end": "Sidi Moumen", "announced_station_count": 36},
    "T2": {"terminus_start": "Aïn Diab", "terminus_end": "Sidi Bernoussi", "announced_station_count": 33},
    "T3": {"terminus_start": "Gare Casa-Port", "terminus_end": "Hay Al Wahda", "announced_station_count": 20},
    "T4": {"terminus_start": "Parc de la Ligue Arabe", "terminus_end": "Mohammed Erradi", "announced_station_count": 19},
}
STATION_HREF = re.compile(r"^/ligne-([1-4])/([^/]+)/?$")
LINE_HEADING = re.compile(r"Ligne\s*([1-4])\b", re.IGNORECASE)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_csv(path: Path, rows: list[dict[str, object]], fields: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def normalize_name(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    without_marks = "".join(char for char in decomposed if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", "", without_marks)


def main() -> None:
    if not HTML_PATH.is_file():
        raise FileNotFoundError(f"Snapshot HTML absent : {HTML_PATH}")
    if not WEB_MANIFEST.is_file():
        raise FileNotFoundError(f"Manifeste HTML absent : {WEB_MANIFEST}")

    provenance = json.loads(WEB_MANIFEST.read_text(encoding="utf-8"))
    source_hash = sha256_file(HTML_PATH)
    if provenance.get("bronze_path") != HTML_PATH.relative_to(ROOT).as_posix():
        raise ValueError("Le chemin HTML du manifeste ne correspond pas au snapshot extrait.")
    if provenance.get("sha256") != source_hash:
        raise ValueError("Le SHA-256 du snapshot HTML ne correspond pas au manifeste.")

    soup = BeautifulSoup(HTML_PATH.read_bytes(), "html.parser")
    main_content = soup.find("main")
    if main_content is None:
        raise ValueError("Aucune balise <main> détectée dans le snapshot HTML.")

    counts = Counter({line_id: 0 for line_id in LINE_INFO})
    station_rows: list[dict[str, object]] = []
    link_issues: list[dict[str, str]] = []
    duplicate_rows: list[dict[str, str]] = []
    seen_slugs: set[tuple[str, str]] = set()
    seen_names: set[tuple[str, str]] = set()
    active_line: str | None = None

    # The heading establishes display context. URL line identity is recorded
    # separately because the website can link a station to another line page.
    for element in main_content.find_all(["h2", "h4", "a"]):
        if element.name in {"h2", "h4"}:
            heading_match = LINE_HEADING.search(element.get_text(" ", strip=True))
            if heading_match:
                active_line = f"T{heading_match.group(1)}"
            elif element.name == "h2":
                active_line = None
            continue
        if active_line is None:
            continue

        label = element.get_text(" ", strip=True)
        href = (element.get("href") or "").strip()
        parsed = urlparse(href)
        path_match = STATION_HREF.fullmatch(parsed.path)
        class_text = " ".join(element.get("class", [])).casefold()
        is_station_like_link = bool(
            path_match
            or parsed.path.startswith("/ligne-")
            or any(marker in class_text for marker in ("station", "stop", "arret", "arrêt"))
        )
        if not path_match:
            if is_station_like_link:
                link_issues.append({
                    "line_context": active_line,
                    "station_label": label,
                    "href": href,
                    "issue": "missing_or_unrecognized_station_url",
                })
            continue

        url_line = f"T{path_match.group(1)}"
        slug = path_match.group(2)
        duplicate_slug_key = (active_line, slug)
        duplicate_name_key = (active_line, normalize_name(label))
        if duplicate_slug_key in seen_slugs or duplicate_name_key in seen_names:
            duplicate_rows.append({
                "line_context": active_line,
                "station_label": label,
                "station_slug": slug,
                "station_url": urljoin(SOURCE_URL, href),
                "issue": "duplicate_line_slug_or_normalized_name",
            })
            continue
        seen_slugs.add(duplicate_slug_key)
        seen_names.add(duplicate_name_key)
        counts[active_line] += 1
        matches = url_line == active_line
        if not matches:
            link_issues.append({
                "line_context": active_line,
                "station_label": label,
                "href": href,
                "issue": f"url_line_{url_line}_differs_from_context",
            })
        station_rows.append({
            "line_id": active_line,
            "source_order_id": f"{active_line}_webpage_order",
            "stop_sequence": counts[active_line],
            "sequence_basis": "order_as_displayed_on_webpage",
            "station_name_reference": label,
            "station_slug": slug,
            "station_url": urljoin(SOURCE_URL, href),
            "href_line_id": url_line,
            "url_line_matches_context": str(matches),
            "source_name": "CasaBlancaTram website",
            "source_status": "independent_secondary_reference",
            "source_url": SOURCE_URL,
            "source_snapshot_path": provenance["bronze_path"],
            "source_sha256": source_hash,
            "retrieved_at_utc": provenance.get("retrieved_at_utc", ""),
            "verification_status": "pending_manual_review",
        })

    if not station_rows:
        raise ValueError("Aucune station extraite; la structure de la page a peut-être changé.")

    line_rows: list[dict[str, object]] = []
    for line_id, metadata in LINE_INFO.items():
        announced = metadata["announced_station_count"]
        extracted = counts[line_id]
        line_rows.append({
            "line_id": line_id,
            "terminus_start": metadata["terminus_start"],
            "terminus_end": metadata["terminus_end"],
            "announced_station_count": announced,
            "announced_count_basis": "declared_reference_value_from_webpage",
            "extracted_station_count": extracted,
            "count_difference_extracted_minus_announced": extracted - announced,
            "source_order_id": f"{line_id}_webpage_order",
            "source_name": "CasaBlancaTram website",
            "source_status": "independent_secondary_reference",
            "source_url": SOURCE_URL,
            "source_snapshot_path": provenance["bronze_path"],
            "source_sha256": source_hash,
            "retrieved_at_utc": provenance.get("retrieved_at_utc", ""),
            "verification_status": "pending_manual_review",
        })

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    line_fields = list(line_rows[0])
    stop_fields = list(station_rows[0])
    write_csv(OUTPUT_DIR / "reference_lines.csv", line_rows, line_fields)
    write_csv(OUTPUT_DIR / "reference_line_stops.csv", station_rows, stop_fields)
    write_report(line_rows, link_issues, duplicate_rows, provenance, source_hash)
    print(f"[OK] Lignes : {OUTPUT_DIR / 'reference_lines.csv'}")
    print(f"[OK] Arrêts : {OUTPUT_DIR / 'reference_line_stops.csv'}")
    print(f"[OK] Rapport : {REPORT_PATH}")


def write_report(
    line_rows: list[dict[str, object]],
    link_issues: list[dict[str, str]],
    duplicate_rows: list[dict[str, str]],
    provenance: dict[str, object],
    source_hash: str,
) -> None:
    missing_url_count = sum(
        issue["issue"] == "missing_or_unrecognized_station_url" for issue in link_issues
    )
    line_mismatch_count = sum(
        issue["issue"].startswith("url_line_") for issue in link_issues
    )
    lines = [
        "# Rapport d’extraction HTML",
        "",
        f"- Snapshot : `{provenance.get('bronze_path', '')}`",
        f"- URL source : {SOURCE_URL}",
        f"- SHA-256 : `{source_hash}`",
        f"- Date de récupération UTC : `{provenance.get('retrieved_at_utc', '')}`",
        f"- Extraction exécutée UTC : `{datetime.now(timezone.utc).isoformat()}`",
        "- Direction : non attribuée ; `source_order_id` conserve seulement l’ordre d’affichage.",
        "",
        "## Comptages par ligne",
        "",
        "| Ligne | Annoncé par la référence | Extrait (unique) | Écart |",
        "|---|---:|---:|---:|",
    ]
    for row in line_rows:
        lines.append(
            f"| {row['line_id']} | {row['announced_station_count']} | "
            f"{row['extracted_station_count']} | {row['count_difference_extracted_minus_announced']} |"
        )
    lines.extend([
        "",
        "## Liens ou libellés à examiner",
        "",
        f"- Liens de station sans URL reconnue : {missing_url_count}",
        f"- Liens dont la ligne URL diffère du contexte : {line_mismatch_count}",
        f"- Doublons détectés : {len(duplicate_rows)}",
        "",
    ])
    if link_issues:
        for issue in link_issues:
            lines.append(
                f"- {issue['line_context']} — {issue['station_label'] or '(sans libellé)'} — "
                f"`{issue['issue']}` — `{issue['href']}`"
            )
    else:
        lines.append("Aucun lien suspect détecté par les règles automatiques.")
    lines.extend(["", "## Doublons", ""])
    if duplicate_rows:
        for duplicate in duplicate_rows:
            lines.append(
                f"- {duplicate['line_context']} — {duplicate['station_label']} — "
                f"slug `{duplicate['station_slug']}`"
            )
    else:
        lines.append("Aucun doublon (ligne, slug) détecté.")
    lines.extend([
        "",
        "## Limites",
        "",
        "Les nombres annoncés sont conservés séparément des nombres extraits. "
        "Un écart et une URL de ligne incohérente demandent une revue ; ils ne "
        "sont pas corrigés automatiquement. Aucune comparaison avec OSM n’est faite.",
        "",
    ])
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
