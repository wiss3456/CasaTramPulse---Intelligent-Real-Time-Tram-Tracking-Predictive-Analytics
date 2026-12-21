"""Contrôle qualité autonome des références extraites de la page HTML CasaTram.


"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd
import pyarrow as pa


ROOT = Path(__file__).resolve().parents[2]
LINES_FILE = ROOT / "data" / "silver" / "reference" / "reference_lines.csv"
STOPS_FILE = ROOT / "data" / "silver" / "reference" / "reference_line_stops.csv"
MANIFEST_FILE = ROOT / "data" / "bronze" / "metadata" / "web_reference_manifest.json"
REPORT_DIR = ROOT / "reports" / "quality"
REPORT_FILE = REPORT_DIR / "html_quality_report.md"
ISSUES_FILE = REPORT_DIR / "html_quality_issues.csv"

EXPECTED_LINES = {"T1", "T2", "T3", "T4"}
LINE_COLUMNS = {
    "line_id", "terminus_start", "terminus_end", "announced_station_count",
    "announced_count_basis", "extracted_station_count",
    "count_difference_extracted_minus_announced", "source_order_id", "source_name",
    "source_status", "source_url", "source_snapshot_path", "source_sha256",
    "retrieved_at_utc", "verification_status",
}
STOP_COLUMNS = {
    "line_id", "source_order_id", "stop_sequence", "sequence_basis",
    "station_name_reference", "station_slug", "station_url", "href_line_id",
    "url_line_matches_context", "source_name", "source_status", "source_url",
    "source_snapshot_path", "source_sha256", "retrieved_at_utc",
    "verification_status",
}
PROVENANCE_COLUMNS = (
    "source_name", "source_status", "source_url", "source_snapshot_path",
    "source_sha256", "retrieved_at_utc", "verification_status",
)
ISSUE_COLUMNS = (
    "issue_id", "severity", "category", "issue_type", "line_id", "station_name",
    "issue_description", "current_value", "proposed_correction", "evidence_needed",
    "status",
)
SEVERITY_ORDER = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}
ALLOWED_STATUSES = {
    "detected", "pending_manual_review", "confirmed", "false_positive", "resolved"
}
KNOWN_IDRISS = {
    ("T3", "idriss el allam"),
    ("T4", "idriss el harti"),
}


class QualityCheck:
    """Collecte les constats sans jamais modifier les données d'entrée."""

    def __init__(self) -> None:
        self.issues: list[dict[str, str]] = []
        self.category_results: dict[str, list[str]] = defaultdict(list)
        self.data_engine = "Pandas + PyArrow"

    def issue(
        self,
        severity: str,
        category: str,
        issue_type: str,
        description: str,
        *,
        line_id: str = "",
        station_name: str = "",
        current_value: str = "",
        proposed_correction: str = "",
        evidence_needed: str = "",
        status: str = "detected",
    ) -> None:
        if status not in ALLOWED_STATUSES:
            status = "detected"
        self.issues.append({
            "issue_id": f"HTMLQ-{len(self.issues) + 1:04d}",
            "severity": severity,
            "category": category,
            "issue_type": issue_type,
            "line_id": line_id,
            "station_name": station_name,
            "issue_description": description,
            "current_value": current_value,
            "proposed_correction": proposed_correction,
            "evidence_needed": evidence_needed,
            "status": status,
        })

    def result(self, category: str, message: str) -> None:
        self.category_results[category].append(message)


def read_csv(path: Path, required_columns: set[str], label: str, check: QualityCheck) -> pd.DataFrame:
    """Lit les CSV comme texte pour préserver les identifiants et les noms."""
    if not path.is_file():
        check.issue("Critical", "A_structure", "missing_file", f"Fichier absent : {path}", current_value=str(path))
        check.result("A_structure", f"{label} : fichier absent.")
        return pd.DataFrame()
    try:
        frame = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    except (OSError, UnicodeError, pd.errors.ParserError) as exc:
        check.issue("Critical", "A_structure", "unreadable_csv", f"Lecture impossible pour {label} : {exc}", current_value=str(path))
        check.result("A_structure", f"{label} : lecture impossible.")
        return pd.DataFrame()

    missing = sorted(required_columns - set(frame.columns))
    extra = sorted(set(frame.columns) - required_columns)
    if missing:
        check.issue("Critical", "A_structure", "missing_columns", f"Colonnes obligatoires absentes de {label} : {', '.join(missing)}.", current_value=", ".join(missing))
    if extra:
        check.issue("Low", "A_structure", "unexpected_columns", f"Colonnes supplémentaires dans {label} : {', '.join(extra)}.", current_value=", ".join(extra), status="detected")
    check.result("A_structure", f"{label} : {len(frame)} lignes, {len(frame.columns)} colonnes ; {len(missing)} colonne(s) obligatoire(s) absente(s), {len(extra)} supplémentaire(s).")
    return frame


def profile_with_data_tools(lines: pd.DataFrame, stops: pd.DataFrame, check: QualityCheck) -> None:
    """Profile les tables avec Pandas et PyArrow, sans créer de base persistante."""
    try:
        line_table = pa.Table.from_pandas(lines, preserve_index=False)
        stop_table = pa.Table.from_pandas(stops, preserve_index=False)
        line_schema = ", ".join(f"{field.name}:{field.type}" for field in line_table.schema)
        stop_schema = ", ".join(f"{field.name}:{field.type}" for field in stop_table.schema)
        check.result("DE_profile", f"PyArrow a matérialisé les deux tables en Arrow : lignes ({line_schema}) ; stations ({stop_schema}).")
    except (pa.ArrowException, TypeError, ValueError) as exc:
        check.issue("High", "A_structure", "arrow_schema_conversion_failed", f"PyArrow n'a pas pu matérialiser les tables : {exc}")
        check.result("DE_profile", "Profil Arrow impossible.")
        return

    line_sizes = stops.groupby("line_id", dropna=False).size().to_dict() if "line_id" in stops.columns else {}
    null_counts = {
        "reference_lines": int(lines.isna().sum().sum()),
        "reference_line_stops": int(stops.isna().sum().sum()),
    }
    sequence_profile = {}
    if {"line_id", "stop_sequence"}.issubset(stops.columns):
        sequence_profile = (
            stops.assign(_sequence=pd.to_numeric(stops["stop_sequence"], errors="coerce"))
            .groupby("line_id", dropna=False)["_sequence"]
            .agg(["count", "min", "max", "nunique"])
            .to_dict(orient="index")
        )
    check.result("DE_profile", f"Profil tabulaire Pandas : stations par ligne={line_sizes}; séquences (count/min/max/nunique)={sequence_profile}; cellules nulles pandas={null_counts}.")


def clean(value: object) -> str:
    return str(value).strip()


def fold_name(value: object, punctuation_as_space: bool = True) -> str:
    """Normalisation de comparaison uniquement ; la valeur source reste intacte."""
    text = unicodedata.normalize("NFKD", clean(value).casefold())
    text = "".join(char for char in text if not unicodedata.combining(char))
    if punctuation_as_space:
        text = "".join(" " if unicodedata.category(char).startswith("P") else char for char in text)
    return " ".join(text.split())


def slugify_name(value: object) -> str:
    # The website slugs commonly omit apostrophes instead of turning them
    # into hyphens (e.g. "l'Oasis" -> "loasis"). Treat that as the site's
    # slug convention, while keeping the source station name unchanged.
    text = fold_name(value, punctuation_as_space=False)
    text = re.sub(r"(?<=[a-z0-9])['’‘ʼ](?=[a-z0-9])", "", text)
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def source_domain(value: object) -> str:
    try:
        return (urlparse(clean(value)).hostname or "").lower()
    except ValueError:
        return ""


def check_completeness_and_text(lines: pd.DataFrame, stops: pd.DataFrame, check: QualityCheck) -> None:
    """Contrôle les valeurs obligatoires, les anomalies de texte et les identifiants."""
    specs = ((lines, "reference_lines", ("line_id", "terminus_start", "terminus_end", "announced_station_count")),
             (stops, "reference_line_stops", ("line_id", "stop_sequence", "station_name_reference", "station_slug", "station_url")))
    invisible_re = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
    mojibake_re = re.compile(r"(?:Ã.|Â.|â€™|â€œ|â€|�)")
    for frame, label, essentials in specs:
        for col in essentials:
            if col not in frame.columns:
                continue
            for idx, raw in frame[col].items():
                value = str(raw)
                line = clean(frame.at[idx, "line_id"]) if "line_id" in frame.columns else ""
                station = clean(frame.at[idx, "station_name_reference"]) if "station_name_reference" in frame.columns else ""
                if not value.strip():
                    check.issue("High", "A_completeness", "empty_required_value", f"{label}, ligne CSV {idx + 2} : {col} est vide.", line_id=line, station_name=station, current_value=value)
                if value != value.strip():
                    check.issue("Low", "A_completeness", "outer_whitespace", f"{label}, ligne CSV {idx + 2} : espaces en début ou fin de {col}.", line_id=line, station_name=station, current_value=value, status="pending_manual_review")
        for idx, row in frame.iterrows():
            for col, raw in row.items():
                value = str(raw)
                line = clean(row.get("line_id", ""))
                station = clean(row.get("station_name_reference", ""))
                if invisible_re.search(value):
                    check.issue("Medium", "A_completeness", "invisible_unicode_character", f"Caractère Unicode invisible détecté dans {label}.{col}, ligne CSV {idx + 2}.", line_id=line, station_name=station, current_value=value, evidence_needed="Inspecter la valeur brute dans le CSV.", status="pending_manual_review")
                if mojibake_re.search(value):
                    check.issue("Medium", "A_completeness", "possible_mojibake", f"Possible problème d'encodage dans {label}.{col}, ligne CSV {idx + 2}.", line_id=line, station_name=station, current_value=value, evidence_needed="Comparer au snapshot HTML conservé.", status="pending_manual_review")

    for label, frame in (("reference_lines", lines), ("reference_line_stops", stops)):
        if "line_id" in frame.columns:
            for idx, value in frame["line_id"].items():
                line = clean(value)
                if line not in EXPECTED_LINES:
                    check.issue("High", "A_completeness", "invalid_line_id", f"Identifiant de ligne invalide dans {label}, ligne CSV {idx + 2}.", line_id=line, current_value=line, evidence_needed="Vérifier l'identifiant dans la source HTML.")
    if "line_id" in lines.columns:
        found = [clean(x) for x in lines["line_id"]]
        for line in sorted(EXPECTED_LINES - set(found)):
            check.issue("High", "A_completeness", "expected_line_missing", f"La ligne {line} est absente de reference_lines.csv.", line_id=line)
        for line in sorted(set(found) - EXPECTED_LINES):
            pass  # L'identifiant invalide a déjà été signalé ci-dessus.
        for line in sorted(EXPECTED_LINES):
            count = found.count(line)
            if count != 1:
                check.issue("High", "A_completeness", "line_row_count", f"{line} apparaît {count} fois dans reference_lines.csv ; une seule ligne est attendue.", line_id=line, current_value=str(count))
    check.result("A_completeness", "Valeurs obligatoires, identifiants de lignes, espaces, caractères invisibles et signes d'encodage vérifiés.")


def check_sequences_and_duplicates(stops: pd.DataFrame, check: QualityCheck) -> None:
    """Contrôle les numéros de séquence et les doublons confirmés ou potentiels."""
    needed = {"line_id", "stop_sequence", "station_name_reference", "station_slug"}
    if not needed.issubset(stops.columns):
        check.result("B_sequences", "Contrôles partiels : une ou plusieurs colonnes nécessaires manquent.")
        return
    for line, group in stops.groupby("line_id", sort=True):
        parsed: list[int] = []
        for idx, raw in group["stop_sequence"].items():
            try:
                number = int(clean(raw))
                if number <= 0:
                    raise ValueError
                parsed.append(number)
            except ValueError:
                check.issue("High", "B_sequences", "invalid_stop_sequence", f"Séquence non entière positive pour {line}, ligne CSV {idx + 2}.", line_id=clean(line), station_name=clean(group.at[idx, "station_name_reference"]), current_value=clean(raw))
        if len(parsed) == len(group):
            counts: dict[int, int] = defaultdict(int)
            for number in parsed:
                counts[number] += 1
            for number, count in sorted(counts.items()):
                if count > 1:
                    check.issue("High", "B_sequences", "duplicate_stop_sequence", f"La séquence {number} est répétée {count} fois sur {line}.", line_id=clean(line), current_value=str(number))
            ordered = sorted(parsed)
            expected = list(range(1, len(group) + 1))
            if ordered != expected:
                check.issue("Medium", "B_sequences", "sequence_not_contiguous", f"Les séquences de {line} ne commencent pas à 1 ou comportent des trous.", line_id=clean(line), current_value=", ".join(map(str, ordered)), evidence_needed="Vérifier l'ordre des éléments extrait de la page.", status="pending_manual_review")

        by_exact: dict[str, list[tuple[int, str]]] = defaultdict(list)
        by_normalized: dict[str, list[tuple[int, str]]] = defaultdict(list)
        by_slug: dict[str, list[tuple[int, str]]] = defaultdict(list)
        for idx, row in group.iterrows():
            name = clean(row["station_name_reference"])
            exact_key = " ".join(name.casefold().split())
            normalized_key = fold_name(name)
            slug = clean(row["station_slug"]).casefold()
            by_exact[exact_key].append((idx, name))
            by_normalized[normalized_key].append((idx, name))
            by_slug[slug].append((idx, name))
        for key, entries in by_exact.items():
            if key and len(entries) > 1:
                check.issue("High", "B_duplicates", "confirmed_duplicate_station_name", f"Nom exact répété sur {line} après normalisation de la casse et des espaces.", line_id=clean(line), station_name=entries[0][1], current_value=" | ".join(item[1] for item in entries), evidence_needed="Confirmer dans la source HTML.", status="pending_manual_review")
        for key, entries in by_normalized.items():
            raw_names = {name for _, name in entries}
            if key and len(entries) > 1 and len(raw_names) > 1:
                check.issue("Medium", "B_duplicates", "potential_duplicate_after_normalization", f"Noms différents équivalents après normalisation des accents et de la ponctuation sur {line} ; ce n'est pas déclaré comme doublon certain.", line_id=clean(line), station_name=entries[0][1], current_value=" | ".join(sorted(raw_names)), evidence_needed="Vérifier si ces libellés désignent la même station.", status="pending_manual_review")
        for slug, entries in by_slug.items():
            if slug and len(entries) > 1:
                check.issue("High", "B_duplicates", "duplicate_station_slug_within_line", f"Le slug {slug} est utilisé plusieurs fois sur {line}.", line_id=clean(line), station_name=entries[0][1], current_value=slug, evidence_needed="Vérifier les lignes correspondantes du snapshot HTML.")
    check.result("B_sequences", "Séquences positives, unicité, départ à 1 et continuité vérifiés par ligne.")
    check.result("B_duplicates", "Doublons de noms séparés entre correspondances exactes et ressemblances normalisées ; slugs contrôlés par ligne.")


def check_volumes(lines: pd.DataFrame, stops: pd.DataFrame, check: QualityCheck) -> None:
    """Compare les compteurs déclarés au nombre réel de lignes d'arrêt."""
    if not {"line_id", "announced_station_count", "extracted_station_count", "count_difference_extracted_minus_announced"}.issubset(lines.columns) or not {"line_id", "stop_sequence"}.issubset(stops.columns):
        check.result("C_volumes", "Contrôle des volumes impossible ou partiel : colonnes nécessaires absentes.")
        return
    for _, row in lines.iterrows():
        line = clean(row["line_id"])
        try:
            announced = int(clean(row["announced_station_count"]))
            extracted = int(clean(row["extracted_station_count"]))
            difference = int(clean(row["count_difference_extracted_minus_announced"]))
            if announced <= 0 or extracted <= 0:
                raise ValueError
        except ValueError:
            check.issue("High", "C_volumes", "invalid_station_counter", f"Compteur absent, non entier ou non positif pour {line}.", line_id=line, current_value=f"announced={row['announced_station_count']}; extracted={row['extracted_station_count']}; difference={row['count_difference_extracted_minus_announced']}")
            continue
        actual = int((stops["line_id"].map(clean) == line).sum())
        if extracted != actual:
            check.issue("High", "C_volumes", "extracted_count_vs_rows_mismatch", f"Le compteur extrait ({extracted}) diffère des {actual} stations réellement présentes dans le CSV pour {line}.", line_id=line, current_value=f"extracted={extracted}; rows={actual}")
        if difference != extracted - announced:
            check.issue("High", "C_volumes", "count_difference_formula_mismatch", f"Le champ différence n'est pas égal à extrait moins annoncé pour {line}.", line_id=line, current_value=f"stored={difference}; calculated={extracted - announced}")
        if announced != extracted:
            check.issue("Medium", "C_volumes", "announced_extracted_count_difference", f"La source annonce {announced} stations pour {line}, alors que l'extraction en compte {extracted}.", line_id=line, current_value=f"announced={announced}; extracted={extracted}", evidence_needed="Examiner la formulation du compte annoncé et la liste extraite dans le snapshot.", status="pending_manual_review")
    check.result("C_volumes", "Compteurs annoncés, extraits, lignes réelles et formule de différence comparés sans nombres attendus codés en dur.")


def check_termini(lines: pd.DataFrame, stops: pd.DataFrame, check: QualityCheck) -> None:
    """Compare les terminus déclarés aux stations de séquence minimale et maximale."""
    required = {"line_id", "terminus_start", "terminus_end"}
    if not required.issubset(lines.columns) or not {"line_id", "stop_sequence", "station_name_reference"}.issubset(stops.columns):
        check.result("D_termini", "Contrôle des terminus impossible ou partiel : colonnes nécessaires absentes.")
        return
    for _, row in lines.iterrows():
        line = clean(row["line_id"])
        group = stops[stops["line_id"].map(clean) == line].copy()
        if group.empty:
            continue
        group["_sequence"] = pd.to_numeric(group["stop_sequence"], errors="coerce")
        valid = group.dropna(subset=["_sequence"])
        if valid.empty:
            continue
        first = valid.loc[valid["_sequence"].idxmin(), "station_name_reference"]
        last = valid.loc[valid["_sequence"].idxmax(), "station_name_reference"]
        for endpoint, declared, actual in (("start", row["terminus_start"], first), ("end", row["terminus_end"], last)):
            if fold_name(declared) != fold_name(actual):
                check.issue("Medium", "D_termini", f"{endpoint}_terminus_mismatch", f"Le terminus {endpoint} déclaré diffère de la station en extrémité de séquence pour {line}.", line_id=line, station_name=clean(actual), current_value=f"declared={clean(declared)}; extracted={clean(actual)}", evidence_needed="Vérifier le sens et le libellé dans le snapshot HTML.", status="pending_manual_review")
    check.result("D_termini", "Terminus comparés avec une normalisation tolérante des accents, tirets, apostrophes et espaces.")


def load_manifest(check: QualityCheck) -> dict:
    if not MANIFEST_FILE.is_file():
        check.issue("High", "E_traceability", "missing_manifest", f"Manifeste de la source web absent : {MANIFEST_FILE}", current_value=str(MANIFEST_FILE))
        return {}
    try:
        with MANIFEST_FILE.open("r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            raise ValueError("Le contenu racine du manifeste n'est pas un objet JSON.")
        return data
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        check.issue("High", "E_traceability", "invalid_manifest", f"Manifeste illisible ou invalide : {exc}", current_value=str(MANIFEST_FILE))
        return {}


def check_traceability(lines: pd.DataFrame, stops: pd.DataFrame, manifest: dict, check: QualityCheck) -> None:
    """Vérifie les métadonnées, le snapshot, son SHA-256 et le manifeste."""
    observed: dict[str, set[str]] = defaultdict(set)
    all_rows = [("reference_lines", row) for _, row in lines.iterrows()] + [("reference_line_stops", row) for _, row in stops.iterrows()]
    now = datetime.now(timezone.utc)
    for table, row in all_rows:
        for col in PROVENANCE_COLUMNS:
            if col not in row.index:
                continue
            value = clean(row[col])
            observed[col].add(value)
            if not value:
                check.issue("High", "E_traceability", "empty_provenance_field", f"Champ de provenance {col} vide dans {table}.", line_id=clean(row.get("line_id", "")), station_name=clean(row.get("station_name_reference", "")), current_value=value)
        url = clean(row.get("source_url", ""))
        parsed = urlparse(url)
        if url and (parsed.scheme.lower() != "https" or not parsed.netloc):
            check.issue("High", "E_traceability", "invalid_source_url", "L'URL source doit être une URL HTTPS valide.", line_id=clean(row.get("line_id", "")), current_value=url)
        digest = clean(row.get("source_sha256", ""))
        if digest and not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            check.issue("High", "E_traceability", "invalid_sha256_format", "Le SHA-256 de provenance doit contenir 64 caractères hexadécimaux.", line_id=clean(row.get("line_id", "")), current_value=digest)
        timestamp = clean(row.get("retrieved_at_utc", ""))
        if timestamp:
            try:
                parsed_time = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                if parsed_time.tzinfo is None:
                    raise ValueError("fuseau horaire absent")
                if parsed_time.astimezone(timezone.utc) > now:
                    check.issue("High", "E_traceability", "retrieval_time_in_future", "La date d'extraction est dans le futur.", line_id=clean(row.get("line_id", "")), current_value=timestamp)
            except ValueError:
                check.issue("High", "E_traceability", "invalid_retrieval_timestamp", "La date d'extraction n'est pas une date ISO avec fuseau valide.", line_id=clean(row.get("line_id", "")), current_value=timestamp)
        rel_path = clean(row.get("source_snapshot_path", ""))
        if rel_path:
            snapshot = Path(rel_path)
            if not snapshot.is_absolute():
                snapshot = ROOT / snapshot
            if not snapshot.is_file():
                check.issue("High", "E_traceability", "snapshot_missing", f"Snapshot référencé absent : {rel_path}.", line_id=clean(row.get("line_id", "")), current_value=rel_path)
            elif re.fullmatch(r"[0-9a-fA-F]{64}", digest):
                try:
                    actual_hash = hashlib.sha256(snapshot.read_bytes()).hexdigest()
                    if actual_hash.lower() != digest.lower():
                        check.issue("High", "E_traceability", "snapshot_hash_mismatch", f"Le hash recalculé du snapshot diffère du SHA-256 enregistré : {rel_path}.", line_id=clean(row.get("line_id", "")), current_value=f"stored={digest}; actual={actual_hash}")
                except OSError as exc:
                    check.issue("High", "E_traceability", "snapshot_unreadable", f"Lecture du snapshot impossible : {exc}", line_id=clean(row.get("line_id", "")), current_value=rel_path)

    for col, values in observed.items():
        nonempty = {value for value in values if value}
        if len(nonempty) > 1:
            check.issue("High", "E_traceability", "inconsistent_provenance_across_rows", f"Les valeurs du champ {col} ne sont pas cohérentes entre les deux CSV.", current_value=" | ".join(sorted(nonempty)))

    if manifest:
        # Les clés du manifeste historique sont inspectées sans imposer un schéma qui ne serait pas présent.
        manifest_values = {
            "source_url": manifest.get("source_url", ""),
            "source_sha256": manifest.get("sha256", manifest.get("source_sha256", "")),
            "retrieved_at_utc": manifest.get("retrieved_at_utc", ""),
            "source_snapshot_path": manifest.get("snapshot_path", manifest.get("source_snapshot_path", manifest.get("bronze_path", ""))),
        }
        aliases = {
            "source_url": ("source_url",),
            "source_sha256": ("source_sha256", "sha256"),
            "retrieved_at_utc": ("retrieved_at_utc",),
            "source_snapshot_path": ("source_snapshot_path", "snapshot_path", "bronze_path"),
        }
        for field, expected in manifest_values.items():
            csv_values = {v for v in observed.get(field, set()) if v}
            if expected and csv_values and expected not in csv_values:
                check.issue("High", "E_traceability", "manifest_csv_provenance_mismatch", f"La valeur {field} du manifeste ne correspond pas à celle des CSV.", current_value=f"manifest={expected}; csv={', '.join(sorted(csv_values))}")
            if not expected:
                present_aliases = [key for key in aliases[field] if key in manifest]
                if not present_aliases:
                    check.issue("Low", "E_traceability", "manifest_field_unavailable", f"Le manifeste ne fournit pas de champ reconnu pour {field} ; sa concordance ne peut pas être contrôlée.", current_value=", ".join(manifest.keys()))

    statuses = sorted(value for value in observed.get("verification_status", set()) if value)
    if statuses == ["pending_manual_review"]:
        check.issue("Low", "E_traceability", "all_rows_pending_review", "Toutes les lignes restent en pending_manual_review, ce qui est cohérent avec une source non certifiée à ce stade.", current_value="pending_manual_review", status="detected")
    elif statuses:
        check.result("E_traceability", f"Valeurs verification_status rencontrées : {', '.join(statuses)} ; aucune n'a été modifiée.")
    check.result("E_traceability", "Provenance, dates, snapshot, hash SHA-256, manifeste et cohérence entre les CSV contrôlés.")


def check_urls_and_slugs(stops: pd.DataFrame, check: QualityCheck) -> None:
    """Contrôle URL, domaine, slug et ligne déclarée dans le chemin détaillé."""
    required = {"line_id", "station_name_reference", "station_slug", "station_url", "source_url", "href_line_id", "url_line_matches_context"}
    if not required.issubset(stops.columns):
        check.result("F_urls", "Contrôle URL partiel : colonnes nécessaires absentes.")
        return
    rows: list[tuple[str, str, str, str, str, str, int]] = []
    for idx, row in stops.iterrows():
        line = clean(row["line_id"])
        name = clean(row["station_name_reference"])
        slug = clean(row["station_slug"]).strip("/")
        url = clean(row["station_url"])
        source = clean(row["source_url"])
        parsed = urlparse(url)
        source_host = source_domain(source)
        path_parts = [part for part in parsed.path.split("/") if part]
        actual_slug = path_parts[-1] if path_parts else ""
        if parsed.scheme.lower() != "https" or not parsed.netloc:
            check.issue("High", "F_urls", "invalid_station_url", "L'URL détaillée de la station n'est pas une URL HTTPS valide.", line_id=line, station_name=name, current_value=url)
        if source_host and (parsed.hostname or "").lower() != source_host:
            check.issue("High", "F_urls", "station_url_domain_mismatch", "Le domaine de station_url diffère du domaine de source_url.", line_id=line, station_name=name, current_value=f"station_url={url}; source_url={source}")
        if not slug or actual_slug != slug:
            check.issue("High", "F_urls", "station_url_slug_mismatch", "Le dernier segment de station_url ne correspond pas à station_slug.", line_id=line, station_name=name, current_value=f"slug={slug}; url_last_segment={actual_slug}")
        href_match = re.search(r"(?:^|/)ligne-([1-4])(?:/|$)", parsed.path, flags=re.IGNORECASE)
        derived_line = f"T{href_match.group(1)}" if href_match else ""
        stored_href = clean(row["href_line_id"]).upper()
        if derived_line != stored_href:
            check.issue("High", "F_urls", "href_line_id_mismatch", "href_line_id ne correspond pas au motif ligne-N de station_url.", line_id=line, station_name=name, current_value=f"stored={stored_href}; url={derived_line or 'no_line_pattern'}")
        calculated_match = bool(derived_line and line == derived_line)
        stored_flag_text = clean(row["url_line_matches_context"]).casefold()
        if stored_flag_text not in {"true", "false"}:
            check.issue("High", "F_urls", "invalid_url_line_flag", "url_line_matches_context doit contenir true ou false.", line_id=line, station_name=name, current_value=stored_flag_text)
        elif (stored_flag_text == "true") != calculated_match:
            check.issue("High", "F_urls", "url_line_flag_mismatch", "url_line_matches_context enregistré diffère du résultat recalculé.", line_id=line, station_name=name, current_value=f"stored={stored_flag_text}; calculated={str(calculated_match).lower()}")
        rows.append((line, name, slug, url, derived_line, stored_flag_text, idx))

    slug_lines: dict[str, set[str]] = defaultdict(set)
    slug_rows: dict[str, list[tuple[str, str, str, str, str, str, int]]] = defaultdict(list)
    for item in rows:
        slug_lines[item[2]].add(item[0])
        slug_rows[item[2]].append(item)
    for slug, group in slug_rows.items():
        distinct_lines = slug_lines[slug]
        if len(distinct_lines) > 1:
            names = " | ".join(f"{line}: {name}" for line, name, *_ in group)
            idriss = slug == "idriss-el-allam-el-harti" and {"T3", "T4"}.issubset(distinct_lines)
            check.issue("Low" if idriss else "Low", "F_urls", "shared_or_reused_station_url", f"Le slug détaillé {slug} est partagé entre plusieurs lignes : {names}. Ce signalement ne conclut pas que les stations sont identiques.", line_id=", ".join(sorted(distinct_lines)), station_name=names, current_value=slug, evidence_needed="La page détaillée ou une source complémentaire peut confirmer la réutilisation du lien et la distinction des stations.", status="confirmed" if idriss else "pending_manual_review")
        for line, name, row_slug, url, href_line, flag, _ in group:
            known_idriss = (line, fold_name(name)) in KNOWN_IDRISS and row_slug == "idriss-el-allam-el-harti"
            if known_idriss:
                continue
            expected_slug = slugify_name(name)
            if expected_slug and expected_slug != row_slug:
                check.issue("Low", "F_urls", "slug_name_coherence_review", f"Le slug ne correspond pas directement au nom normalisé de la station ({expected_slug} attendu par translittération simple). Cela peut être un alias de page et demande une revue, pas une correction automatique.", line_id=line, station_name=name, current_value=f"slug={row_slug}; generated_from_name={expected_slug}", evidence_needed="Inspecter le lien et le titre de la page détaillée.", status="pending_manual_review")
            if flag == "false" and href_line and href_line != line:
                known_case = (line, fold_name(name)) == ("T4", "idriss el harti") and row_slug == "idriss-el-allam-el-harti"
                check.issue("Low", "F_urls", "shared_or_reused_station_url", f"La page détaillée de {line} est sous le chemin {href_line}; le CSV n'indique pas une correspondance de ligne. Ce constat n'est pas interprété comme une erreur d'affectation.", line_id=line, station_name=name, current_value=f"href_line_id={href_line}; line_id={line}; url={url}", evidence_needed="Confirmer le contenu de la page détaillée.", status="confirmed" if known_case else "pending_manual_review")
    check.result("F_urls", "HTTPS, domaine, slug, identifiant de ligne issu de l'URL et indicateur de contexte recalculé.")


def check_cross_line_and_consistency(lines: pd.DataFrame, stops: pd.DataFrame, check: QualityCheck) -> None:
    """Vérifie les lignes couvertes et signale les correspondances possibles."""
    if "line_id" in lines.columns and "line_id" in stops.columns:
        line_set = {clean(value) for value in lines["line_id"] if clean(value)}
        stop_set = {clean(value) for value in stops["line_id"] if clean(value)}
        for line in sorted(line_set - stop_set):
            check.issue("High", "G_cross_file", "line_without_stations", f"La ligne {line} est dans reference_lines.csv mais n'a aucune station dans reference_line_stops.csv.", line_id=line)
        for line in sorted(stop_set - line_set):
            check.issue("High", "G_cross_file", "station_line_missing_from_lines", f"La ligne {line} apparaît dans les stations mais pas dans reference_lines.csv.", line_id=line)
    if {"line_id", "station_name_reference"}.issubset(stops.columns):
        groups: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for _, row in stops.iterrows():
            key = fold_name(row["station_name_reference"])
            if key:
                groups[key].append((clean(row["line_id"]), clean(row["station_name_reference"])))
        for entries in groups.values():
            line_ids = sorted({line for line, _ in entries})
            if len(line_ids) > 1:
                names = " | ".join(f"{line}: {name}" for line, name in entries)
                check.issue("Low", "G_cross_line", "possible_interchange_same_name", f"Un nom de station normalisé apparaît sur plusieurs lignes ({', '.join(line_ids)}). Il s'agit d'une correspondance potentielle, sans décision de fusion.", line_id=", ".join(line_ids), station_name=names, current_value=names, evidence_needed="Vérifier la correspondance dans le contenu source.", status="pending_manual_review")
    if {"line_id", "station_slug"}.issubset(stops.columns):
        slug_groups: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for _, row in stops.iterrows():
            slug = clean(row["station_slug"])
            if slug:
                slug_groups[slug].append((clean(row["line_id"]), clean(row.get("station_name_reference", ""))))
        for slug, entries in slug_groups.items():
            line_ids = sorted({line for line, _ in entries})
            if len(line_ids) > 1 and slug != "idriss-el-allam-el-harti":
                names = " | ".join(f"{line}: {name}" for line, name in entries)
                check.issue("Low", "G_cross_line", "shared_slug_interchange_candidate", f"Le slug {slug} est partagé par {', '.join(line_ids)} ; candidat à une correspondance, à vérifier.", line_id=", ".join(line_ids), station_name=names, current_value=slug, evidence_needed="Confirmer que les entrées correspondent à une station de connexion.", status="pending_manual_review")
    # Cas explicitement documenté par l'utilisateur : deux stations distinctes, URL réutilisée.
    if "line_id" in stops.columns and "station_name_reference" in stops.columns:
        idriss_rows = stops[
            stops.apply(lambda row: (clean(row.get("line_id", "")), fold_name(row.get("station_name_reference", ""))) in KNOWN_IDRISS, axis=1)
        ]
        if len(idriss_rows) == 2:
            details = " ; ".join(f"{clean(row['line_id'])}: {clean(row['station_name_reference'])} (slug={clean(row.get('station_slug', ''))}, URL={clean(row.get('station_url', ''))})" for _, row in idriss_rows.iterrows())
            check.issue("Low", "G_known_case", "idriss_distinct_stations_reused_detail_url", "Cas connu : Idriss El Allam (T3) et Idriss El Harti (T4) sont deux stations distinctes reliées par correspondance ; leur page détaillée réutilise le slug. Ne pas les fusionner, renommer ou réaffecter.", line_id="T3, T4", station_name="Idriss El Allam | Idriss El Harti", current_value=details, evidence_needed="Le fait métier a été fourni par l'utilisateur ; conserver les deux lignes de station.", status="confirmed")
        else:
            check.issue("Low", "G_known_case", "idriss_case_not_fully_detectable", "Le cas Idriss est documenté, mais le CSV ne contient pas exactement les deux entrées attendues ; aucun champ n'a été inventé.", line_id="T3, T4", station_name="Idriss El Allam | Idriss El Harti", current_value=f"matching_rows={len(idriss_rows)}", evidence_needed="Inspecter les entrées T3/T4 existantes.", status="pending_manual_review")
    check.result("G_cross_file", "Présence des lignes des deux côtés et cohérence entre référence des lignes et référence des stations contrôlées.")
    check.result("G_cross_line", "Noms et slugs partagés entre lignes listés comme correspondances potentielles, sans fusion.")
    check.result("G_known_case", "Le cas Idriss est traité comme deux stations distinctes avec URL de détail réutilisée.")


def write_outputs(lines: pd.DataFrame, stops: pd.DataFrame, check: QualityCheck) -> None:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    issues = pd.DataFrame(check.issues, columns=ISSUE_COLUMNS)
    if not issues.empty:
        issues["_severity_order"] = issues["severity"].map(SEVERITY_ORDER).fillna(99)
        issues = issues.sort_values(["_severity_order", "category", "line_id", "issue_id"], kind="stable").drop(columns="_severity_order")
    issues.to_csv(ISSUES_FILE, index=False, encoding="utf-8-sig")

    counts = {severity: int((issues["severity"] == severity).sum()) if not issues.empty else 0 for severity in SEVERITY_ORDER}
    total_stops = len(stops)
    line_count = len(lines)
    known_line_ids = sorted({clean(value) for value in lines.get("line_id", pd.Series(dtype=str)) if clean(value)})
    lines_summary = []
    for line in sorted(EXPECTED_LINES):
        line_rows = lines[lines.get("line_id", pd.Series(dtype=str)).map(clean) == line] if "line_id" in lines.columns else pd.DataFrame()
        actual = int((stops.get("line_id", pd.Series(dtype=str)).map(clean) == line).sum()) if "line_id" in stops.columns else 0
        if not line_rows.empty:
            row = line_rows.iloc[0]
            lines_summary.append(f"| {line} | {clean(row.get('announced_station_count', ''))} | {clean(row.get('extracted_station_count', ''))} | {actual} |")
        else:
            lines_summary.append(f"| {line} | — | — | {actual} |")

    category_names = {
        "A_structure": "A. Structure des fichiers et colonnes",
        "A_completeness": "A. Complétude, types simples et qualité du texte",
        "DE_profile": "Profilage tabulaire (Pandas et PyArrow)",
        "B_sequences": "B. Identifiants et séquences",
        "B_duplicates": "B. Doublons exacts et potentiels",
        "C_volumes": "C. Volumes annoncés et extraits",
        "D_termini": "D. Cohérence des terminus",
        "E_traceability": "E. Traçabilité et snapshot",
        "F_urls": "F. URLs, slugs et ligne associée",
        "G_cross_file": "G. Cohérence entre fichiers",
        "G_cross_line": "G. Correspondances possibles entre lignes",
        "G_known_case": "G. Cas Idriss documenté",
    }
    report: list[str] = [
        "# Rapport de qualité des références HTML CasaTram",
        "",
        "## 1. Résumé exécutif",
        "",
        f"Le contrôle a lu {line_count} ligne(s) de référence et {total_stops} station(s). Il a produit {len(issues)} constat(s) : {counts['Critical']} Critical, {counts['High']} High, {counts['Medium']} Medium et {counts['Low']} Low.",
        "Ce rapport vérifie la qualité interne et la traçabilité de l'extraction HTML. Il ne certifie ni l'exactitude officielle du réseau ni la réalité terrain.",
        "",
        "## 2. Fichiers analysés et statistiques",
        "",
        f"- Outils de profilage : {check.data_engine}.",
        f"- Références de lignes : `{LINES_FILE.relative_to(ROOT).as_posix()}` ({line_count} ligne(s).)",
        f"- Références de stations : `{STOPS_FILE.relative_to(ROOT).as_posix()}` ({total_stops} station(s)).",
        f"- Manifeste de provenance consulté : `{MANIFEST_FILE.relative_to(ROOT).as_posix()}`.",
        f"- Identifiants de lignes trouvés : {', '.join(known_line_ids) if known_line_ids else 'aucun'}.",
        "",
        "| Ligne | Annoncé | Extrait déclaré | Lignes de stations présentes |",
        "|---|---:|---:|---:|",
        *lines_summary,
        "",
        "## 3. Contrôles techniques",
        "",
    ]
    for key in ("A_structure", "A_completeness", "DE_profile", "B_sequences", "E_traceability"):
        report.append(f"### {category_names[key]}")
        report.extend([f"- {item}" for item in check.category_results.get(key, ["Aucun résultat disponible."])])
        report.append("")
    report.extend(["## 4. Contrôles métier et sémantiques", ""])
    for key in ("B_duplicates", "C_volumes", "D_termini", "F_urls", "G_cross_file", "G_cross_line", "G_known_case"):
        report.append(f"### {category_names[key]}")
        report.extend([f"- {item}" for item in check.category_results.get(key, ["Aucun résultat disponible."])])
        report.append("")
    report.extend(["## 5. Anomalies classées par gravité", ""])
    for severity in SEVERITY_ORDER:
        subset = issues[issues["severity"] == severity] if not issues.empty else pd.DataFrame()
        report.append(f"### {severity} ({len(subset)})")
        if subset.empty:
            report.append("Aucune.")
        else:
            for _, issue in subset.iterrows():
                report.append(f"- `{issue['issue_id']}` — **{issue['category']} / {issue['issue_type']}** — {issue['issue_description']} (ligne : {issue['line_id'] or 'non spécifiée'} ; station : {issue['station_name'] or 'non spécifiée'} ; statut : `{issue['status']}`).")
        report.append("")
    report.extend(["## 6. Anomalies par ligne", ""])
    for line in sorted(EXPECTED_LINES):
        subset = issues[issues["line_id"].astype(str).str.contains(rf"\b{line}\b", regex=True)] if not issues.empty else pd.DataFrame()
        report.append(f"### {line}")
        if subset.empty:
            report.append("Aucun constat associé à cette ligne.")
        else:
            for _, issue in subset.iterrows():
                report.append(f"- `{issue['issue_id']}` ({issue['severity']}, {issue['issue_type']}) : {issue['issue_description']}")
        report.append("")
    report.extend(["## 7. Vérifications humaines encore nécessaires", ""])
    pending = issues[issues["status"] == "pending_manual_review"] if not issues.empty else pd.DataFrame()
    if pending.empty:
        report.append("Aucun constat n'est explicitement en attente de revue humaine.")
    else:
        for _, issue in pending.iterrows():
            report.append(f"- `{issue['issue_id']}` — {issue['issue_description']} Preuve à examiner : {issue['evidence_needed'] or 'aucune précisée'}")
    report.extend([
        "",
        "Le cas Idriss El Allam (T3) et Idriss El Harti (T4) est conservé comme deux stations distinctes ; le slug de détail réutilisé est documenté et ne déclenche pas une erreur d'affectation.",
        "",
        "## 8. Limites",
        "",
        "- Les contrôles portent sur la structure, la cohérence interne et les éléments de provenance accessibles localement.",
        "- Une ressemblance de noms ou un slug partagé est un indice à examiner, pas la preuve que deux lignes désignent une même station.",
        "- Les comparaisons terminus/slug sont heuristiques et ne corrigent jamais les valeurs.",
        "- La page HTML est une source secondaire indépendante, non certifiée officiellement dans ce contrôle.",
        "- Le script ne consulte ni OSM ni le PDF et ne garantit pas l'exhaustivité par rapport au réseau réel.",
        "",
        "## 9. Conclusion sur la qualité de la source HTML",
        "",
        "La source peut être considérée exploitable pour une référence de travail si les constats High/Critical sont résolus et si les constats Medium pertinents sont examinés. Ce résultat mesure la cohérence des fichiers extraits ; il ne constitue pas une validation officielle des stations.",
        "",
        "## Totaux des constats",
        "",
        f"- Critical : {counts['Critical']}",
        f"- High : {counts['High']}",
        f"- Medium : {counts['Medium']}",
        f"- Low : {counts['Low']}",
        f"- Fichier détaillé des anomalies : `{ISSUES_FILE.relative_to(ROOT).as_posix()}`.",
        "",
    ])
    REPORT_FILE.write_text("\n".join(report), encoding="utf-8")


def main() -> int:
    check = QualityCheck()
    lines = read_csv(LINES_FILE, LINE_COLUMNS, "reference_lines.csv", check)
    stops = read_csv(STOPS_FILE, STOP_COLUMNS, "reference_line_stops.csv", check)
    manifest = load_manifest(check)
    profile_with_data_tools(lines, stops, check)
    check_completeness_and_text(lines, stops, check)
    check_sequences_and_duplicates(stops, check)
    check_volumes(lines, stops, check)
    check_termini(lines, stops, check)
    check_traceability(lines, stops, manifest, check)
    check_urls_and_slugs(stops, check)
    check_cross_line_and_consistency(lines, stops, check)
    write_outputs(lines, stops, check)

    counts = {severity: sum(issue["severity"] == severity for issue in check.issues) for severity in SEVERITY_ORDER}
    print("Contrôle qualité HTML terminé.")
    print(f"Rapport : {REPORT_FILE}")
    print(f"Anomalies : {ISSUES_FILE}")
    print(f"Constats : Critical={counts['Critical']}, High={counts['High']}, Medium={counts['Medium']}, Low={counts['Low']}")
    print("Aucune donnée source n'a été modifiée.")
    return 1 if counts["Critical"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
