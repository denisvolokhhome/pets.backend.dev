"""Geocoding API endpoints."""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, Query
from redis.asyncio import Redis

from app.config import Settings
from app.dependencies import get_redis, settings
from app.schemas.geocoding import Address, Coordinates
from app.services.geocoding_service import GeocodingService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/geocode")


def get_geocoding_service(
    redis_client: Optional[Redis] = Depends(get_redis)
) -> GeocodingService:
    """
    Dependency to get geocoding service instance.
    
    Args:
        redis_client: Optional Redis client for caching
        
    Returns:
        GeocodingService: Configured geocoding service
    """
    return GeocodingService(settings, redis_client)


@router.get(
    "/zip",
    response_model=Coordinates,
    summary="Geocode ZIP code",
    description="""
    Convert a US ZIP code to the coordinates of its centroid (forward geocoding).
    
    Answered from a bundled offline ZIP table (GeoNames, CC BY 4.0) covering the
    50 states, DC and the US territories; no external service is called.
    
    ZIP+4 is accepted. A malformed ZIP returns 422, a ZIP that is not in the
    table returns 404.
    """,
    responses={
        200: {
            "description": "Successfully geocoded ZIP code",
            "content": {
                "application/json": {
                    "example": {
                        "latitude": 40.7128,
                        "longitude": -74.0060
                    }
                }
            }
        },
        404: {
            "description": "ZIP code not found",
            "content": {
                "application/json": {
                    "example": {
                        "detail": "ZIP code 99999 not found"
                    }
                }
            }
        },
    }
)
async def geocode_zip(
    zip: str = Query(
        ...,
        pattern=r"^\d{5}(-\d{4})?$",
        description="5-digit US ZIP code (ZIP+4 accepted)",
        examples=["10001"]
    ),
    geocoding_service: GeocodingService = Depends(get_geocoding_service)
) -> Coordinates:
    """
    Convert ZIP code to coordinates.
    
    Args:
        zip: 5-digit US ZIP code
        geocoding_service: Geocoding service instance
        
    Returns:
        Coordinates with latitude and longitude
    """
    logger.info(f"Geocoding ZIP code: {zip}")
    return await geocoding_service.geocode_zip(zip)


@router.get(
    "/reverse",
    response_model=Address,
    summary="Reverse geocode coordinates",
    description="""
    Convert geographic coordinates to address information (reverse geocoding).
    
    Points within 25 km of a US ZIP centroid are answered offline with that ZIP.
    Anything else falls back to Nominatim (rate limited to 1 request per second
    across workers, cached for 24 hours). No match returns 404; if Nominatim is
    unavailable the endpoint returns 503 with a Retry-After header.
    """,
    responses={
        200: {
            "description": "Successfully reverse geocoded coordinates",
            "content": {
                "application/json": {
                    "example": {
                        "zip_code": "10001",
                        "city": "New York",
                        "state": "New York",
                        "country": "United States"
                    }
                }
            }
        },
        400: {
            "description": "Invalid coordinates",
            "content": {
                "application/json": {
                    "example": {
                        "detail": "Invalid latitude: 100. Must be between -90 and 90."
                    }
                }
            }
        },
        503: {
            "description": "Point is outside the US and Nominatim is unavailable (see Retry-After)"
        }
    }
)
async def reverse_geocode(
    lat: float = Query(
        ...,
        ge=-90,
        le=90,
        description="Latitude in decimal degrees",
        examples=[40.7128]
    ),
    lon: float = Query(
        ...,
        ge=-180,
        le=180,
        description="Longitude in decimal degrees",
        examples=[-74.0060]
    ),
    geocoding_service: GeocodingService = Depends(get_geocoding_service)
) -> Address:
    """
    Convert coordinates to address.
    
    Args:
        lat: Latitude in decimal degrees
        lon: Longitude in decimal degrees
        geocoding_service: Geocoding service instance
        
    Returns:
        Address with location details
    """
    logger.info(f"Reverse geocoding coordinates: {lat}, {lon}")
    return await geocoding_service.reverse_geocode(lat, lon)
