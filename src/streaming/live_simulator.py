"""Simulateur CONTINU sur les parcours VALID du reseau OSM Gold.

Le Parquet de reference de 28 jours n'est PAS utilise. Les parcours sont reels
(OSM), mais horaires, vitesses, arrets et GPS sont entierement synthetiques.
La simulation reste en memoire, sans modifier les fichiers source.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from pathlib import Path
import random
from typing import Mapping

import pandas as pd
from pyproj import Transformer
from shapely import from_wkt
from shapely.geometry import LineString
from shapely.ops import transform

_TO_METRIC = Transformer.from_crs('EPSG:4326', 'EPSG:32629', always_xy=True).transform
_TO_GPS = Transformer.from_crs('EPSG:32629', 'EPSG:4326', always_xy=True).transform


@dataclass(frozen=True)
class Route:
    line_id: str
    relation_id: str
    geometry_m: LineString
    stations_m: tuple[float, ...]
    station_sequences: tuple[int, ...] = ()
    station_node_ids: tuple[str, ...] = ()


def load_routes(gold_dir: Path) -> dict[str, tuple[Route, Route]]:
    """Charge les deux directions VALID de chaque ligne (lecture seule)."""
    gold_dir = Path(gold_dir)
    required = ('direction_paths.parquet', 'projected_stops.parquet', 'simulation_readiness.parquet')
    for name in required:
        if not (gold_dir / name).is_file():
            raise FileNotFoundError(f'Fichier Gold manquant : {gold_dir / name}')

    paths = pd.read_parquet(gold_dir / required[0])
    stops = pd.read_parquet(gold_dir / required[1])
    ready = pd.read_parquet(gold_dir / required[2])
    valid = ready.loc[ready['simulation_status'].eq('VALID')]
    result: dict[str, list[Route]] = {}
    for item in valid.to_dict('records'):
        line = str(item['line_id'])
        relation = str(item['osm_relation_id'])
        route_rows = paths.loc[paths['osm_relation_id'].astype(str).eq(relation)]
        stop_rows = stops.loc[stops['osm_relation_id'].astype(str).eq(relation)].copy()
        if len(route_rows) != 1 or len(stop_rows) < 2:
            raise ValueError(f'Parcours ou stations incoherents pour {line}/{relation}')
        geometry = from_wkt(str(route_rows.iloc[0]['geometry_wkt']))
        if not isinstance(geometry, LineString) or geometry.is_empty or not geometry.is_valid:
            raise ValueError(f'Parcours discontinu/invalide : {line}/{relation}')
        metric = transform(_TO_METRIC, geometry)
        stop_rows['direction_sequence'] = pd.to_numeric(stop_rows['direction_sequence'])
        stop_rows = stop_rows.sort_values('direction_sequence')
        distances = tuple(float(d) for d in stop_rows['projected_distance_m'])
        if not (all(math.isfinite(d) for d in distances)
                and 0 <= distances[0] < distances[-1] <= metric.length + 0.25
                and all(b > a for a, b in zip(distances, distances[1:]))):
            raise ValueError(f'Chainages non croissants pour {line}/{relation}')
        sequences = tuple(int(seq) for seq in stop_rows['direction_sequence'])
        node_ids = tuple(str(node) for node in stop_rows['osm_node_id'])
        if len(sequences) != len(distances) or len(set(sequences)) != len(sequences) or any(
            not node or node.lower() == 'nan' for node in node_ids
        ):
            raise ValueError(f'Identifiants de stations manquants ou dupliques : {line}/{relation}')
        result.setdefault(line, []).append(Route(line, relation, metric, distances,
                                                sequences, node_ids))

    expected = {'T1', 'T2', 'T3', 'T4'}
    if set(result) != expected or any(len(routes) != 2 for routes in result.values()):
        raise ValueError(f'Il faut 2 directions VALID pour chacune de T1..T4 : { {k: len(v) for k,v in result.items()} }')
    return {line: tuple(sorted(r, key=lambda x: x.relation_id)) for line, r in result.items()}


@dataclass
class Vehicle:
    vehicle_id: str
    line_id: str
    routes: tuple[Route, Route]
    rng: random.Random
    side: int = 0
    trip_number: int = 1
    station_target: int = 1
    distance_m: float = 0.0
    remaining_stop_s: float = 0.0
    status: str = 'MOVING'
    speed_kmh: float = 0.0
    cruising_kmh: float = 27.0

    def __post_init__(self) -> None:
        self.distance_m = self.route.stations_m[0]
        self.cruising_kmh = self.rng.uniform(23, 35)

    @property
    def route(self) -> Route:
        return self.routes[self.side]

    @property
    def trip_id(self) -> str:
        return f'{self.vehicle_id}-TRIP{self.trip_number:05d}'

    def tick(self, seconds: float, *, dwell_seconds: float = 30.0,
             turnaround_seconds: float = 120.0) -> None:
        """Un pas de temps; ne franchit pas artificiellement une station."""
        if seconds <= 0:
            raise ValueError('Le pas de simulation doit etre positif')
        if self.remaining_stop_s > 0:
            self.remaining_stop_s = max(0.0, self.remaining_stop_s - seconds)
            self.speed_kmh = 0.0
            if self.remaining_stop_s == 0:
                if self.status == 'TURNAROUND':
                    # Changement de direction sans teleporter la rame ailleurs :
                    # les terminus inverses ont deja ete reconcilies dans le Gold.
                    self.side = 1 - self.side
                    self.trip_number += 1
                    self.distance_m = self.route.stations_m[0]
                    self.station_target = 1
                self.status = 'MOVING'
                self.cruising_kmh = self.rng.uniform(23, 35)
            return

        target = self.route.stations_m[self.station_target]
        speed_kmh = self.cruising_kmh * self.rng.uniform(0.94, 1.04)
        advance = speed_kmh / 3.6 * seconds
        next_distance = min(target, self.distance_m + advance)
        self.speed_kmh = (next_distance - self.distance_m) * 3.6 / seconds
        self.distance_m = next_distance
        self.status = 'MOVING'
        if target - self.distance_m <= 0.001:
            self.speed_kmh = 0.0
            if self.station_target == len(self.route.stations_m) - 1:
                self.status = 'TURNAROUND'
                self.remaining_stop_s = turnaround_seconds
            else:
                self.status = 'DWELLING'
                self.remaining_stop_s = dwell_seconds
                self.station_target += 1

    def next_station_index(self) -> int | None:
        """Indice de la prochaine station dans la direction ACTIVE; None au terminus."""
        if self.status == 'TURNAROUND':
            return None
        return self.station_target if self.station_target < len(self.route.stations_m) else None

    def observed_position(self, noise_m: float) -> tuple[float, float]:
        if noise_m < 0:
            raise ValueError('Le bruit GPS doit etre positif ou nul')
        point = self.route.geometry_m.interpolate(self.distance_m)
        jitter_x = self.rng.gauss(0, noise_m)
        jitter_y = self.rng.gauss(0, noise_m)
        geo = transform(_TO_GPS, type(point)(point.x + jitter_x, point.y + jitter_y))
        return round(geo.x, 7), round(geo.y, 7)


def make_fleet(routes: Mapping[str, tuple[Route, Route]], seed: int = 42) -> list[Vehicle]:
    """Une rame par direction, huit rames au total, identifiants permanents."""
    rng = random.Random(seed)
    fleet = []
    for line in ('T1', 'T2', 'T3', 'T4'):
        pair = routes[line]
        for side in (0, 1):
            vehicle = Vehicle(
                vehicle_id=f'{line}-V{side+1:03d}', line_id=line,
                routes=pair, rng=random.Random(rng.randrange(2**31)), side=side
            )
            fleet.append(vehicle)
    return fleet
