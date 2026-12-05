"""Earth's rings as seen from the ground: pure geometry, checked against known results."""

import math

import pytest

from brstudio.media.ring_geometry import (
    Camera,
    Pixel,
    Rings,
    band_width,
    classify,
    in_shadow,
    render,
    ring_point,
    sky_direction,
    sun_direction,
)

RINGS = Rings()  # 1.5 to 2.5 Earth radii
MIDSUMMER = 172  # the June solstice, the Sun 23.4 degrees north of the ring plane


def test_rings_default_to_an_annulus_inside_the_roche_limit() -> None:
    assert (RINGS.inner, RINGS.outer) == (1.5, 2.5)


# --- directions ---------------------------------------------------------------------------


def test_from_the_equator_the_band_passes_through_the_zenith() -> None:
    for radius in (RINGS.inner, RINGS.outer):
        assert sky_direction(0, ring_point(radius, 0)).altitude == pytest.approx(90)


def test_from_the_equator_the_band_is_edge_on() -> None:
    assert band_width(0, 0, RINGS) == pytest.approx(0, abs=1e-9)


def test_from_45_north_the_bands_middle_sits_low_in_the_south() -> None:
    inner = sky_direction(45, ring_point(RINGS.inner, 0))
    outer = sky_direction(45, ring_point(RINGS.outer, 0))

    assert inner.azimuth == pytest.approx(180)
    assert 1 < inner.altitude < 6  # a few degrees above the southern horizon
    assert outer.altitude == pytest.approx(math.degrees(math.atan(0.4343)), abs=0.5)  # about 23.5


@pytest.mark.parametrize("latitude", [10, 20, 30, -20, -40])
def test_the_band_is_widest_at_its_highest_point_and_narrows_toward_the_horizon(
    latitude: float,
) -> None:
    # Only where the inner edge is above the horizon: Earth hides the band beyond.
    visible = [
        angle
        for angle in range(0, 90, 5)
        if sky_direction(latitude, ring_point(RINGS.inner, angle)).altitude > 0
    ]
    widths = [band_width(latitude, angle, RINGS) for angle in visible]

    assert len(visible) >= 3
    assert widths == sorted(widths, reverse=True)
    assert widths[0] > widths[-1]


@pytest.mark.parametrize("fov", [90, 140, 150])
def test_render_from_the_equator_keeps_the_edge_on_line_at_any_field_of_view(fov: float) -> None:
    camera = Camera(latitude=0, azimuth=90, altitude=60, fov=fov, width=192, height=108)

    rows = render(camera, RINGS, sun_direction(12, MIDSUMMER))

    sky_rows = [row for row in rows if Pixel.SKY in row]
    assert all(Pixel.BAND in row for row in sky_rows)


def test_render_just_off_the_equator_still_draws_the_band() -> None:
    camera = Camera(latitude=0.05, azimuth=90, altitude=60, fov=90, width=192, height=108)

    rows = render(camera, RINGS, sun_direction(12, MIDSUMMER))

    assert sum(Pixel.BAND in row for row in rows) > 50


def test_the_band_leans_toward_the_equator_away_from_a_northern_observer() -> None:
    east = sky_direction(30, ring_point(RINGS.outer, 30))

    assert 90 < east.azimuth < 180  # east of south: the band arcs across the southern sky


# --- the Sun and Earth's shadow -----------------------------------------------------------


def test_the_sun_stands_on_the_meridian_at_noon_and_opposite_at_midnight() -> None:
    noon, midnight = sun_direction(12, MIDSUMMER), sun_direction(0, MIDSUMMER)

    assert (noon[0] > 0, midnight[0] < 0) == (True, True)
    assert (noon[1], midnight[1]) == pytest.approx((0, 0), abs=1e-9)
    assert noon[2] == pytest.approx(math.sin(math.radians(23.44)), abs=0.01)


def test_at_midnight_the_shadow_falls_on_the_band_nearest_the_meridian() -> None:
    sun = sun_direction(0, MIDSUMMER)

    assert in_shadow(ring_point(RINGS.inner, 0), sun)
    assert not in_shadow(ring_point(RINGS.inner, 90), sun)


def test_at_noon_the_band_on_the_meridian_is_sunlit() -> None:
    assert not in_shadow(ring_point(RINGS.inner, 0), sun_direction(12, MIDSUMMER))


# --- the raster ---------------------------------------------------------------------------


def test_classify_puts_the_ground_below_the_horizon() -> None:
    # Looking north from 30 degrees north: the band is in the southern sky, behind the camera.
    camera = Camera(latitude=30, azimuth=0, altitude=0, fov=90, width=160, height=90)

    assert classify(camera, RINGS, sun_direction(12, MIDSUMMER), 80, 89) is Pixel.GROUND
    assert classify(camera, RINGS, sun_direction(12, MIDSUMMER), 80, 1) is Pixel.SKY


def test_render_from_the_equator_looking_up_draws_a_thin_line_through_the_centre() -> None:
    camera = Camera(latitude=0, azimuth=90, altitude=89.9, fov=90, width=160, height=90)

    rows = render(camera, RINGS, sun_direction(12, MIDSUMMER))

    band = [x for x, pixel in enumerate(rows[45]) if pixel is Pixel.BAND]
    assert band != []
    assert max(band) - min(band) <= 3
    assert 70 <= min(band) <= 90


def test_render_at_midnight_puts_the_gap_at_the_top_of_the_band() -> None:
    camera = Camera(latitude=20, azimuth=180, altitude=50, fov=110, width=192, height=108)

    rows = render(camera, RINGS, sun_direction(0, MIDSUMMER))

    centre = [rows[y][96] for y in range(108)]
    edge = [rows[y][4] for y in range(108)]
    assert (Pixel.GAP in centre, Pixel.BAND in centre) == (True, False)
    assert Pixel.BAND in edge


def test_classify_keeps_a_band_just_off_the_equator_at_its_true_width() -> None:
    # From 0.3 degrees north the band is about 0.4 degrees wide: some 7 pixels at this lens.
    camera = Camera(latitude=0.3, azimuth=180, altitude=85, fov=90)
    sun = sun_direction(12, MIDSUMMER)

    column = [classify(camera, RINGS, sun, 960, y) for y in range(camera.height)]

    assert column.count(Pixel.BAND) >= 5
