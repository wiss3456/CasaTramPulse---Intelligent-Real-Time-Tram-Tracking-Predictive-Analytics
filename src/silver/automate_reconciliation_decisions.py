"""Classe les résultats HTML/OSM sans modifier les sources."""

from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INPUT_FILE = ROOT / "data" / "silver" / "reconciliation" / "station_reconciliation.csv"
OUTPUT_FILE = ROOT / "data" / "silver" / "reconciliation" / "reconciliation_decisions.csv"

REQUIRED = {
    "line_id", "osm_relation_id", "inferred_direction", "reference_sequence",
    "reference_station_name", "osm_sequence", "osm_station_name", "osm_node_id",
    "match_status", "similarity_score", "sequence_status", "candidate_osm_node_ids",
    "review_note",
}
FIELDS = [
    "line_id", "osm_relation_id", "inferred_direction", "reference_sequence",
    "reference_station_name", "osm_sequence", "osm_station_name", "osm_node_id",
    "original_match_status", "decision", "confidence", "evidence",
    "justification", "candidate_osm_node_ids",
]
CONFIRMED = {"matched_normalized_name", "matched_multilingual_name", "matched_terminus_variant"}
AMBIGUOUS = {"ambiguous_multiple_osm_candidates", "similarity_candidates_review"}


def read_input() -> list[dict[str, str]]:
    if not INPUT_FILE.is_file():
        raise FileNotFoundError(f"Fichier de rapprochement absent : {INPUT_FILE}")
    with INPUT_FILE.open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        missing = sorted(REQUIRED - set(reader.fieldnames or []))
        if missing:
            raise ValueError(f"Colonnes absentes : {', '.join(missing)}")
        return [dict(row) for row in reader]


def as_int(value: str) -> int | None:
    try:
        return int(value.strip())
    except (AttributeError, ValueError):
        return None


def oriented_sequence(row: dict[str, str]) -> int | None:
    sequence = as_int(row.get("osm_sequence", ""))
    if sequence is None:
        return None
    if row.get("inferred_direction") == "forward":
        return sequence
    if row.get("inferred_direction") == "reverse":
        return -sequence
    return None


def anchors_for(group: list[dict[str, str]]) -> list[tuple[int, int]]:
    anchors = []
    for item in group:
        if item.get("match_status") not in CONFIRMED:
            continue
        html_seq = as_int(item.get("reference_sequence", ""))
        osm_seq = oriented_sequence(item)
        if html_seq is not None and osm_seq is not None:
            anchors.append((html_seq, osm_seq))
    return anchors


def order_consistent(row: dict[str, str], anchors: list[tuple[int, int]]) -> bool | None:
    html_seq = as_int(row.get("reference_sequence", ""))
    osm_seq = oriented_sequence(row)
    if html_seq is None or osm_seq is None or not anchors:
        return None
    before = [osm for ref, osm in anchors if ref < html_seq]
    after = [osm for ref, osm in anchors if ref > html_seq]
    return all(value < osm_seq for value in before) and all(osm_seq < value for value in after)


def find_positional_candidate(
    row: dict[str, str], group: list[dict[str, str]], anchors: list[tuple[int, int]]
) -> dict[str, str] | None:
    html_seq = as_int(row.get("reference_sequence", ""))
    name = row.get("reference_station_name", "").casefold()
    if html_seq is None or (row.get("line_id") == "T4" and name == "idriss el harti"):
        return None
    before = [(ref, osm) for ref, osm in anchors if ref < html_seq]
    after = [(ref, osm) for ref, osm in anchors if ref > html_seq]
    if not before or not after:
        return None
    left_ref, left_osm = max(before, key=lambda pair: pair[0])
    right_ref, right_osm = min(after, key=lambda pair: pair[0])
    if right_ref - left_ref != 2 or html_seq != left_ref + 1 or right_osm <= left_osm:
        return None
    candidates = [
        item for item in group
        if item.get("match_status") == "osm_only"
        and (position := oriented_sequence(item)) is not None
        and left_osm < position < right_osm
    ]
    return candidates[0] if len(candidates) == 1 else None


def classify(row: dict[str, str], group: list[dict[str, str]]) -> dict[str, str]:
    status = row.get("match_status", "")
    anchors = anchors_for(group)
    score = row.get("similarity_score", "")
    decision, confidence = "AMBIGUOUS", "low"
    evidence = f"Statut initial : {status}."
    explanation = row.get("review_note", "").strip()
    candidate_ids = row.get("candidate_osm_node_ids", "")

    if status in {"matched_normalized_name", "matched_multilingual_name"}:
        if row.get("sequence_status") == "mismatch":
            decision, confidence = "SEQUENCE_CONFLICT", "high"
            explanation = "Le nom est rapproché, mais son ordre relatif contredit les repères confirmés."
        elif status == "matched_multilingual_name":
            decision, confidence = "AUTO_MATCH_MULTILINGUAL", "medium"
            explanation = "Statut multilingue hérité du rapprochement initial; identité terrain non certifiée."
        else:
            decision, confidence = "AUTO_MATCH", "high"
            explanation = "Nom identique après normalisation; ceci ne certifie pas l'identité terrain."
    elif status == "matched_terminus_variant":
        decision, confidence = "AUTO_MATCH_TERMINUS", "high"
        explanation = "Variante du libellé Terminus; le nom source reste inchangé."
    elif status == "name_candidate_review":
        consistent = order_consistent(row, anchors)
        if consistent is False or row.get("sequence_status") == "mismatch":
            decision, confidence = "SEQUENCE_CONFLICT", "medium"
            explanation = "Nom proche, mais ordre incompatible avec les correspondances confirmées."
        elif consistent is True:
            decision, confidence = "STRONG_CANDIDATE", "medium"
            explanation = "Nom proche et ordre compatible; candidat à examiner, pas une confirmation."
        else:
            decision, confidence = "AMBIGUOUS", "low"
            explanation = "Le nom est proche, mais aucun repère d'ordre exploitable ne le corrobore."
        evidence = f"Score lexical heuristique={score}; ordre={consistent}."
    elif status in AMBIGUOUS:
        decision, confidence = "AMBIGUOUS", "low"
        evidence = f"Candidats OSM : {candidate_ids}."
        explanation = "Plusieurs candidats; aucun n'est sélectionné automatiquement."
    elif status == "reference_only":
        positional = find_positional_candidate(row, group, anchors)
        if positional:
            decision, confidence = "POSITIONAL_CANDIDATE", "low"
            candidate_ids = positional.get("osm_node_id", "")
            evidence = (
                f"Objet {positional.get('osm_station_name', '')}, nœud {candidate_ids}, "
                "entre deux repères confirmés."
            )
            explanation = "Association proposée uniquement par position; validation nécessaire."
        else:
            decision, confidence = "UNRESOLVED_HTML_ONLY", "low"
            evidence = "Aucun candidat lexical ou positionnel unique."
            if row.get("line_id") == "T4" and row.get("reference_station_name", "").casefold() == "idriss el harti":
                explanation = "Exception connue : distincte d'Idriss El Allam (T3); ne pas fusionner."
            else:
                explanation = "Aucune correspondance suffisamment étayée dans cette relation OSM."
    elif status == "osm_only":
        decision, confidence = "UNRESOLVED_OSM_ONLY", "low"
        evidence = f"Nœud OSM={row.get('osm_node_id', '')}; séquence={row.get('osm_sequence', '')}."
        explanation = "Objet OSM sans rapprochement HTML; différence de nom ou de représentation possible."

    return {
        "line_id": row.get("line_id", ""),
        "osm_relation_id": row.get("osm_relation_id", ""),
        "inferred_direction": row.get("inferred_direction", ""),
        "reference_sequence": row.get("reference_sequence", ""),
        "reference_station_name": row.get("reference_station_name", ""),
        "osm_sequence": row.get("osm_sequence", ""),
        "osm_station_name": row.get("osm_station_name", ""),
        "osm_node_id": row.get("osm_node_id", ""),
        "original_match_status": status,
        "decision": decision,
        "confidence": confidence,
        "evidence": evidence,
        "justification": explanation,
        "candidate_osm_node_ids": candidate_ids,
    }


def main() -> int:
    rows = read_input()
    grouped: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        grouped[(row.get("line_id", ""), row.get("osm_relation_id", ""))].append(row)
    decisions = [classify(row, group) for group in grouped.values() for row in group]

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT_FILE.open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(decisions)

    counts: dict[str, int] = defaultdict(int)
    for row in decisions:
        counts[row["decision"]] += 1
    print(f"Décisions écrites : {OUTPUT_FILE.relative_to(ROOT)}")
    print(f"Lignes analysées : {len(decisions)}")
    for decision in sorted(counts):
        print(f"  {decision}: {counts[decision]}")
    print("Aucune donnée source Bronze/Silver n'a été modifiée.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
