"""
Locations router for managing location records.

This module provides CRUD operations for location management including:
- Creating and updating location records
- Listing locations owned by the authenticated user
- Managing location information (address, type, etc.)
- Automatic geocoding of addresses to coordinates

All endpoints require authentication and users can only access their own locations.
"""
import logging
import uuid
from typing import List, Optional

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, status
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_async_session
from app.dependencies import current_active_user, get_redis, settings, check_location_limit
from app.models.location import Location
from app.models.user import User
from app.schemas.location import LocationCreate, LocationRead, LocationUpdate
from app.services.geocoding_service import GeocodingService
from app.services.zip_table import normalize_us_zip

logger = logging.getLogger(__name__)


router = APIRouter(
    prefix="/api/locations",
    tags=["locations"],
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Not authorized to access this resource"},
        404: {"description": "Location not found"},
    }
)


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


_US_COUNTRY_NAMES = {"", "us", "usa", "u.s.", "u.s.a.", "united states", "united states of america"}


async def geocode_location_address(
    location: Location,
    geocoding_service: GeocodingService
) -> None:
    """
    Set a location's coordinates from its address; never raises.

    US locations resolve from the ZIP code via the offline ZIP table (no
    network). Locations outside the US, or whose postcode is not a US ZIP,
    fall back to a free-text Nominatim lookup. If neither yields coordinates,
    the location keeps whatever coordinates it had and is still saved.

    Args:
        location: Location object to geocode
        geocoding_service: Geocoding service instance
    """
    try:
        country = (location.country or "").strip().lower()
        us_zip = normalize_us_zip(location.zipcode)
        if us_zip and country in _US_COUNTRY_NAMES:
            try:
                coords = await geocoding_service.geocode_zip(us_zip)
            except HTTPException as e:
                logger.warning(
                    f"ZIP {location.zipcode} of location {location.id} not geocoded: {e.detail}"
                )
                return
        else:
            parts = [location.address1, location.address2, location.city,
                     location.state, location.zipcode, location.country]
            full_address = ", ".join(p for p in parts if p)
            coords = await geocoding_service.geocode_address(full_address)
            if coords is None:
                logger.warning(f"No geocoding match for location {location.id}: {full_address}")
                return

        location.set_coordinates(coords.latitude, coords.longitude)
        logger.info(
            f"Geocoded location {location.id}: {coords.latitude}, {coords.longitude}"
        )
    except Exception as e:
        logger.warning(
            f"Failed to geocode location {location.id}: {e}. "
            f"Location will be saved without new coordinates."
        )


@router.post("/", response_model=LocationRead, status_code=status.HTTP_201_CREATED)
async def create_location(
    location_data: LocationCreate,
    user: User = Depends(check_location_limit),
    session: AsyncSession = Depends(get_async_session),
    geocoding_service: GeocodingService = Depends(get_geocoding_service),
) -> Location:
    """
    Create a new location record with automatic geocoding.
    
    The location will be associated with the authenticated user.
    Locations represent physical addresses where pets are kept.
    
    **Automatic Geocoding:**
    - The system automatically converts the address to coordinates
    - US addresses resolve from the ZIP code (offline ZIP table)
    - Coordinates are stored in PostGIS geometry column for spatial queries
    - If geocoding fails, location is still created but won't appear in map searches
    
    **Required fields:**
    - name: Location name
    - address1: Primary address line
    - city: City name
    - country: Country name
    
    **Optional fields:**
    - address2: Secondary address line
    - state: State/province
    - zipcode: Postal/ZIP code
    - location_type: Type of location (e.g., "home", "kennel")
    - is_published: Whether location is visible on map (default: True)
    
    **Example:**
    ```json
    {
        "name": "Main Kennel",
        "address1": "123 Main Street",
        "address2": "Suite 100",
        "city": "Springfield",
        "state": "IL",
        "country": "USA",
        "zipcode": "62701",
        "location_type": "kennel",
        "is_published": true
    }
    ```
    
    **Returns:** The created location record with generated ID and coordinates
    """
    # A breeder's first location is always the default (used to prefill new pets)
    make_default = location_data.is_default
    if not make_default:
        existing = await session.execute(
            sa.select(sa.func.count()).select_from(Location).where(Location.user_id == user.id)
        )
        make_default = existing.scalar_one() == 0

    # If this location is being set as default, unset all others first
    if make_default:
        await session.execute(
            sa.update(Location)
            .where(Location.user_id == user.id)
            .values(is_default=False)
        )

    # Create new location instance
    location = Location(
        user_id=user.id,
        name=location_data.name,
        address1=location_data.address1,
        address2=location_data.address2,
        city=location_data.city,
        state=location_data.state,
        country=location_data.country,
        zipcode=location_data.zipcode,
        location_type=location_data.location_type,
        is_published=location_data.is_published,
        is_default=make_default,
        phone=location_data.phone,
        show_phone=location_data.show_phone,
    )
    
    # Add to session first to get an ID
    session.add(location)
    await session.flush()
    
    # Try to automatically geocode the address (non-blocking)
    try:
        await geocode_location_address(location, geocoding_service)
    except Exception as e:
        # Geocoding failed, but that's okay - location can still be created
        logger.warning(f"Geocoding failed for location {location.id}: {e}. Location saved without coordinates.")
    
    # Commit with or without coordinates
    await session.commit()
    await session.refresh(location)
    
    logger.info(
        f"Created location {location.id} for user {user.id} "
        f"with coordinates: {location.latitude}, {location.longitude}"
    )
    
    return location


@router.get("/", response_model=List[LocationRead])
async def list_locations(
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
    skip: int = 0,
    limit: int = 100,
) -> List[dict]:
    """
    List all locations owned by the authenticated user.
    
    Results are ordered by creation date descending (most recent first).
    Users can only see their own locations.
    Each location includes a list of pets assigned to it.
    """
    from app.models.pet import Pet
    
    # CRITICAL: Filter by user_id to ensure users only see their own locations
    query = (
        select(Location)
        .where(Location.user_id == user.id)
        .offset(skip)
        .limit(limit)
        .order_by(Location.created_at.desc())
    )
    
    result = await session.execute(query)
    locations = result.scalars().all()
    
    # For each location, fetch associated pets
    locations_with_pets = []
    for location in locations:
        pet_query = select(Pet).where(Pet.location_id == location.id)
        pet_result = await session.execute(pet_query)
        pets = pet_result.scalars().all()
        
        # Convert location to dict and add pets
        location_dict = {
            "id": location.id,
            "user_id": location.user_id,
            "name": location.name,
            "address1": location.address1,
            "address2": location.address2,
            "city": location.city,
            "state": location.state,
            "country": location.country,
            "zipcode": location.zipcode,
            "location_type": location.location_type,
            "is_published": location.is_published,
            "is_default": location.is_default,
            "created_at": location.created_at,
            "updated_at": location.updated_at,
            "pets": [{"id": pet.id, "name": pet.name} for pet in pets]
        }
        locations_with_pets.append(location_dict)
    
    return locations_with_pets


@router.get("/{location_id}", response_model=LocationRead)
async def get_location(
    location_id: int,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> Location:
    """
    Get a single location by ID.
    
    The location must be owned by the authenticated user.
    """
    query = select(Location).where(
        Location.id == location_id,
        Location.user_id == user.id
    )
    result = await session.execute(query)
    location = result.scalar_one_or_none()
    
    if location is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Location not found"
        )
    
    return location


@router.put("/{location_id}", response_model=LocationRead)
async def update_location(
    location_id: int,
    location_update: LocationUpdate,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
    geocoding_service: GeocodingService = Depends(get_geocoding_service),
) -> Location:
    """
    Update a location record with automatic geocoding.
    
    The location must be owned by the authenticated user.
    Only provided fields will be updated.
    
    **Automatic Geocoding:**
    - If address fields are updated, the system automatically re-geocodes
    - Updates coordinates in PostGIS geometry column
    - If geocoding fails, location is still updated but coordinates remain unchanged
    """
    # Fetch the location
    query = select(Location).where(
        Location.id == location_id,
        Location.user_id == user.id
    )
    result = await session.execute(query)
    location = result.scalar_one_or_none()
    
    if location is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Location not found"
        )
    
    # Track if address fields changed
    address_changed = False
    update_data = location_update.model_dump(exclude_unset=True)
    
    # Check if any address fields are being updated
    address_fields = {'address1', 'address2', 'city', 'state', 'zipcode', 'country'}
    if any(field in update_data for field in address_fields):
        address_changed = True
    
    # If setting as default, unset all other locations first
    if update_data.get('is_default'):
        await session.execute(
            sa.update(Location)
            .where(Location.user_id == user.id, Location.id != location_id)
            .values(is_default=False)
        )
    
    # Update fields that were provided
    for field, value in update_data.items():
        setattr(location, field, value)
    
    # Re-geocode if address changed
    if address_changed:
        logger.info(f"Address changed for location {location_id}, re-geocoding...")
        try:
            await geocode_location_address(location, geocoding_service)
        except Exception as e:
            logger.warning(f"Re-geocoding failed for location {location_id}: {e}. Location updated without new coordinates.")
    
    await session.commit()
    await session.refresh(location)
    
    return location


@router.patch("/{location_id}", response_model=LocationRead)
async def patch_location(
    location_id: int,
    location_update: LocationUpdate,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
    geocoding_service: GeocodingService = Depends(get_geocoding_service),
) -> Location:
    """
    Partially update a location record (PATCH method) with automatic geocoding.
    
    The location must be owned by the authenticated user.
    Only provided fields will be updated.
    
    **Automatic Geocoding:**
    - If address fields are updated, the system automatically re-geocodes
    - Updates coordinates in PostGIS geometry column
    - If geocoding fails, location is still updated but coordinates remain unchanged
    """
    # Fetch the location
    query = select(Location).where(
        Location.id == location_id,
        Location.user_id == user.id
    )
    result = await session.execute(query)
    location = result.scalar_one_or_none()
    
    if location is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Location not found"
        )
    
    # Track if address fields changed
    address_changed = False
    update_data = location_update.model_dump(exclude_unset=True)
    
    # Check if any address fields are being updated
    address_fields = {'address1', 'address2', 'city', 'state', 'zipcode', 'country'}
    if any(field in update_data for field in address_fields):
        address_changed = True
    
    # If setting as default, unset all other locations first
    if update_data.get('is_default'):
        await session.execute(
            sa.update(Location)
            .where(Location.user_id == user.id, Location.id != location_id)
            .values(is_default=False)
        )
    
    # Update fields that were provided
    for field, value in update_data.items():
        setattr(location, field, value)
    
    # Re-geocode if address changed
    if address_changed:
        logger.info(f"Address changed for location {location_id}, re-geocoding...")
        try:
            await geocode_location_address(location, geocoding_service)
        except Exception as e:
            logger.warning(f"Re-geocoding failed for location {location_id}: {e}. Location updated without new coordinates.")
    
    await session.commit()
    await session.refresh(location)
    
    return location


@router.post("/{location_id}/set-default", response_model=LocationRead)
async def set_default_location(
    location_id: int,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> Location:
    """
    Set a location as the default for new pet creation.
    
    Only one location can be the default at a time.
    Setting a new default will automatically unset the previous one.
    """
    # Fetch the location
    query = select(Location).where(
        Location.id == location_id,
        Location.user_id == user.id
    )
    result = await session.execute(query)
    location = result.scalar_one_or_none()
    
    if location is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Location not found"
        )
    
    # Unset default on all other locations
    await session.execute(
        sa.update(Location)
        .where(Location.user_id == user.id, Location.id != location_id)
        .values(is_default=False)
    )
    
    # Set this location as default
    location.is_default = True
    await session.commit()
    await session.refresh(location)
    
    return location


@router.delete("/{location_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_location(
    location_id: int,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> None:
    """
    Delete a location record.
    
    The location must be owned by the authenticated user.
    This is a hard delete. The location will be permanently removed from the database.
    
    **Important:** Cannot delete locations that have associated pets or active services.
    You must first remove or reassign all pets from this location, and ensure no active
    services are linked to it.
    """
    from app.models.pet import Pet
    from app.models.service import service_locations, Service
    
    # Fetch the location
    query = select(Location).where(
        Location.id == location_id,
        Location.user_id == user.id
    )
    result = await session.execute(query)
    location = result.scalar_one_or_none()
    
    if location is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Location not found"
        )
    
    # Check if location has associated pets
    pet_query = select(Pet).where(Pet.location_id == location_id)
    pet_result = await session.execute(pet_query)
    associated_pets = pet_result.scalars().all()
    
    if associated_pets:
        pet_names = [pet.name for pet in associated_pets]
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": f"Cannot delete location with {len(associated_pets)} associated pet(s). Please remove or reassign all pets from this location first.",
                "pet_count": len(associated_pets),
                "pet_names": pet_names
            }
        )
    
    # Check if location is linked to any active (non-deleted) services
    active_services_query = (
        select(Service)
        .join(service_locations, Service.id == service_locations.c.service_id)
        .where(
            service_locations.c.location_id == location_id,
            Service.is_deleted == False,
        )
    )
    active_services_result = await session.execute(active_services_query)
    active_services = active_services_result.scalars().all()
    
    if active_services:
        service_titles = [svc.title for svc in active_services]
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot delete location: it is used by services: {service_titles}"
        )
    
    # Delete the location
    await session.delete(location)
    await session.commit()
