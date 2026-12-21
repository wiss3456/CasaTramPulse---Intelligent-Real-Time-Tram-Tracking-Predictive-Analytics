"""Rapproche les stations de la référence HTML avec les objets d'arrêt OSM.

Les sources Silver sont lues uniquement. Les correspondances automatiques
reposent sur les noms normalisés ; les ressemblances approximatives restent
des suggestions à vérifier et aucune donnée source n'est corrigée.
"""

from __future__ import annotations

import csv
import re
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
REFERENCE_DIR = ROOT / "data" / "silver" / "reference"
OSM_DIR = ROOT / "data" / "silver" / "osm"
OUTPUT_DIR = ROOT / "data" / "silver" / "reconciliation"
REPORT_DIR = ROOT / "reports" / "reconciliation"

REFERENCE_LINES_FILE = REFERENCE_DIR / "reference_lines.csv"
REFERENCE_STOPS_FILE = REFERENCE_DIR / "reference_line_stops.csv"
OSM_ROUTES_FILE = OSM_DIR / "osm_routes.csv"
OSM_STOPS_FILE = OSM_DIR / "osm_line_stops.csv"

STATION_OUTPUT = OUTPUT_DIR / "station_reconciliation.csv"
LINE_OUTPUT = OUTPUT_DIR / "line_reconciliation.csv"
REPORT_OUTPUT = REPORT_DIR / "reconciliation_report.md"

EXPECTED_LINES = ("T1", "T2", "T3", "T4")
FUZZY_REVIEW_THRESHOLD = 0.65

STATION_FIELDS = [
    "line_id",
    "osm_relation_id",
    "osm_from_name",
    "osm_to_name",
    "inferred_direction",
    "reference_sequence",
    "reference_station_name",
    "osm_sequence",
    "osm_station_name",
    "osm_node_id",
    "member_role",
    "match_status",
    "match_method",
    "similarity_score",
    "sequence_status",
    "expected_osm_sequence",
    "sequence_delta",
    "candidate_osm_node_ids",
    "review_note",
]

LINE_FIELDS = [
    "line_id",
    "osm_relation_id",
    "osm_from_name",
    "osm_to_name",
    "inferred_direction",
    "reference_station_count",
    "osm_stop_count",
    "matched_station_count",
    "candidate_review_count",
    "reference_only_count",
    "osm_only_count",
    "ambiguous_count",
    "sequence_consistent_count",
    "line_status",
]


def read_csv(path: Path, required: set[str]) -> list[dict[str, str]]:
    """Read a UTF-8 CSV and fail clearly if its actual schema is insufficient."""
    if not path.is_file():
        raise FileNotFoundError(f"Fichier Silver introuvable : {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        columns = set(reader.fieldnames or ())
        missing = sorted(required - columns)
        if missing:
            raise ValueError(f"Colonnes absentes de {path.name} : {', '.join(missing)}")
        return [dict(row) for row in reader]


def normalize(value: Any) -> str:
    """Case/accent/punctuation normalization used only for matching."""
    text = unicodedata.normalize("NFKD", str(value or "").casefold())
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def station_key(value: Any) -> str:
    """Also ignore a leading/trailing 'terminus' label for candidate matching."""
    words = normalize(value).split()
    words = [word for word in words if word != "terminus"]
    return " ".join(words)


def endpoint_similarity(left: Any, right: Any) -> float:
    """Score terminal labels without asserting a station-name correction."""
    a = station_key(left)
    b = station_key(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a in b or b in a:
        return 0.90
    return SequenceMatcher(None, a, b).ratio()


def name_similarity(left: Any, right: Any) -> float:
    """Score a review candidate, including shortened/expanded labels."""
    a = station_key(left)
    b = station_key(right)
    if not a or not b:
        return 0.0
    if a == b or a in b or b in a:
        return 1.0
    left_tokens = set(a.split())
    right_tokens = set(b.split())
    overlap = len(left_tokens & right_tokens)
    token_dice = (2 * overlap / (len(left_tokens) + len(right_tokens))) if overlap else 0.0
    return max(SequenceMatcher(None, a, b).ratio(), token_dice)


def infer_direction(route: dict[str, str], line: dict[str, str]) -> str:
    """Compare OSM from/to labels with the HTML display termini."""
    start = line["terminus_start"]
    end = line["terminus_end"]
    direct = endpoint_similarity(route.get("from_name_osm"), start) + endpoint_similarity(
        route.get("to_name_osm"), end
    )
    reverse = endpoint_similarity(route.get("from_name_osm"), end) + endpoint_similarity(
        route.get("to_name_osm"), start
    )
    if max(direct, reverse) < 1.35 or abs(direct - reverse) < 0.20:
        return "unknown"
    return "forward" if direct > reverse else "reverse"


def safe_int(value: Any) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def candidate_rows(reference_name: str, osm_rows: list[dict[str, str]]) -> tuple[list[dict[str, str]], str, str, float]:
    """Return exact normalized matches or one non-automatic fuzzy suggestion."""
    reference_norm = normalize(reference_name)
    reference_key = station_key(reference_name)

    exact = [row for row in osm_rows if normalize(row.get("station_name_osm")) == reference_norm]
    if exact:
        return exact, "matched_normalized_name", "accent_case_punctuation", 1.0

    terminus = [
        row for row in osm_rows
        if station_key(row.get("station_name_osm")) == reference_key
    ]
    if terminus:
        return terminus, "matched_terminus_variant", "ignored_terminus_label", 1.0

    scored = [(name_similarity(reference_name, row.get("station_name_osm")), row) for row in osm_rows]
    scored = [(score, row) for score, row in scored if score >= FUZZY_REVIEW_THRESHOLD]
    if not scored:
        return [], "reference_only", "none", 0.0
    best = max(score for score, _ in scored)
    suggestions = [row for score, row in scored if abs(score - best) < 1e-9]
    return suggestions, "name_candidate_review", "similarity_suggestion_only", best


def build_outputs(
    reference_lines: list[dict[str, str]],
    reference_stops: list[dict[str, str]],
    osm_routes: list[dict[str, str]],
    osm_stops: list[dict[str, str]],
) -> tuple[list[dict[str, str]], list[dict[str, str]], dict[str, int]]:
    lines_by_id = {row["line_id"].strip(): row for row in reference_lines}
    refs_by_line: dict[str, list[dict[str, str]]] = defaultdict(list)
    routes_by_line: dict[str, list[dict[str, str]]] = defaultdict(list)
    stops_by_relation: dict[str, list[dict[str, str]]] = defaultdict(list)

    for row in reference_stops:
        refs_by_line[row["line_id"].strip()].append(row)
    for row in osm_routes:
        routes_by_line[row["line_id"].strip()].append(row)
    for row in osm_stops:
        stops_by_relation[row["osm_relation_id"].strip()].append(row)

    station_rows: list[dict[str, str]] = []
    line_rows: list[dict[str, str]] = []
    totals = defaultdict(int)

    for line_id in EXPECTED_LINES:
        line = lines_by_id.get(line_id)
        if line is None:
            totals["lines_without_reference"] += 1
            continue
        reference = sorted(
            refs_by_line.get(line_id, []),
            key=lambda row: safe_int(row.get("stop_sequence")) or 0,
        )
        routes = sorted(routes_by_line.get(line_id, []), key=lambda row: row["osm_relation_id"])
        if not routes:
            line_rows.append({
                "line_id": line_id, "osm_relation_id": "", "osm_from_name": "",
                "osm_to_name": "", "inferred_direction": "unknown",
                "reference_station_count": str(len(reference)), "osm_stop_count": "0",
                "matched_station_count": "0", "reference_only_count": str(len(reference)),
                "candidate_review_count": "0",
                "osm_only_count": "0", "ambiguous_count": "0",
                "sequence_consistent_count": "0", "line_status": "osm_relation_missing",
            })
            continue

        for route in routes:
            relation_id = route["osm_relation_id"].strip()
            direction = infer_direction(route, line)
            route_stops = sorted(
                stops_by_relation.get(relation_id, []),
                key=lambda row: safe_int(row.get("stop_sequence_extracted")) or 0,
            )
            used_ids: set[str] = set()
            relation_rows: list[dict[str, str]] = []
            matched = candidate_review = ref_only = ambiguous = ordered = 0
            reviewed_candidate_ids: set[str] = set()
            confirmed_sequence_pairs: list[tuple[int, int, dict[str, str]]] = []

            for ref in reference:
                ref_seq = safe_int(ref.get("stop_sequence"))
                ref_name = ref.get("station_name_reference", "").strip()
                candidates, match_status, match_method, score = candidate_rows(ref_name, route_stops)
                if len(candidates) == 1 and match_status in {
                    "matched_normalized_name", "matched_terminus_variant"
                }:
                    osm = candidates[0]
                    osm_id = osm.get("osm_node_id", "").strip()
                    osm_seq = safe_int(osm.get("stop_sequence_extracted"))
                    if osm_id:
                        used_ids.add(osm_id)
                    matched += 1
                    row = {
                        "line_id": line_id, "osm_relation_id": relation_id,
                        "osm_from_name": route.get("from_name_osm", ""),
                        "osm_to_name": route.get("to_name_osm", ""),
                        "inferred_direction": direction,
                        "reference_sequence": str(ref_seq or ""),
                        "reference_station_name": ref_name,
                        "osm_sequence": str(osm_seq if osm_seq is not None else ""),
                        "osm_station_name": osm.get("station_name_osm", ""),
                        "osm_node_id": osm_id, "member_role": osm.get("member_role", ""),
                        "match_status": match_status, "match_method": match_method,
                        "similarity_score": f"{score:.3f}",
                        "sequence_status": "unknown",
                        "expected_osm_sequence": "",
                        "sequence_delta": "",
                        "candidate_osm_node_ids": osm_id,
                        "review_note": "",
                    }
                    if ref_seq is not None and osm_seq is not None:
                        confirmed_sequence_pairs.append((ref_seq, osm_seq, row))
                elif len(candidates) == 1:
                    osm = candidates[0]
                    osm_id = osm.get("osm_node_id", "").strip()
                    if osm_id:
                        reviewed_candidate_ids.add(osm_id)
                    candidate_review += 1
                    row = {
                        "line_id": line_id, "osm_relation_id": relation_id,
                        "osm_from_name": route.get("from_name_osm", ""),
                        "osm_to_name": route.get("to_name_osm", ""),
                        "inferred_direction": direction,
                        "reference_sequence": str(ref_seq or ""),
                        "reference_station_name": ref_name,
                        "osm_sequence": osm.get("stop_sequence_extracted", ""),
                        "osm_station_name": osm.get("station_name_osm", ""),
                        "osm_node_id": osm_id, "member_role": osm.get("member_role", ""),
                        "match_status": "name_candidate_review",
                        "match_method": "similarity_suggestion_only",
                        "similarity_score": f"{score:.3f}",
                        "sequence_status": "unknown",
                        "expected_osm_sequence": "", "sequence_delta": "",
                        "candidate_osm_node_ids": osm_id,
                        "review_note": "Suggestion de nom uniquement ; confirmer manuellement avant de valider la correspondance.",
                    }
                elif len(candidates) > 1:
                    ambiguous += 1
                    reviewed_candidate_ids.update(
                        row.get("osm_node_id", "").strip() for row in candidates
                        if row.get("osm_node_id", "").strip()
                    )
                    row = {
                        "line_id": line_id, "osm_relation_id": relation_id,
                        "osm_from_name": route.get("from_name_osm", ""),
                        "osm_to_name": route.get("to_name_osm", ""),
                        "inferred_direction": direction,
                        "reference_sequence": str(ref_seq or ""),
                        "reference_station_name": ref_name, "osm_sequence": "",
                        "osm_station_name": "", "osm_node_id": "", "member_role": "",
                        "match_status": (
                            "ambiguous_multiple_osm_candidates"
                            if match_status in {"matched_normalized_name", "matched_terminus_variant"}
                            else "similarity_candidates_review"
                        ),
                        "match_method": match_method, "similarity_score": f"{score:.3f}",
                        "sequence_status": "unknown", "expected_osm_sequence": "",
                        "sequence_delta": "",
                        "candidate_osm_node_ids": ";".join(row.get("osm_node_id", "") for row in candidates),
                        "review_note": "Aucun candidat n'est choisi automatiquement.",
                    }
                else:
                    ref_only += 1
                    row = {
                        "line_id": line_id, "osm_relation_id": relation_id,
                        "osm_from_name": route.get("from_name_osm", ""),
                        "osm_to_name": route.get("to_name_osm", ""),
                        "inferred_direction": direction,
                        "reference_sequence": str(ref_seq or ""),
                        "reference_station_name": ref_name, "osm_sequence": "",
                        "osm_station_name": "", "osm_node_id": "", "member_role": "",
                        "match_status": "reference_only", "match_method": "none",
                        "similarity_score": "0.000", "sequence_status": "unknown",
                        "expected_osm_sequence": "", "sequence_delta": "",
                        "candidate_osm_node_ids": "",
                        "review_note": "Aucun nom OSM identique ou candidat suffisamment proche.",
                    }
                relation_rows.append(row)

            # Compare relative order among confirmed name matches. Absolute
            # sequence numbers may shift when one source has unmatched stops.
            if direction != "unknown" and confirmed_sequence_pairs:
                ordered_pairs = sorted(confirmed_sequence_pairs, key=lambda item: item[0])
                oriented_sequences = [
                    osm_seq if direction == "forward" else -osm_seq
                    for _, osm_seq, _ in ordered_pairs
                ]
                for index, (_, _, row) in enumerate(ordered_pairs):
                    previous_ok = index == 0 or oriented_sequences[index] > oriented_sequences[index - 1]
                    next_ok = index == len(ordered_pairs) - 1 or oriented_sequences[index] < oriented_sequences[index + 1]
                    row["sequence_status"] = "consistent" if previous_ok and next_ok else "mismatch"
                    if row["sequence_status"] == "mismatch":
                        row["review_note"] = "L'ordre relatif de cette correspondance diffère de celui des autres noms confirmés."
                    ordered += int(row["sequence_status"] == "consistent")

            osm_only_rows = [
                row for row in route_stops
                if row.get("osm_node_id", "").strip() not in used_ids
                and row.get("osm_node_id", "").strip() not in reviewed_candidate_ids
            ]
            for osm in osm_only_rows:
                relation_rows.append({
                    "line_id": line_id, "osm_relation_id": relation_id,
                    "osm_from_name": route.get("from_name_osm", ""),
                    "osm_to_name": route.get("to_name_osm", ""),
                    "inferred_direction": direction, "reference_sequence": "",
                    "reference_station_name": "",
                    "osm_sequence": osm.get("stop_sequence_extracted", ""),
                    "osm_station_name": osm.get("station_name_osm", ""),
                    "osm_node_id": osm.get("osm_node_id", ""),
                    "member_role": osm.get("member_role", ""),
                    "match_status": "osm_only", "match_method": "none",
                    "similarity_score": "", "sequence_status": "unknown",
                    "expected_osm_sequence": "", "sequence_delta": "",
                    "candidate_osm_node_ids": osm.get("osm_node_id", ""),
                    "review_note": "Objet d'arrêt OSM sans station HTML rapprochée automatiquement.",
                })

            osm_only_count = len(osm_only_rows)
            line_status = "review_required" if (candidate_review or ref_only or osm_only_count or ambiguous or direction == "unknown") else "matched_names_review_sequence"
            line_rows.append({
                "line_id": line_id, "osm_relation_id": relation_id,
                "osm_from_name": route.get("from_name_osm", ""),
                "osm_to_name": route.get("to_name_osm", ""),
                "inferred_direction": direction,
                "reference_station_count": str(len(reference)),
                "osm_stop_count": str(len(route_stops)),
                "matched_station_count": str(matched),
                "candidate_review_count": str(candidate_review),
                "reference_only_count": str(ref_only),
                "osm_only_count": str(osm_only_count),
                "ambiguous_count": str(ambiguous),
                "sequence_consistent_count": str(ordered),
                "line_status": line_status,
            })
            station_rows.extend(relation_rows)
            totals["matched"] += matched
            totals["candidate_review"] += candidate_review
            totals["reference_only"] += ref_only
            totals["osm_only"] += osm_only_count
            totals["ambiguous"] += ambiguous
            totals["sequence_consistent"] += ordered
            totals["station_rows"] += len(relation_rows)

    return station_rows, line_rows, dict(totals)


def write_csv(path: Path, rows: list[dict[str, str]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def write_report(
    reference_lines: list[dict[str, str]],
    reference_stops: list[dict[str, str]],
    osm_routes: list[dict[str, str]],
    osm_stops: list[dict[str, str]],
    line_rows: list[dict[str, str]],
    totals: dict[str, int],
) -> None:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    status_counts: dict[str, int] = defaultdict(int)
    for row in line_rows:
        status_counts[row["line_status"]] += 1
    report = [
        "# Rapprochement des stations HTML et OSM",
        "",
        "## Résumé",
        "",
        f"- Lignes HTML : {len(reference_lines)} ; stations HTML : {len(reference_stops)}.",
        f"- Relations OSM de tramway : {len(osm_routes)} ; objets d'arrêt : {len(osm_stops)}.",
        f"- Lignes-relation comparées : {len(line_rows)}.",
        f"- Correspondances confirmées par nom normalisé : {totals.get('matched', 0)}.",
        f"- Suggestions de noms à vérifier manuellement : {totals.get('candidate_review', 0)}.",
        f"- Stations HTML sans correspondance automatique : {totals.get('reference_only', 0)}.",
        f"- Objets OSM sans correspondance HTML : {totals.get('osm_only', 0)}.",
        f"- Correspondances ambiguës : {totals.get('ambiguous', 0)}.",
        f"- Correspondances dont l'ordre concorde avec la direction inférée : {totals.get('sequence_consistent', 0)}.",
        "",
        "## Résultats par relation OSM",
        "",
        "| Ligne | Relation | De → vers (OSM) | Sens inféré | HTML | OSM | Noms confirmés | À vérifier | HTML seul | OSM seul | Ambigus | Ordre cohérent | Statut |",
        "|---|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for row in line_rows:
        report.append(
            f"| {row['line_id']} | {row['osm_relation_id']} | {row['osm_from_name']} → {row['osm_to_name']} "
            f"| {row['inferred_direction']} | {row['reference_station_count']} | {row['osm_stop_count']} "
            f"| {row['matched_station_count']} | {row['candidate_review_count']} | {row['reference_only_count']} "
            f"| {row['osm_only_count']} | {row['ambiguous_count']} | {row['sequence_consistent_count']} | {row['line_status']} |"
        )
    report.extend([
        "",
        "## Interprétation",
        "",
        "- Les noms sont comparés après normalisation de casse, accents et ponctuation. Le libellé source reste inchangé.",
        "- Le retrait du mot `Terminus` sert uniquement à proposer une correspondance de nom, sans réécriture.",
        "- Les ressemblances approximatives restent des suggestions `name_candidate_review` ; elles ne sont pas comptées comme correspondances confirmées ni évaluées par leur séquence.",
        "- `similarity_score` est un score lexical heuristique (pas une probabilité) ; le seuil de proposition est configurable et n'a pas été calibré comme modèle de décision.",
        "- Le sens d'une relation est inféré à partir de ses champs OSM `from`/`to` et des terminus HTML. Un sens `unknown` exige une revue.",
        "- L'ordre est comparé de façon relative parmi les noms confirmés ; les numéros absolus peuvent différer si une source contient des arrêts non rapprochés. L'ordre HTML affiché n'est pas présenté comme un ordre officiel certifié.",
        "- La page HTML est une source secondaire et OSM une source cartographique contributive ; ce rapprochement n'établit pas la vérité officielle du réseau.",
        "- Aucune donnée Bronze ou Silver source n'est modifiée, fusionnée ou supprimée.",
        "",
        "## Fichiers sources",
        "",
        f"- `{REFERENCE_LINES_FILE.relative_to(ROOT).as_posix()}`",
        f"- `{REFERENCE_STOPS_FILE.relative_to(ROOT).as_posix()}`",
        f"- `{OSM_ROUTES_FILE.relative_to(ROOT).as_posix()}`",
        f"- `{OSM_STOPS_FILE.relative_to(ROOT).as_posix()}`",
        "",
        "## Fichiers produits",
        "",
        f"- `{STATION_OUTPUT.relative_to(ROOT).as_posix()}` : détail station par station et relation OSM.",
        f"- `{LINE_OUTPUT.relative_to(ROOT).as_posix()}` : résumé par relation OSM.",
        f"- `{REPORT_OUTPUT.relative_to(ROOT).as_posix()}` : synthèse lisible.",
        "",
        "## Limites",
        "",
        "Une correspondance de nom n'atteste ni la position exacte ni l'identité officielle de deux stations. Les écarts d'ordre, noms proches, correspondances entre lignes et stations desservies sur plusieurs lignes doivent être examinés avant de construire Gold.",
        "",
    ])
    REPORT_OUTPUT.write_text("\n".join(report), encoding="utf-8")


def main() -> int:
    reference_lines = read_csv(REFERENCE_LINES_FILE, {"line_id", "terminus_start", "terminus_end"})
    reference_stops = read_csv(REFERENCE_STOPS_FILE, {"line_id", "stop_sequence", "station_name_reference"})
    osm_routes = read_csv(OSM_ROUTES_FILE, {"osm_relation_id", "line_id", "from_name_osm", "to_name_osm"})
    osm_stops = read_csv(OSM_STOPS_FILE, {"osm_relation_id", "line_id", "stop_sequence_extracted", "osm_node_id", "station_name_osm", "member_role"})

    station_rows, line_rows, totals = build_outputs(
        reference_lines, reference_stops, osm_routes, osm_stops
    )
    write_csv(STATION_OUTPUT, station_rows, STATION_FIELDS)
    write_csv(LINE_OUTPUT, line_rows, LINE_FIELDS)
    write_report(reference_lines, reference_stops, osm_routes, osm_stops, line_rows, totals)

    print("Rapprochement HTML/OSM terminé.")
    print(f"Détail des stations : {STATION_OUTPUT.relative_to(ROOT)}")
    print(f"Résumé des lignes : {LINE_OUTPUT.relative_to(ROOT)}")
    print(f"Rapport : {REPORT_OUTPUT.relative_to(ROOT)}")
    print(
        "Résultats : "
        f"{totals.get('matched', 0)} correspondances confirmées, "
        f"{totals.get('candidate_review', 0)} suggestions à vérifier, "
        f"{totals.get('reference_only', 0)} HTML seuls, "
        f"{totals.get('osm_only', 0)} OSM seuls, "
        f"{totals.get('ambiguous', 0)} ambigus."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
