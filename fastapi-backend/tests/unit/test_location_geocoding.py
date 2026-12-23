"""geocode_location_address: US ZIPs offline, other addresses via Nominatim."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.models.location import Location
from app.routers.locations import geocode_location_address
from app.schemas.geocoding import Coordinates
from app.services.geocoding_service import GeocodingService


def make_location(**overrides) -> Location:
    fields = dict(
        name="Home", address1="1 Main St", address2=None, city="New York",
        state="NY", zipcode="10001", country="USA",
    )
    fields.update(overrides)
    return Location(**fields)


@pytest.fixture
def service():
    svc = MagicMock(spec=GeocodingService)
    svc.geocode_zip = AsyncMock(return_value=Coordinates(latitude=40.7484, longitude=-73.9967))
    svc.geocode_address = AsyncMock(return_value=Coordinates(latitude=52.52, longitude=13.405))
    return svc


@pytest.mark.parametrize("country", ["USA", "United States", "us", " U.S.A. ", "", None])
async def test_us_location_uses_zip_table(service, country):
    location = make_location(country=country, zipcode="10001-1234")

    await geocode_location_address(location, service)

    service.geocode_zip.assert_awaited_once_with("10001")
    service.geocode_address.assert_not_called()
    assert (location.latitude, location.longitude) == (40.7484, -73.9967)


async def test_unknown_us_zip_leaves_coordinates_unset_without_nominatim(service):
    service.geocode_zip.side_effect = HTTPException(404, "ZIP code 00000 not found")
    location = make_location(zipcode="00000")

    await geocode_location_address(location, service)

    service.geocode_address.assert_not_called()
    assert location.latitude is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"country": "Germany", "zipcode": "10115", "city": "Berlin", "state": None},
        {"country": "USA", "zipcode": "N/A"},
    ],
)
async def test_non_us_address_falls_back_to_free_text(service, overrides):
    location = make_location(**overrides)

    await geocode_location_address(location, service)

    service.geocode_zip.assert_not_called()
    service.geocode_address.assert_awaited_once()
    assert location.latitude == 52.52


async def test_nominatim_failure_does_not_raise(service):
    service.geocode_address.side_effect = HTTPException(503, "unavailable")
    location = make_location(country="Canada", zipcode="M5V 3L9")

    await geocode_location_address(location, service)

    assert location.latitude is None
