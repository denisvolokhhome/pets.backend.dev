"""Reordering pet photos and choosing the main photo (PUT /images/reorder, /image/{id}/primary)."""
import bcrypt
import pytest
from sqlalchemy import select

from app.models.pet import Pet
from app.models.pet_image import PetImage
from app.models.user import User


async def _login(client, email):
    r = await client.post("/api/auth/jwt/login", data={"username": email, "password": "testpass123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _pet_with_images(session, owner, n=3):
    pet = Pet(user_id=owner.id, name="Rex", image_path="pets/a0.jpg", image_file_name="a0.jpg")
    session.add(pet)
    await session.flush()
    images = [
        PetImage(pet_id=pet.id, image_path=f"pets/a{i}.jpg", image_file_name=f"a{i}.jpg",
                 display_order=i, is_primary=i == 0)
        for i in range(n)
    ]
    session.add_all(images)
    await session.commit()
    return pet, images


async def _db_images(session, pet_id):
    rows = (await session.execute(
        select(PetImage).where(PetImage.pet_id == pet_id)
        .order_by(PetImage.display_order).execution_options(populate_existing=True)
    )).scalars().all()
    return [(img.id, img.display_order, img.is_primary) for img in rows]


@pytest.fixture
async def other_breeder(async_session) -> User:
    user = User(email="other-breeder@example.com", name="Other", is_active=True, is_verified=True,
                is_breeder=True, hashed_password=bcrypt.hashpw(b"testpass123", bcrypt.gensalt()).decode())
    async_session.add(user)
    await async_session.commit()
    return user


@pytest.mark.asyncio
async def test_reorder_sets_order_primary_and_legacy_fields(unauthenticated_client, async_session, test_breeder):
    pet, (a, b, c) = await _pet_with_images(async_session, test_breeder)
    h = await _login(unauthenticated_client, test_breeder.email)

    r = await unauthenticated_client.put(
        f"/api/pets/{pet.id}/images/reorder", json={"image_ids": [c.id, a.id, b.id]}, headers=h)

    assert r.status_code == 200, r.text
    body = r.json()
    assert [img["id"] for img in body] == [c.id, a.id, b.id]
    assert [img["display_order"] for img in body] == [0, 1, 2]
    assert [img["is_primary"] for img in body] == [True, False, False]
    assert body[0]["image_url"] == "/storage/pets/a2.jpg"
    assert body[0]["updated_at"] is not None
    assert await _db_images(async_session, pet.id) == [(c.id, 0, True), (a.id, 1, False), (b.id, 2, False)]
    await async_session.refresh(pet)
    assert (pet.image_path, pet.image_file_name) == ("pets/a2.jpg", "a2.jpg")

    detail = await unauthenticated_client.get(f"/api/pets/{pet.id}", headers=h)
    assert [img["id"] for img in detail.json()["images"]] == [c.id, a.id, b.id]


@pytest.mark.asyncio
@pytest.mark.parametrize("ids", ["missing", "duplicate", "extra", "foreign"])
async def test_reorder_rejects_wrong_id_set(unauthenticated_client, async_session, test_breeder, other_breeder, ids):
    pet, (a, b, c) = await _pet_with_images(async_session, test_breeder)
    _, (foreign, *_) = await _pet_with_images(async_session, other_breeder, n=1)
    image_ids = {
        "missing": [a.id, b.id],
        "duplicate": [a.id, b.id, c.id, a.id],
        "extra": [a.id, b.id, c.id, foreign.id],
        "foreign": [a.id, b.id, foreign.id],
    }[ids]
    h = await _login(unauthenticated_client, test_breeder.email)

    r = await unauthenticated_client.put(
        f"/api/pets/{pet.id}/images/reorder", json={"image_ids": image_ids}, headers=h)

    assert r.status_code == 400
    assert r.json()["detail"] == "image_ids must list every photo of this pet exactly once"
    assert await _db_images(async_session, pet.id) == [(a.id, 0, True), (b.id, 1, False), (c.id, 2, False)]


@pytest.mark.asyncio
async def test_reorder_empty_pet_returns_empty_list(unauthenticated_client, async_session, test_breeder):
    pet, _ = await _pet_with_images(async_session, test_breeder, n=0)
    h = await _login(unauthenticated_client, test_breeder.email)

    r = await unauthenticated_client.put(f"/api/pets/{pet.id}/images/reorder", json={"image_ids": []}, headers=h)

    assert r.status_code == 200
    assert r.json() == []


@pytest.mark.asyncio
async def test_reorder_other_users_pet_is_404(unauthenticated_client, async_session, test_breeder, other_breeder):
    pet, (a,) = await _pet_with_images(async_session, other_breeder, n=1)
    h = await _login(unauthenticated_client, test_breeder.email)

    r = await unauthenticated_client.put(f"/api/pets/{pet.id}/images/reorder", json={"image_ids": [a.id]}, headers=h)

    assert r.status_code == 404
    assert r.json()["detail"] == "Pet not found"


@pytest.mark.asyncio
async def test_set_primary_keeps_order_and_updates_legacy_fields(unauthenticated_client, async_session, test_breeder):
    pet, (a, b, c) = await _pet_with_images(async_session, test_breeder)
    h = await _login(unauthenticated_client, test_breeder.email)

    r = await unauthenticated_client.put(f"/api/pets/{pet.id}/image/{b.id}/primary", headers=h)

    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["id"], body["is_primary"], body["display_order"]) == (b.id, True, 1)
    assert await _db_images(async_session, pet.id) == [(a.id, 0, False), (b.id, 1, True), (c.id, 2, False)]
    await async_session.refresh(pet)
    assert (pet.image_path, pet.image_file_name) == ("pets/a1.jpg", "a1.jpg")


@pytest.mark.asyncio
async def test_set_primary_other_users_pet_is_404(unauthenticated_client, async_session, test_breeder, other_breeder):
    pet, (a,) = await _pet_with_images(async_session, other_breeder, n=1)
    h = await _login(unauthenticated_client, test_breeder.email)

    r = await unauthenticated_client.put(f"/api/pets/{pet.id}/image/{a.id}/primary", headers=h)

    assert r.status_code == 404
    assert r.json()["detail"] == "Pet not found"


@pytest.mark.asyncio
async def test_set_primary_image_of_another_pet_is_404(unauthenticated_client, async_session, test_breeder):
    pet, (a, *_) = await _pet_with_images(async_session, test_breeder)
    _, (other_img,) = await _pet_with_images(async_session, test_breeder, n=1)
    h = await _login(unauthenticated_client, test_breeder.email)

    r = await unauthenticated_client.put(f"/api/pets/{pet.id}/image/{other_img.id}/primary", headers=h)

    assert r.status_code == 404
    assert r.json()["detail"] == "Image not found"
    assert (await _db_images(async_session, pet.id))[0] == (a.id, 0, True)
