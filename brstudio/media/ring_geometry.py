"""Earth's rings as seen from the ground: pure geometry for a composition sketch (#149).

Image models draw the shape a prompt suggests, not the shape nature would make, so a
geometry-critical still is guided by a sketch computed here. The frame is Earth's, with Earth's
radius as the unit:
- the z axis points to the north pole;
- the observer stands on the surface at latitude φ on the x-z plane, so x points toward the
  observer's meridian, and y points east.

The rings are an annulus in the equatorial plane (z = 0). The Sun's direction follows the local
hour and the day of the year (its declination). Earth's shadow is the cylinder of Earth's radius
on the side away from the Sun. A rectilinear camera's pixels are labelled by casting a ray
through each one.
"""

import math
from dataclasses import dataclass
from enum import Enum

type Vec = tuple[float, float, float]

OBLIQUITY = 23.44  # degrees: the Sun's greatest distance from the equatorial plane


@dataclass(frozen=True, slots=True)
class Rings:
    """The ring system, in Earth radii. The default sits inside Earth's Roche limit for ice
    (about 2.5 radii), much as Saturn's main rings span about 1.2 to 2.3 of its radii."""

    inner: float = 1.5
    outer: float = 2.5


@dataclass(frozen=True, slots=True)
class SkyDirection:
    """A direction in the observer's sky, in degrees: altitude above the horizon, and azimuth
    from north through east."""

    altitude: float
    azimuth: float


@dataclass(frozen=True, slots=True)
class Camera:
    """A rectilinear camera on the ground at `latitude`, pointed at `azimuth` (from north through
    east) and tilted up by `altitude`, with a horizontal field of view `fov`, all in degrees."""

    latitude: float
    azimuth: float
    altitude: float
    fov: float
    width: int = 1920
    height: int = 1080


class Pixel(Enum):
    """What a pixel of the sketch shows."""

    GROUND = "ground"
    SKY = "sky"
    BAND = "band"  # sunlit ring material
    GAP = "gap"  # ring material in Earth's shadow


def observer(latitude: float) -> Vec:
    """Where an observer at `latitude` stands, on the unit sphere."""
    phi = math.radians(latitude)
    return (math.cos(phi), 0.0, math.sin(phi))


def ring_point(radius: float, angle: float) -> Vec:
    """The point of the ring plane at `radius`, `angle` degrees east of the observer's meridian."""
    theta = math.radians(angle)
    return (radius * math.cos(theta), radius * math.sin(theta), 0.0)


def _local_axes(latitude: float) -> tuple[Vec, Vec, Vec]:
    """The observer's up, north and east, in Earth's frame."""
    phi = math.radians(latitude)
    up = (math.cos(phi), 0.0, math.sin(phi))
    north = (-math.sin(phi), 0.0, math.cos(phi))
    return up, north, (0.0, 1.0, 0.0)


def sky_direction(latitude: float, point: Vec) -> SkyDirection:
    """Where `point` appears in the sky of an observer at `latitude`."""
    up, north, east = _local_axes(latitude)
    d = _unit(_sub(point, observer(latitude)))
    altitude = math.degrees(math.asin(max(-1.0, min(1.0, _dot(d, up)))))
    azimuth = math.degrees(math.atan2(_dot(d, east), _dot(d, north))) % 360
    return SkyDirection(altitude, azimuth)


def band_width(latitude: float, angle: float, rings: Rings) -> float:
    """The band's apparent width, in degrees, at its inner edge `angle` degrees east of the
    meridian: the shortest angular distance from that inner-edge point to the outer edge (the
    width straight across the band, as the eye judges it)."""
    origin = observer(latitude)
    inner = _unit(_sub(ring_point(rings.inner, angle), origin))
    return min(
        _angle_between(inner, _unit(_sub(ring_point(rings.outer, angle + step / 10), origin)))
        for step in range(-900, 901)
    )


def _angle_between(a: Vec, b: Vec) -> float:
    """The angle between unit vectors `a` and `b`, in degrees."""
    return math.degrees(math.acos(max(-1.0, min(1.0, _dot(a, b)))))


def sun_direction(hour: float, day_of_year: int) -> Vec:
    """The unit vector toward the Sun at local solar `hour` on `day_of_year` (1-365)."""
    declination = math.radians(-OBLIQUITY * math.cos(2 * math.pi * (day_of_year + 10) / 365))
    hour_angle = math.radians((hour - 12) * 15)
    return (
        math.cos(declination) * math.cos(hour_angle),
        -math.cos(declination) * math.sin(hour_angle),
        math.sin(declination),
    )


def in_shadow(point: Vec, sun: Vec) -> bool:
    """Whether `point` lies in Earth's shadow: behind Earth from the Sun, within Earth's radius
    of the shadow's axis."""
    along = _dot(point, sun)
    if along >= 0:
        return False
    across = _sub(point, _scale(sun, along))
    return _dot(across, across) < 1.0


def classify(camera: Camera, rings: Rings, sun: Vec, x: int, y: int) -> Pixel:
    """What the camera sees through the centre of pixel (`x`, `y`)."""
    d = _ray(camera, x, y)
    up, _, _ = _local_axes(camera.latitude)
    if _dot(d, up) < 0:
        return Pixel.GROUND
    pixel = _pixel_deg(camera)
    # Next to the equator the band's widest apparent width is about |latitude| times
    # (1/(inner - 1) - 1/(outer - 1)) degrees; when that's under a pixel, the observer counts as
    # in the ring plane and the band is drawn edge-on, one pixel wide, rather than lost.
    edge_on = abs(camera.latitude) * (1 / (rings.inner - 1) - 1 / (rings.outer - 1)) < pixel
    hit = _ring_hit(observer(camera.latitude), d, rings, pixel, edge_on=edge_on)
    if hit is None:
        return Pixel.SKY
    return Pixel.GAP if in_shadow(hit, sun) else Pixel.BAND


def render(camera: Camera, rings: Rings, sun: Vec) -> list[list[Pixel]]:
    """Every pixel of the camera's frame, row by row from the top."""
    return [
        [classify(camera, rings, sun, x, y) for x in range(camera.width)]
        for y in range(camera.height)
    ]


def _ray(camera: Camera, x: int, y: int) -> Vec:
    """The direction through the centre of pixel (`x`, `y`) of a rectilinear camera."""
    up, north, east = _local_axes(camera.latitude)
    az, alt = math.radians(camera.azimuth), math.radians(camera.altitude)
    horizontal = _add(_scale(north, math.cos(az)), _scale(east, math.sin(az)))
    forward = _add(_scale(horizontal, math.cos(alt)), _scale(up, math.sin(alt)))
    right = _add(_scale(north, -math.sin(az)), _scale(east, math.cos(az)))
    image_up = _cross(right, forward)
    half = math.tan(math.radians(camera.fov) / 2)
    u = (2 * (x + 0.5) / camera.width - 1) * half
    v = (1 - 2 * (y + 0.5) / camera.height) * half * camera.height / camera.width
    return _unit(_add(forward, _add(_scale(right, u), _scale(image_up, v))))


def _pixel_deg(camera: Camera) -> float:
    """The angle one pixel spans at the centre of the frame, in degrees (a rectilinear lens's
    widest pixel), so an edge-on band is drawn at least one pixel wide."""
    return math.degrees(2 * math.tan(math.radians(camera.fov) / 2) / camera.width)


def _ring_hit(
    origin: Vec, d: Vec, rings: Rings, grazing_deg: float, *, edge_on: bool
) -> Vec | None:
    """Where a ray first meets ring material, or None. When `edge_on`, the observer counts as
    in the ring plane, and a ray within `grazing_deg` of the plane counts if it passes through
    the annulus within the plane (the band seen edge-on)."""
    if edge_on:
        grazing = abs(math.degrees(math.asin(max(-1.0, min(1.0, d[2]))))) < grazing_deg
        return _in_plane_hit((origin[0], origin[1], 0.0), d, rings) if grazing else None
    if abs(d[2]) < 1e-12:
        return None
    t = -origin[2] / d[2]
    if t <= 0:
        return None
    hit = _add(origin, _scale(d, t))
    radius = math.hypot(hit[0], hit[1])
    return hit if rings.inner <= radius <= rings.outer else None


def _in_plane_hit(origin: Vec, d: Vec, rings: Rings) -> Vec | None:
    """The first point along an in-plane ray whose distance from Earth's centre is within the
    annulus, or None: solve |origin + t d| = r for the outer and inner radii."""
    flat = _unit((d[0], d[1], 0.0))
    b = _dot(origin, flat)
    c0 = _dot(origin, origin)
    for radius in (rings.inner, rings.outer):
        disc = b * b - (c0 - radius * radius)
        if disc < 0:
            continue
        t = -b + math.sqrt(disc)
        if t > 0:
            return _add(origin, _scale(flat, t))
    return None


def _add(a: Vec, b: Vec) -> Vec:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _sub(a: Vec, b: Vec) -> Vec:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _scale(a: Vec, k: float) -> Vec:
    return (a[0] * k, a[1] * k, a[2] * k)


def _dot(a: Vec, b: Vec) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vec, b: Vec) -> Vec:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a: Vec) -> Vec:
    length = math.sqrt(_dot(a, a))
    return _scale(a, 1 / length)
