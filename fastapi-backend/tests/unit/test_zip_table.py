"""Offline US ZIP table: loading, lookup, nearest-centroid search."""

import pytest

from app.services.zip_table import get_zip_table, haversine_km, normalize_us_zip


@pytest.fixture(scope="module")
def table():
    return get_zip_table()


def test_table_covers_the_us(table):
    assert 40_000 < len(table) < 45_000


@pytest.mark.parametrize(
    "zip_code, city, state_code, lat, lon",
    [
        ("10001", "New York", "NY", 40.7484, -73.9967),
        ("59001", "Absarokee", "MT", 45.5154, -109.4692),
        ("00601", "Adjuntas", "PR", 18.1627, -66.7221),
    ],
)
def test_lookup_known_zip(table, zip_code, city, state_code, lat, lon):
    record = table.lookup(zip_code)
    assert record is not None
    assert (record.city, record.state_code) == (city, state_code)
    assert record.latitude == pytest.approx(lat)
    assert record.longitude == pytest.approx(lon)


def test_lookup_accepts_zip_plus_four(table):
    assert table.lookup("10001-1234").zip_code == "10001"


@pytest.mark.parametrize("value", ["00000", "99999", "1000", "abcde", "", "10001-12"])
def test_lookup_unknown_or_malformed(table, value):
    assert table.lookup(value) is None


@pytest.mark.parametrize(
    "value, expected",
    [("10001", "10001"), (" 10001 ", "10001"), ("10001-1234", "10001"),
     ("1000", None), ("SW1A 1AA", None), (None, None), ("", None)],
)
def test_normalize_us_zip(value, expected):
    assert normalize_us_zip(value) == expected


def test_military_codes_are_excluded(table):
    # APO AE (Germany) has no state and is not a useful search centre.
    assert table.lookup("09001") is None


def test_nearest_returns_closest_centroid(table):
    record = table.nearest(40.7484, -73.9967, 25)
    assert record.zip_code == "10001"


def test_nearest_outside_us_is_none(table):
    assert table.nearest(51.5074, -0.1278, 25) is None  # London


def test_haversine_known_distance():
    # New York -> Los Angeles is about 3936 km.
    assert haversine_km(40.7128, -74.0060, 34.0522, -118.2437) == pytest.approx(3936, rel=0.01)
