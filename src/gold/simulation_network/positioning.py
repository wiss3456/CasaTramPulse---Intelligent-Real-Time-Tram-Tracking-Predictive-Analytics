"""Fonction utilitaire testable de positionnement le long d'un itinéraire."""

from __future__ import annotations

from pyproj import Transformer
from shapely import from_wkt
from shapely.geometry import LineString
from shapely.ops import transform

METRIC_CRS = "EPSG:32629"
TO_METRIC = Transformer.from_crs("EPSG:4326", METRIC_CRS, always_xy=True).transform
TO_WGS84 = Transformer.from_crs(METRIC_CRS, "EPSG:4326", always_xy=True).transform


def position_at_distance(geometry_wkt: str, distance_m: float) -> tuple[float, float]:
    """Retourne (longitude, latitude) au chaînage métrique demandé.

    Refuse explicitement les géométries discontinues et les mesures invalides.
    L'appelant doit aussi contrôler simulation_status == VALID.
    """
    geometry = from_wkt(geometry_wkt)
    if not isinstance(geometry, LineString) or geometry.is_empty or not geometry.is_valid:
        raise ValueError("Géométrie de parcours absente ou non linéaire")
    metric = transform(TO_METRIC, geometry)
    import math
    if not math.isfinite(distance_m) or distance_m < 0 or distance_m > metric.length:
        raise ValueError(f"distance_m doit appartenir à [0, {metric.length:.3f}]")
    point = metric.interpolate(distance_m)
    gps = transform(TO_WGS84, point)
    return gps.x, gps.y
