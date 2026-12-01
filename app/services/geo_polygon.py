"""Place boundaries drawn on the map: validation and point-in-polygon, no dependencies.

A boundary is a GeoJSON Polygon: {"type": "Polygon", "coordinates": [ring]} where ring is
[[lon, lat], ...] with the first point repeated as the last (a closed loop). Workshops are
a few hundred metres across, so the maths runs on a flat plane in metres around the
polygon's own centre (equirectangular), which is far more exact than a phone's GPS.
"""

import math
from typing import List, Optional, Sequence, Tuple

EARTH_R = 6_371_000.0
MIN_VERTICES, MAX_VERTICES = 3, 200  # distinct corners
MIN_AREA_M2 = 25.0
MAX_RADIUS_M = 5000.0  # no corner may be further than this from the centre
Ring = Sequence[Sequence[float]]
XY = Tuple[float, float]


def _project(ring: Ring, lat0: float, lon0: float) -> List[XY]:
    k = math.cos(math.radians(lat0))
    return [
        (math.radians(lon - lon0) * EARTH_R * k, math.radians(lat - lat0) * EARTH_R)
        for lon, lat in ring
    ]


def centre(ring: Ring) -> Tuple[float, float]:
    """(lat, lon) of the corners' average: a good enough centre for a workshop."""
    pts = ring[:-1]
    return (
        sum(p[1] for p in pts) / len(pts),
        sum(p[0] for p in pts) / len(pts),
    )


def _cross(o: XY, a: XY, b: XY) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _on_segment(p: XY, q: XY, r: XY) -> bool:
    return min(p[0], r[0]) <= q[0] <= max(p[0], r[0]) and min(p[1], r[1]) <= q[
        1
    ] <= max(p[1], r[1])


def _segments_touch(a: XY, b: XY, c: XY, d: XY) -> bool:
    """Do segments ab and cd share any point (crossing, touching or overlapping)?"""
    d1, d2, d3, d4 = _cross(c, d, a), _cross(c, d, b), _cross(a, b, c), _cross(a, b, d)
    if ((d1 > 0) != (d2 > 0) and d1 != 0 and d2 != 0) and (
        (d3 > 0) != (d4 > 0) and d3 != 0 and d4 != 0
    ):
        return True
    return (
        (d1 == 0 and _on_segment(c, a, d))
        or (d2 == 0 and _on_segment(c, b, d))
        or (d3 == 0 and _on_segment(a, c, b))
        or (d4 == 0 and _on_segment(a, d, b))
    )


def _area(pts: List[XY]) -> float:
    return (
        abs(
            sum(
                pts[i][0] * pts[i + 1][1] - pts[i + 1][0] * pts[i][1]
                for i in range(len(pts) - 1)
            )
        )
        / 2
    )


def validate(ring: Ring) -> None:
    """Raise ValueError (a sentence for the person drawing) unless this is one closed,
    simple loop of sensible size."""
    if not isinstance(ring, (list, tuple)) or not all(
        isinstance(p, (list, tuple)) and len(p) == 2 for p in ring
    ):
        raise ValueError("a boundary is a list of [longitude, latitude] corners")
    for lon, lat in ring:
        if not all(
            isinstance(v, (int, float)) and math.isfinite(v) for v in (lon, lat)
        ):
            raise ValueError("corners must be numbers")
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError(
                "a corner is outside the world: check longitude and latitude"
            )
    if len(ring) < 4 or list(ring[0]) != list(ring[-1]):
        raise ValueError(
            "the boundary is not closed: the last corner must equal the first"
        )
    corners = [tuple(p) for p in ring[:-1]]
    if len(set(corners)) != len(corners):
        raise ValueError("the same corner is used twice")
    if not MIN_VERTICES <= len(corners) <= MAX_VERTICES:
        raise ValueError(f"a boundary needs {MIN_VERTICES} to {MAX_VERTICES} corners")
    lat0, lon0 = centre(ring)
    pts = _project(ring, lat0, lon0)
    if any(math.hypot(x, y) > MAX_RADIUS_M for x, y in pts):
        raise ValueError(
            f"a boundary cannot reach further than {MAX_RADIUS_M:.0f} m from its centre"
        )
    n = len(pts) - 1
    for i in range(n):  # a corner that doubles straight back on itself is a spike
        a, b, c = pts[i], pts[i + 1], pts[(i + 2) % n]
        if (
            _cross(a, b, c) == 0
            and (b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1]) < 0
        ):
            raise ValueError("the boundary folds back on itself")
    for i in range(n):
        for j in range(i + 1, n):
            if j == i + 1 or (i == 0 and j == n - 1):  # neighbours share a corner: fine
                continue
            if _segments_touch(pts[i], pts[i + 1], pts[j], pts[j + 1]):
                raise ValueError("the boundary crosses or touches itself")
    if _area(pts) < MIN_AREA_M2:
        raise ValueError(
            f"the boundary is too small (under {MIN_AREA_M2:.0f} square metres)"
        )


def area_m2(ring: Ring) -> float:
    lat0, lon0 = centre(ring)
    return _area(_project(ring, lat0, lon0))


def radius_m(ring: Ring) -> float:
    """Distance from the centre to the furthest corner (the circle that holds the polygon)."""
    lat0, lon0 = centre(ring)
    return max(math.hypot(x, y) for x, y in _project(ring, lat0, lon0))


def contains(ring: Ring, lat: float, lon: float) -> bool:
    """Is the point inside the loop? A point on the edge counts as inside."""
    lat0, lon0 = centre(ring)
    pts = _project(ring, lat0, lon0)
    ((px, py),) = _project([(lon, lat)], lat0, lon0)
    inside = False
    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        if _cross(a, b, (px, py)) == 0 and _on_segment(a, (px, py), b):
            return True
        if (a[1] > py) != (b[1] > py) and px < (b[0] - a[0]) * (py - a[1]) / (
            b[1] - a[1]
        ) + a[0]:
            inside = not inside
    return inside


def overlap(a: Ring, b: Ring) -> bool:
    """Do two boundaries share any ground (edges touching, or one inside the other)?"""
    lat0, lon0 = centre(a)
    pa, pb = _project(a, lat0, lon0), _project(b, lat0, lon0)
    for i in range(len(pa) - 1):
        for j in range(len(pb) - 1):
            if _segments_touch(pa[i], pa[i + 1], pb[j], pb[j + 1]):
                return True
    return contains(a, b[0][1], b[0][0]) or contains(b, a[0][1], a[0][0])


def ring_of(boundary: Optional[dict]) -> Optional[list]:
    return boundary["coordinates"][0] if boundary else None
