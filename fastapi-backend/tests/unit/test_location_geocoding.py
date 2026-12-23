"""geocode_location_address: sets coordinates when found, never raises."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.models.location import Location
from app.routers.locations import geocode_location_address
from app.schemas.geocoding import Coordinates
from app.services.geocoding_service import GeocodingService


def make_location() -> Location:
    return Location(
        name="Home", address1="1 Main St", city="New York", state="NY",
        zipcode="10001", country="USA",
    )


@pytest.fixture
def service():
    svc = MagicMock(spec=GeocodingService)
    svc.geocode_location = AsyncMock(
        return_value=Coordinates(latitude=40.7484, longitude=-73.9967)
    )
    return svc


async def test_sets_coordinates_without_sending_the_street(service):
    location = make_location()

    await geocode_location_address(location, service)

    service.geocode_location.assert_awaited_once_with(
        zipcode="10001", country="USA", city="New York", state="NY"
    )
    assert (location.latitude, location.longitude) == (40.7484, -73.9967)


async def test_no_match_leaves_coordinates_unset(service):
    service.geocode_location.return_value = None
    location = make_location()

    await geocode_location_address(location, service)

    assert location.latitude is None


async def test_geocoding_failure_does_not_raise(service):
    service.geocode_location.side_effect = HTTPException(503, "unavailable")
    location = make_location()

    await geocode_location_address(location, service)

    assert location.latitude is None
