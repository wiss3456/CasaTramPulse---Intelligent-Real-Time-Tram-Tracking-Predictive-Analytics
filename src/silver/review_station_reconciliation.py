"""Review unresolved HTML/OSM station candidates using both route directions.

This creates an auditable decision overlay. It never edits the original
reconciliation output or the HTML/OSM Silver source files.
"""

from __future__ import annotations

import csv
import json
import math
import re
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
RECON_DIR = ROOT / "data" / "silver" / "reconciliation"
OSM_DIR = ROOT / "data" / "silver" / "osm"
GOLD_DIR = ROOT / "data" / "gold" / "network"
REPORT_DIR = ROOT / "reports" / "reconciliation"
BASE_DECISIONS = RECON_DIR / "reconciliation_decisions.csv"
OSM_STOPS = OSM_DIR / "osm_line_stops.csv"
REVIEW_FILE = RECON_DIR / "reconciliation_final_decisions.csv"
REPORT_FILE = REPORT_DIR / "final_reconciliation_review.md"
MAP_FILE = REPORT_DIR / "reconciliation_review_map.html"

EXCLUDED_KNOWN_AMBIGUITY = ("T3", "17", "Idriss El Allam")
MAX_OPPOSITE_DIRECTION_DISTANCE_M = 50.0
MIN_LEXICAL_SCORE = 0.80

REVIEW_FIELDS = [
    "line_id", "osm_relation_id", "inferred_direction", "reference_sequence",
    "reference_station_name", "osm_sequence", "osm_station_name", "osm_node_id",
    "original_match_status", "original_decision", "confidence", "review_decision",
    "review_status", "opposite_direction_distance_m", "review_evidence",
    "review_justification", "candidate_osm_node_ids",
]


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"Fichier requis introuvable : {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        return [dict(row) for row in csv.DictReader(source)]


def write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def as_int(value: Any) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def as_float(value: Any) -> float | None:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def normalize(value: str) -> str:
    text = unicodedata.normalize("NFKD", value.casefold())
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def distance_m(left: dict[str, str], right: dict[str, str]) -> float | None:
    lat1, lon1 = as_float(left.get("latitude")), as_float(left.get("longitude"))
    lat2, lon2 = as_float(right.get("latitude")), as_float(right.get("longitude"))
    if None in (lat1, lon1, lat2, lon2):
        return None
    radius = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)  # type: ignore[arg-type]
    d_phi = math.radians(lat2 - lat1)  # type: ignore[operator]
    d_lambda = math.radians(lon2 - lon1)  # type: ignore[operator]
    value = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * radius * math.atan2(math.sqrt(value), math.sqrt(max(0.0, 1 - value)))


def review(unresolved: list[dict[str, str]], osm_stops: list[dict[str, str]]) -> list[dict[str, Any]]:
    stop_by_key = {
        (row.get("osm_relation_id", ""), row.get("osm_node_id", "")): row
        for row in osm_stops
    }
    groups: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
    for row in unresolved:
        if row.get("reference_sequence") and row.get("reference_station_name"):
            key = (row["line_id"], row["reference_sequence"], row["reference_station_name"])
            groups[key].append(row)

    group_result: dict[tuple[str, str, str], tuple[str, str, float | None, str]] = {}
    for key, rows in groups.items():
        line_id, reference_sequence, reference_name = key
        direction_rows = [row for row in rows if row.get("osm_node_id")]
        objects = [
            stop_by_key[(row.get("osm_relation_id", ""), row.get("osm_node_id", ""))]
            for row in direction_rows
            if (row.get("osm_relation_id", ""), row.get("osm_node_id", "")) in stop_by_key
        ]
        pair_distance = distance_m(objects[0], objects[1]) if len(objects) == 2 else None
        decisions = {row.get("decision", "") for row in rows}
        directions = {row.get("inferred_direction", "") for row in direction_rows}
        osm_names = {normalize(row.get("station_name_osm", "")) for row in objects}
        # The original reconciler checks relative order against established
        # anchors. Absolute indexes may differ when the sources include stops
        # that the other source omits, so do not require index equality here.
        sequence_aligned = len(direction_rows) == 2 and all(
            "ordre=True" in row.get("evidence", "") for row in direction_rows
        )

        scores = []
        for row in rows:
            score_match = re.search(r"Score lexical heuristique=([0-9]+(?:\.[0-9]+)?)", row.get("evidence", ""))
            score = as_float(score_match.group(1)) if score_match else None
            if score is not None:
                scores.append(score)
        known_idriss_case = (
            line_id == EXCLUDED_KNOWN_AMBIGUITY[0]
            and reference_sequence == EXCLUDED_KNOWN_AMBIGUITY[1]
            and normalize(reference_name) == normalize(EXCLUDED_KNOWN_AMBIGUITY[2])
        )
        qualifies = (
            decisions == {"STRONG_CANDIDATE"}
            and len(direction_rows) == 2
            and directions == {"forward", "reverse"}
            and len(objects) == 2
            and len(osm_names) == 1
            and sequence_aligned
            and pair_distance is not None
            and pair_distance <= MAX_OPPOSITE_DIRECTION_DISTANCE_M
            and len(scores) == 2
            and min(scores) >= MIN_LEXICAL_SCORE
            and not known_idriss_case
        )

        names = sorted({row.get("osm_station_name", "") for row in direction_rows})
        nodes = sorted({row.get("osm_node_id", "") for row in direction_rows})
        if qualifies:
            decision = "CONFIRMED_MATCH"
            status = "reviewed_accepted"
            confidence = "high_internal_evidence"
            evidence = (
                f"HTML name '{reference_name}' aligns with OSM name '{names[0]}'; "
                f"candidate appears in both OSM directions, sequence positions agree with the HTML order, "
                f"and the two directional stop objects are {pair_distance:.1f} m apart "
                f"(OSM nodes {', '.join(nodes)})."
            )
            justification = (
                "Accepted as an internal HTML–OSM reconciliation from concordant name, bidirectional "
                "sequence and coordinate evidence. This does not certify the operator's official naming."
            )
        elif known_idriss_case:
            decision = "PENDING_MANUAL_REVIEW"
            status = "pending_manual_review"
            confidence = "ambiguous_label"
            evidence = (
                f"Two directional OSM objects named '{names[0] if names else ''}' are {pair_distance:.1f} m apart "
                "and occur at the expected sequence, but the OSM label combines El Allam and El Harti; "
                "the HTML reference treats these as distinct stations on T3 and T4."
            )
            justification = "Keep unresolved until a source distinguishes the T3 station identity; do not transfer or rename it."
        else:
            original = {row.get("decision", "") for row in rows}
            decision = next(iter(original)) if len(original) == 1 else "PENDING_MANUAL_REVIEW"
            status = "pending_manual_review"
            confidence = "insufficient_combined_evidence"
            evidence = "Candidate did not satisfy all bidirectional name, sequence and coordinate review conditions."
            justification = "Retain the candidate without accepting or changing the HTML/OSM association."
        group_result[key] = (decision, evidence, pair_distance, justification)

    result: list[dict[str, Any]] = []
    for row in unresolved:
        line, seq, name = row.get("line_id", ""), row.get("reference_sequence", ""), row.get("reference_station_name", "")
        if seq and name and (line, seq, name) in group_result:
            decision, evidence, pair_distance, justification = group_result[(line, seq, name)]
            is_confirmed = decision == "CONFIRMED_MATCH"
            confidence = "high_internal_evidence" if is_confirmed else "insufficient_combined_evidence"
            status = "reviewed_accepted" if is_confirmed else "pending_manual_review"
            if decision == "PENDING_MANUAL_REVIEW":
                confidence = "ambiguous_label"
            result.append({
                **row,
                "original_decision": row.get("decision", ""),
                "confidence": confidence,
                "review_decision": decision,
                "review_status": status,
                "opposite_direction_distance_m": "" if pair_distance is None else f"{pair_distance:.1f}",
                "review_evidence": evidence,
                "review_justification": justification,
            })
        else:
            decision = row.get("decision", "")
            evidence = row.get("evidence", "")
            if decision == "UNRESOLVED_OSM_ONLY":
                status, confidence = "pending_manual_review", "no_html_candidate"
                justification = "OSM arrêt non associé à une occurrence HTML; ne pas conclure qu'il s'agit d'une station supplémentaire."
            elif decision == "UNRESOLVED_HTML_ONLY":
                status, confidence = "pending_manual_review", "no_osm_candidate"
                justification = "Aucun candidat OSM exploitable dans cette relation; le nom HTML reste conservé sans coordonnées OSM."
            else:
                status, confidence = "pending_manual_review", "positional_only"
                justification = "La position dans la séquence seule ne suffit pas à confirmer une identité de station."
            result.append({
                **row,
                "original_decision": decision,
                "confidence": confidence,
                "review_decision": decision if decision else "PENDING_MANUAL_REVIEW",
                "review_status": status,
                "opposite_direction_distance_m": "",
                "review_evidence": evidence,
                "review_justification": justification,
            })
    return result


def write_report(rows: list[dict[str, Any]]) -> None:
    counts: dict[str, int] = defaultdict(int)
    for row in rows:
        counts[row["review_decision"]] += 1
    accepted_groups = {
        (row["line_id"], row["reference_sequence"], row["reference_station_name"])
        for row in rows if row["review_decision"] == "CONFIRMED_MATCH"
    }
    pending_groups = {
        (row["line_id"], row["reference_sequence"], row["reference_station_name"])
        for row in rows if row.get("reference_sequence") and row.get("reference_station_name")
        and row["review_status"] == "pending_manual_review"
    }
    lines = [
        "# Revue finale de réconciliation HTML–OSM",
        "",
        "Cette revue conserve les sources HTML et OSM inchangées. Les confirmations ci-dessous signifient une concordance interne entre nom, ordre dans les deux directions et proximité des objets OSM; elles ne certifient pas la nomenclature officielle.",
        "",
        f"- Lignes de décision examinées : {len(rows)} (lignes directionnelles incluses).",
        f"- Occurrences HTML candidates confirmées en interne : {len(accepted_groups)}.",
        f"- Occurrences HTML restant à examiner : {len(pending_groups)}.",
        f"- Décisions par enregistrement : {dict(sorted(counts.items()))}.",
        "",
        "## Règle de revue appliquée",
        "",
        f"Une proposition est acceptée uniquement si elle apparaît dans les deux directions, si l'ordre OSM correspond à l'ordre HTML dans les deux sens, si les noms OSM concordent, si le score lexical existant est au moins {MIN_LEXICAL_SCORE:.2f}, et si les deux objets directionnels sont distants d'au plus {MAX_OPPOSITE_DIRECTION_DISTANCE_M:.0f} m.",
        "Le cas T3 « Idriss El Allam » reste en revue : le libellé OSM « El Allam-El Harti » est ambigu au regard des deux stations distinctes documentées dans le projet.",
        "",
        "## Cas restant en revue",
        "",
        "- Technopark (T1) : aucun candidat OSM fourni par la réconciliation.",
        "- Idriss El Allam (T3) : objets OSM proches et ordre cohérent, mais libellé OSM combiné ambigu.",
        "- Idriss El Harti (T4) : aucun candidat OSM dans cette ligne; le candidat T3 n'est pas réutilisé.",
        "- Zone Industrielle (T4) : seul candidat positionnel Attacharouk; l'ordre seul ne prouve pas l'identité.",
        "- Les objets OSM seuls (notamment Centre de Maintenance et Attacharouk) restent documentés sans les déclarer stations HTML supplémentaires.",
        "",
        "## Limites",
        "",
        "Les deux sens d'une même source OSM ne constituent pas une validation indépendante. Les décisions acceptées sont des rapprochements internes exploitables pour le modèle; elles ne démontrent pas l'exactitude officielle du nom ni la réalité terrain. Les cas incertains ne sont pas fusionnés ni complétés par des données inventées.",
        "",
    ]
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_FILE.write_text("\n".join(lines), encoding="utf-8")


def write_map(review_rows: list[dict[str, Any]]) -> None:
    """Create a dependency-free interactive SVG map from OSM Gold geometry."""
    segments = read_csv(GOLD_DIR / "route_segments.csv")
    stops = read_csv(OSM_STOPS)
    automatic_rows = read_csv(RECON_DIR / "reconciliation_decisions.csv")
    ways_by_key: dict[tuple[str, str, str, str], list[dict[str, str]]] = defaultdict(list)
    for segment in segments:
        key = (segment["line_id"], segment["osm_relation_id"], segment["direction"], segment["osm_way_id"])
        ways_by_key[key].append(segment)
    ways = []
    for key, rows in ways_by_key.items():
        rows.sort(key=lambda row: as_int(row.get("segment_sequence")) or 0)
        points = [{"lat": as_float(rows[0]["start_latitude"]), "lon": as_float(rows[0]["start_longitude"])}]
        points.extend({"lat": as_float(row["end_latitude"]), "lon": as_float(row["end_longitude"])} for row in rows)
        ways.append({"line": key[0], "relation": key[1], "direction": key[2], "way": key[3], "points": points})

    review_by_stop = {
        (row.get("osm_relation_id", ""), row.get("osm_node_id", "")): row
        for row in review_rows if row.get("osm_node_id")
    }
    automatic_by_stop = {
        (row.get("osm_relation_id", ""), row.get("osm_node_id", "")): row
        for row in automatic_rows
        if row.get("decision") in {"AUTO_MATCH", "AUTO_MATCH_TERMINUS", "AUTO_MATCH_MULTILINGUAL"}
    }
    direction_by_relation = {row.get("osm_relation_id", ""): row.get("inferred_direction", "") for row in automatic_rows}
    markers = []
    for stop in stops:
        reviewed = review_by_stop.get((stop.get("osm_relation_id", ""), stop.get("osm_node_id", "")), {})
        automatic = automatic_by_stop.get((stop.get("osm_relation_id", ""), stop.get("osm_node_id", "")), {})
        if reviewed.get("review_decision") == "CONFIRMED_MATCH" or automatic:
            category = "accepted"
        elif reviewed.get("review_status") == "pending_manual_review":
            category = "pending"
        else:
            category = "osm-only"
        markers.append({
            "line": stop.get("line_id", ""), "relation": stop.get("osm_relation_id", ""),
            "direction": direction_by_relation.get(stop.get("osm_relation_id", ""), "unknown"),
            "seq": stop.get("stop_sequence_extracted", ""), "name": stop.get("station_name_osm", ""),
            "node": stop.get("osm_node_id", ""), "lat": as_float(stop.get("latitude")),
            "lon": as_float(stop.get("longitude")), "reference": reviewed.get("reference_station_name", "") or automatic.get("reference_station_name", ""),
            "review": reviewed.get("review_decision", "") or automatic.get("decision", "no_html_match"), "category": category,
        })
    payload = json.dumps({"ways": ways, "stops": markers}, ensure_ascii=False, separators=(",", ":"))
    html = r'''<!doctype html><html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Revue HTML–OSM CasaTram</title><style>
body{font:14px system-ui;margin:0;color:#19242e;background:#f5f7f9}header{background:white;padding:12px 18px;border-bottom:1px solid #cbd5df}h1{font-size:18px;margin:0 0 5px}.controls{display:flex;gap:14px;align-items:center;flex-wrap:wrap}.map{height:calc(100vh - 112px);touch-action:none}svg{width:100%;height:100%;background:#edf2f4}.way{fill:none;stroke-width:2;opacity:.75;vector-effect:non-scaling-stroke}.T1{stroke:#d35400}.T2{stroke:#258039}.T3{stroke:#1769aa}.T4{stroke:#8e44ad}.stop{stroke:#263238;stroke-width:1.5;vector-effect:non-scaling-stroke}.accepted{fill:#21a366}.pending{fill:#f0a020}.osm-only{fill:#fff}.label{font-size:12px;paint-order:stroke;stroke:#fff;stroke-width:3px;stroke-linejoin:round;pointer-events:none}.legend{padding-left:16px;color:#465}.legend span{margin-right:12px}</style><header><h1>Revue géographique des candidats HTML–OSM</h1><div class="controls"><label>Ligne <select id="line"><option value="all">Toutes</option><option>T1</option><option>T2</option><option>T3</option><option>T4</option></select></label><label>Direction <select id="direction"><option value="all">Toutes</option><option>forward</option><option>reverse</option></select></label><label><input id="candidates" type="checkbox"> Candidats seulement</label><label><input id="labels" type="checkbox"> Afficher les noms des candidats</label><button id="reset">Réinitialiser la vue</button></div><div class="legend"><span>Vert : association revue</span><span>Orange : revue manuelle</span><span>Blanc : arrêt OSM sans association HTML</span><span>Couleurs : géométries de ligne</span></div><div>Carte hors ligne basée sur les coordonnées OSM Silver/Gold, sans fond cartographique tiers. Survole un arrêt pour voir son nom, son identifiant et la décision.</div></header><div class="map"><svg id="svg" viewBox="0 0 1200 760"><g id="scene"></g></svg></div><script id="data" type="application/json">__DATA__</script><script>
const d=JSON.parse(document.getElementById('data').textContent),svg=document.getElementById('svg'),scene=document.getElementById('scene'),all=[...d.ways.flatMap(w=>w.points),...d.stops].filter(p=>p.lat!==null&&p.lon!==null),minX=Math.min(...all.map(p=>p.lon)),maxX=Math.max(...all.map(p=>p.lon)),minY=Math.min(...all.map(p=>p.lat)),maxY=Math.max(...all.map(p=>p.lat)),cos=Math.cos(((minY+maxY)/2)*Math.PI/180),W=1200,H=760;function xy(p){let x=(p.lon-minX)*cos,y=maxY-p.lat,s=Math.min((W-90)/((maxX-minX)*cos||1),(H-90)/((maxY-minY)||1));return [(W-(maxX-minX)*cos*s)/2+x*s,(H-(maxY-minY)*s)/2+y*s]}const nodes=[];for(const w of d.ways){let el=document.createElementNS('http://www.w3.org/2000/svg','polyline');el.setAttribute('class','way '+w.line);el.dataset.line=w.line;el.dataset.direction=w.direction;el.setAttribute('points',w.points.map(p=>xy(p).join(',')).join(' '));let t=document.createElementNS('http://www.w3.org/2000/svg','title');t.textContent=`${w.line} ${w.direction}, way ${w.way}`;el.append(t);scene.append(el);nodes.push(el)}for(const p of d.stops){let [x,y]=xy(p),g=document.createElementNS('http://www.w3.org/2000/svg','g');g.dataset.line=p.line;g.dataset.direction=p.direction;g.dataset.category=p.category;let c=document.createElementNS('http://www.w3.org/2000/svg','circle');c.setAttribute('class','stop '+p.category);c.setAttribute('cx',x);c.setAttribute('cy',y);c.setAttribute('r',p.category==='accepted'||p.category==='pending'?'5':'3');let title=document.createElementNS('http://www.w3.org/2000/svg','title');title.textContent=`${p.line} ${p.direction} — ${p.name} (OSM ${p.node})${p.reference?' ↔ HTML: '+p.reference:''}; ${p.review}`;c.append(title);g.append(c);let label=document.createElementNS('http://www.w3.org/2000/svg','text');label.setAttribute('class','label');label.setAttribute('x',x+7);label.setAttribute('y',y-6);label.textContent=p.reference||p.name;label.style.display='none';g.append(label);g._label=label;scene.append(g);nodes.push(g)}function filter(){for(const n of nodes){let ok=(line.value==='all'||n.dataset.line===line.value)&&(direction.value==='all'||n.dataset.direction===direction.value);if(candidates.checked&&n.classList.contains('stop'))ok=ok&&n.dataset.category!=='osm-only';n.style.display=ok?'':'none';if(n._label)n._label.style.display=ok&&labels.checked?'':'none'}}line.onchange=direction.onchange=candidates.onchange=labels.onchange=filter;let view={x:0,y:0,k:1};function apply(){scene.setAttribute('transform',`translate(${view.x} ${view.y}) scale(${view.k})`)}let drag=null;svg.onpointerdown=e=>{drag=[e.clientX,e.clientY,view.x,view.y];svg.setPointerCapture(e.pointerId)};svg.onpointermove=e=>{if(drag){view.x=drag[2]+e.clientX-drag[0];view.y=drag[3]+e.clientY-drag[1];apply()}};svg.onpointerup=()=>drag=null;svg.onwheel=e=>{e.preventDefault();view.k=Math.min(15,Math.max(.7,view.k*(e.deltaY<0?1.15:.87)));apply()};document.getElementById('reset').onclick=()=>{view={x:0,y:0,k:1};apply()};
</script></html>'''.replace("__DATA__", payload)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    MAP_FILE.write_text(html, encoding="utf-8")


def main() -> int:
    automatic = {"AUTO_MATCH", "AUTO_MATCH_TERMINUS", "AUTO_MATCH_MULTILINGUAL"}
    unresolved = [row for row in read_csv(BASE_DECISIONS) if row.get("decision") not in automatic]
    rows = review(unresolved, read_csv(OSM_STOPS))
    write_csv(REVIEW_FILE, rows, REVIEW_FIELDS)
    write_report(rows)
    write_map(rows)
    accepted = sum(row["review_decision"] == "CONFIRMED_MATCH" for row in rows)
    accepted_groups = len({(r["line_id"], r["reference_sequence"], r["reference_station_name"]) for r in rows if r["review_decision"] == "CONFIRMED_MATCH"})
    print(f"Revue écrite : {REVIEW_FILE.relative_to(ROOT)}")
    print(f"Rapport écrit : {REPORT_FILE.relative_to(ROOT)}")
    print(f"Carte interactive écrite : {MAP_FILE.relative_to(ROOT)}")
    print(f"Associations directionnelles acceptées : {accepted}; occurrences HTML confirmées en interne : {accepted_groups}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
