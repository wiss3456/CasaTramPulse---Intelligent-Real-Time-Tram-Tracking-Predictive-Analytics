"""Gestion des rotations CasaTram AI : identite permanente et trajets successifs.

Utilise en lecture seule les directions OSM Gold VALID. Le moteur de mouvement
reste run_simulation.simulate_vehicle (un aller simple par appel).
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta

from pyproj import Geod

from run_simulation import Settings, gps_at, prepare_route, simulate_vehicle

GEOD = Geod(ellps="WGS84")


@dataclass(frozen=True)
class RotationConfig:
    vehicles_per_direction: int = 1
    initial_headway_minutes: int = 5
    turnaround_minutes: int = 5
    max_trip_hours: float = 4.0
    terminal_tolerance_m: float = 250.0
    incident_rate: float = 0.0
    noise_sigma_m: float = 0.0
    seed: int = 42

    def validate(self) -> None:
        if (self.vehicles_per_direction < 1 or self.initial_headway_minutes < 1
                or self.turnaround_minutes < 0 or self.max_trip_hours <= 0
                or self.terminal_tolerance_m <= 0
                or not 0 <= self.incident_rate <= 1
                or not math.isfinite(self.noise_sigma_m) or self.noise_sigma_m < 0):
            raise ValueError("Configuration de rotation invalide")


def meters_between(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Distance geodesique entre deux (longitude, latitude)."""
    return abs(GEOD.inv(a[0], a[1], b[0], b[1])[2])


def load_pairs(directions: list[tuple[str, str]], loader, tolerance_m: float):
    """Associe les deux directions de chaque ligne et controle leurs terminus.

    Retourne un dictionnaire line_id -> paire de dicts {route, stops, metric, measures, ...}.
    Aucun rapprochement n'est accepte sans controle de proximite.
    """
    if tolerance_m <= 0:
        raise ValueError("Tolerance de terminus invalide")
    grouped: dict[str, list] = {}
    for line, relation in sorted(set(directions)):
        route, stops = loader(line, relation)
        metric, measures = prepare_route(route, stops)
        first = gps_at(metric, measures[0])
        last = gps_at(metric, measures[-1])
        grouped.setdefault(line, []).append({
            "line_id": line, "relation": str(relation), "route": route,
            "stops": stops, "metric": metric, "measures": measures,
            "first": first, "last": last,
        })
    pairs = {}
    for line, entries in sorted(grouped.items()):
        if len(entries) != 2:
            raise ValueError(f"{line}: 2 directions VALID attendues, {len(entries)} trouvees")
        forward, backward = entries
        gap1 = meters_between(forward["last"], backward["first"])
        gap2 = meters_between(backward["last"], forward["first"])
        if max(gap1, gap2) > tolerance_m:
            raise ValueError(
                f"{line}: terminus aller/retour non compatibles: "
                f"ecarts {gap1:.1f} m et {gap2:.1f} m (seuil {tolerance_m:.1f} m). "
                "Inspecter les extremites Gold avant de modifier le seuil."
            )
        pairs[line] = (forward, backward)
    return pairs


def make_fleet(pairs, start: datetime, config: RotationConfig):
    """Cree les identifiants permanents des rames, reparties aux deux terminus."""
    config.validate()
    if start.tzinfo is None:
        raise ValueError("start doit contenir un fuseau horaire")
    vehicles = []
    for line in sorted(pairs):
        for side in range(2):
            for index in range(config.vehicles_per_direction):
                vehicles.append({
                    "vehicle_id": f"{line}-V{side * config.vehicles_per_direction + index + 1:03d}",
                    "line_id": line,
                    "direction_index": side,
                    "next_departure": start + timedelta(minutes=index * config.initial_headway_minutes),
                })
    return vehicles


def simulate_rotations(pairs, start: datetime, service_end: datetime, config: RotationConfig,
                       *, noise_fn=None):
    """Simule la flotte complete pendant la plage de nouveaux departs.

    Les trajets qui commencent avant service_end peuvent finir apres cette heure.
    Aucun retour n'est cree si un trajet precedent est INCOMPLETE.
    """
    config.validate()
    if start.tzinfo is None or service_end.tzinfo is None or start >= service_end:
        raise ValueError("Fenetre de service invalide")
    rng = random.Random(config.seed)
    gps_all, event_all, trips_all, incident_all, turns = [], [], [], [], []
    for vehicle in make_fleet(pairs, start, config):
        line = vehicle["line_id"]
        vid = vehicle["vehicle_id"]
        side = vehicle["direction_index"]
        depart = vehicle["next_departure"]
        trip_number = 0
        last_arrival = None
        while depart < service_end:
            trip_number += 1
            trip_id = f"{vid}-TRIP{trip_number:03d}-{start:%Y%m%d}"
            item = pairs[line][side]
            # Incident par trajet, avec tirage reproductible.
            draw = rng.random()
            kind = rng.choice(["UNEXPECTED_STOP", "SLOWDOWN"]) if draw < config.incident_rate else None
            vehicle_seed = rng.randrange(2**31)
            settings = Settings(seed=vehicle_seed)
            gps, events, trip, incidents = simulate_vehicle(
                item["route"], item["stops"], vid, depart,
                depart + timedelta(hours=config.max_trip_hours), settings,
                inject_incident=kind is not None, incident_kind=kind or "UNEXPECTED_STOP",
                random_seed=vehicle_seed,
            )
            # Le moteur historique utilise vehicle_id + '-trip-001'. Remplacer partout.
            for row in gps:
                row["trip_id"] = trip_id
                row["true_longitude"] = row["longitude"]
                row["true_latitude"] = row["latitude"]
                if noise_fn is not None:
                    lon, lat = noise_fn(row["longitude"], row["latitude"],
                                        config.noise_sigma_m, rng)
                else:
                    lon, lat = row["longitude"], row["latitude"]
                row["observed_longitude"] = lon
                row["observed_latitude"] = lat
                row["gps_noise_sigma_m"] = config.noise_sigma_m
            for row in events:
                row["trip_id"] = trip_id
            for i, row in enumerate(incidents, 1):
                row["trip_id"] = trip_id
                row["incident_id"] = f"INC-{trip_id}-{i:03d}"
            trip["trip_id"] = trip_id
            trip["trip_sequence"] = trip_number
            trip["scheduled_departure_time"] = depart
            trip["previous_arrival_time"] = last_arrival
            gps_all.extend(gps)
            event_all.extend(events)
            trips_all.append(trip)
            incident_all.extend(incidents)
            if trip["trip_status"] != "COMPLETED":
                break
            arrival = trip["arrival_time"]
            if arrival is None or arrival < depart:
                raise RuntimeError(f"Heures invalides pour {trip_id}")
            next_depart = arrival + timedelta(minutes=config.turnaround_minutes)
            # TURNAROUND represente l'immobilisation entre deux trajets ;
            # on ne cree pas de GPS fictif reliant deux geometriques distinctes.
            if next_depart < service_end:
                turns.append({
                    "vehicle_id": vid, "preceding_trip_id": trip_id,
                    "line_id": line, "arrival_time": arrival,
                    "next_departure_time": next_depart,
                    "duration_s": config.turnaround_minutes * 60,
                    "from_relation": item["relation"],
                    "to_relation": pairs[line][1-side]["relation"],
                    "source": "simulated",
                })
            last_arrival = arrival
            depart = next_depart
            side = 1 - side
    gps_all.sort(key=lambda r: (r["timestamp"], r["vehicle_id"], r["trip_id"]))
    event_all.sort(key=lambda r: (r["timestamp"], r["vehicle_id"], r["trip_id"]))
    trips_all.sort(key=lambda r: (r["departure_time"], r["vehicle_id"]))
    check_rotations(pairs, gps_all, event_all, trips_all, incident_all, turns)
    return gps_all, event_all, trips_all, incident_all, turns


def check_rotations(pairs, gps, events, trips, incidents, turns) -> None:
    """Controle independant PAR TRAJET (et non par rame)."""
    ids = [t["trip_id"] for t in trips]
    if len(ids) != len(set(ids)):
        raise ValueError("trip_id duplique")
    by_trip = {}
    for row in gps:
        by_trip.setdefault(row["trip_id"], []).append(row)
    events_by_trip = {}
    for row in events:
        events_by_trip.setdefault(row["trip_id"], []).append(row)
    trips_by_vehicle = {}
    for trip in trips:
        trips_by_vehicle.setdefault(trip["vehicle_id"], []).append(trip)
        rows = sorted(by_trip.get(trip["trip_id"], []), key=lambda r: r["timestamp"])
        if not rows or rows[0]["vehicle_id"] != trip["vehicle_id"]:
            raise ValueError(f"GPS absent ou incoherent : {trip['trip_id']}")
        for prev, cur in zip(rows, rows[1:]):
            if cur["timestamp"] <= prev["timestamp"]:
                raise ValueError(f"Horodatage invalide : {trip['trip_id']}")
            if cur["distance_along_m"] < prev["distance_along_m"] - 0.01:
                raise ValueError(f"Recul dans un trajet : {trip['trip_id']}")
        for row in rows:
            if (not math.isfinite(row["speed_kmh"]) or row["speed_kmh"] < 0
                    or row["source"] != "simulated"):
                raise ValueError(f"GPS invalide : {trip['trip_id']}")
        line = trip["line_id"]
        match = next((d for d in pairs[line] if d["relation"] == str(trip["osm_relation_id"])), None)
        if match is None:
            raise ValueError(f"Relation absente : {trip['trip_id']}")
        for row in rows:
            measure = float(row["distance_along_m"])
            if measure < -0.002 or measure > match["metric"].length + 0.002:
                raise ValueError(f"Distance hors reseau : {trip['trip_id']}")
            lon, lat = gps_at(match["metric"], max(0.0, min(measure, match["metric"].length)))
            if abs(row["longitude"] - lon) > 2e-5 or abs(row["latitude"] - lat) > 2e-5:
                raise ValueError(f"GPS vrai hors des rails : {trip['trip_id']}")
        if trip["trip_status"] == "COMPLETED":
            expected = len(match["stops"]) - 1
            evs = events_by_trip.get(trip["trip_id"], [])
            arrivals = [e for e in evs if e["event_type"] == "ARRIVAL"]
            departures = [e for e in evs if e["event_type"] == "DEPARTURE"]
            if len(arrivals) != expected or len(departures) != expected:
                raise ValueError(f"Arrets manquants : {trip['trip_id']}")
            if [str(e["osm_node_id"]) for e in arrivals] != [str(s["osm_node_id"]) for s in match["stops"][1:]]:
                raise ValueError(f"Ordre des arrivees incorrect : {trip['trip_id']}")
            if [str(e["osm_node_id"]) for e in departures] != [str(s["osm_node_id"]) for s in match["stops"][:-1]]:
                raise ValueError(f"Ordre des departs incorrect : {trip['trip_id']}")
    for vid, vs in trips_by_vehicle.items():
        vs.sort(key=lambda v: v["departure_time"])
        for a, b in zip(vs, vs[1:]):
            if a["trip_status"] != "COMPLETED" or a["arrival_time"] is None:
                raise ValueError(f"Rame reutilisee apres trajet incomplet : {vid}")
            if a["arrival_time"] > b["departure_time"]:
                raise ValueError(f"Deux trajets se chevauchent pour {vid}")
            if str(a["osm_relation_id"]) == str(b["osm_relation_id"]):
                raise ValueError(f"Direction non inversee pour {vid}")
    incident_ids = [i["incident_id"] for i in incidents]
    if len(incident_ids) != len(set(incident_ids)):
        raise ValueError("incident_id duplique")
    for turn in turns:
        if turn["next_departure_time"] < turn["arrival_time"]:
            raise ValueError("Temps de retournement negatif")
