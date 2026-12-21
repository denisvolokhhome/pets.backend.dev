"""Litter weight log: weigh a whole litter in one pass and see each offspring's change.

Breeder-only; every route is scoped to the breeder who owns the litter (404 otherwise).
Included before `breedings` in app/main.py so these paths never reach `/api/breedings/{breeding_id}`.
"""
import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_async_session
from app.dependencies import require_breeder
from app.models.user import User
from app.schemas.offspring_weight import (
    LitterWeightLogRead,
    OffspringWeightHistoryRead,
    WeighingCreate,
    WeighingRead,
    WeighingUpdate,
    WeightEntryRead,
    WeightEntryUpdate,
)
from app.services.offspring_weight_service import offspring_weight_service as svc

router = APIRouter(prefix="/api", tags=["weight-log"])


@router.get("/breedings/{breeding_id}/weights", response_model=LitterWeightLogRead)
async def get_litter_weight_log(breeding_id: int, db: AsyncSession = Depends(get_async_session),
                                breeder: User = Depends(require_breeder)):
    """The litter's offspring with their latest weight, and every weighing (newest first) with deltas."""
    return await svc.litter_log(db, breeder, breeding_id)


@router.post("/breedings/{breeding_id}/weighings", response_model=WeighingRead,
             status_code=status.HTTP_201_CREATED)
async def create_weighing(breeding_id: int, data: WeighingCreate,
                          db: AsyncSession = Depends(get_async_session),
                          breeder: User = Depends(require_breeder)):
    """Record the weights of several (usually all) offspring of the litter in one go."""
    return await svc.create_weighing(db, breeder, breeding_id, data)


@router.patch("/breedings/{breeding_id}/weighings/{weighing_id}", response_model=WeighingRead)
async def update_weighing(breeding_id: int, weighing_id: uuid.UUID, data: WeighingUpdate,
                          db: AsyncSession = Depends(get_async_session),
                          breeder: User = Depends(require_breeder)):
    return await svc.update_weighing(db, breeder, breeding_id, weighing_id, data)


@router.delete("/breedings/{breeding_id}/weighings/{weighing_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_weighing(breeding_id: int, weighing_id: uuid.UUID,
                          db: AsyncSession = Depends(get_async_session),
                          breeder: User = Depends(require_breeder)):
    await svc.delete_weighing(db, breeder, breeding_id, weighing_id)


@router.get("/offsprings/{offspring_id}/weights", response_model=OffspringWeightHistoryRead)
async def get_offspring_weights(offspring_id: uuid.UUID, db: AsyncSession = Depends(get_async_session),
                                breeder: User = Depends(require_breeder)):
    """One offspring's weight history, oldest first (for a growth chart)."""
    return await svc.offspring_history(db, breeder, offspring_id)


@router.patch("/offspring-weights/{entry_id}", response_model=WeightEntryRead)
async def update_weight_entry(entry_id: uuid.UUID, data: WeightEntryUpdate,
                              db: AsyncSession = Depends(get_async_session),
                              breeder: User = Depends(require_breeder)):
    return await svc.update_entry(db, breeder, entry_id, data)


@router.delete("/offspring-weights/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_weight_entry(entry_id: uuid.UUID, db: AsyncSession = Depends(get_async_session),
                              breeder: User = Depends(require_breeder)):
    await svc.delete_entry(db, breeder, entry_id)
