"""Contact support: requests, agent access through Messages, open/closed status."""
import asyncio
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.message import Message
from app.models.user import User
from app.services import email_service as email_module
from app.services import support_service as support_module
from app.services.message_service import display_name, message_preview
from app.services.support_service import SUPPORT_USER_ID, support_service

BODY = {"subject": "Can't upload", "category": "bug_report", "message": "Photo upload fails <b>every</b> time"}


@pytest.fixture
def sent_emails(monkeypatch):
    sent = []

    async def fake_send_email(self, to, subject, html, text=None, headers=None, **kwargs):
        sent.append({"to": to, "subject": subject, "html": html, "text": text})
        return True

    monkeypatch.setattr(email_module.EmailService, "send_email", fake_send_email)
    return sent


@pytest.fixture(autouse=True)
def agent_emails(monkeypatch, sent_emails):
    monkeypatch.setattr(support_module.settings, "support_agent_emails", " owner@example.com ,other@example.com")


@pytest.fixture
async def agent(async_session) -> User:
    user = User(email="owner@example.com", name="Olive Owner", hashed_password="x",
                is_active=True, is_verified=True, is_breeder=True)
    async_session.add(user)
    await async_session.commit()
    return user


@pytest.fixture
def as_user(unauthenticated_client):
    """as_user(user) → the client, signed in as that user."""
    from app.dependencies import current_active_user
    from app.main import app

    def switch(user):
        app.dependency_overrides[current_active_user] = lambda: user
        return unauthenticated_client

    return switch


@pytest.fixture
async def request_(as_user, test_pet_seeker, agent):
    r = await as_user(test_pet_seeker).post("/api/support/requests", json=BODY)
    assert r.status_code == 201, r.text
    return r.json()


async def _reply(client, thread_id, text="A reply"):
    return await client.post("/api/messages/direct", json={
        "receiver_id": str(SUPPORT_USER_ID), "thread_id": thread_id, "message": text})


async def _status(as_user, agent, request_id):
    rows = (await as_user(agent).get("/api/support/requests")).json()["requests"]
    return next(r["status"] for r in rows if r["id"] == request_id)


# ── Creating ────────────────────────────────────────────────────────────────

async def test_create_stores_conversation_and_emails_support(request_, sent_emails, as_user, test_pet_seeker):
    assert request_["status"] == "open"
    assert request_["subject"] == BODY["subject"]
    assert request_["last_message"] == BODY["message"]

    to_support, to_user = sent_emails
    assert to_support["to"] == "support@breedly.us"
    for value in (test_pet_seeker.name, str(test_pet_seeker.id), test_pet_seeker.email,
                  BODY["message"], "Bug Report", BODY["subject"], "UTC"):
        assert value in to_support["text"]
    assert "<b>every</b>" not in to_support["html"]  # user text is escaped
    assert "&lt;b&gt;every" in to_support["html"]
    assert to_user["to"] == test_pet_seeker.email

    # The user finds the conversation in their normal inbox
    inbox = (await as_user(test_pet_seeker).get("/api/messages/")).json()
    [item] = inbox["messages"]
    assert item["thread_id"] == request_["conversation_id"]
    assert item["receiver_name"] == "Breedly Support"
    assert item["context_type"] == "support" and item["is_mine"] is True
    assert inbox["unread_count"] == 0


async def test_support_email_is_configurable(as_user, test_user, sent_emails, monkeypatch):
    from app.services import support_email
    monkeypatch.setattr(support_email.settings, "support_email", "help@example.com")
    await as_user(test_user).post("/api/support/requests", json={"message": "No subject given here"})
    assert sent_emails[0]["to"] == "help@example.com"
    assert "(no subject)" in sent_emails[0]["subject"]


async def test_email_failure_does_not_lose_the_request(as_user, test_user, monkeypatch):
    async def failing(self, **kwargs):
        return False
    monkeypatch.setattr(email_module.EmailService, "send_email", failing)
    assert (await as_user(test_user).post("/api/support/requests", json=BODY)).status_code == 201
    assert (await as_user(test_user).get("/api/support/requests")).json()["total"] == 1


@pytest.mark.parametrize("body, code", [
    ({"message": "short"}, 422),
    ({"message": " " * 50}, 422),
    ({"message": "x" * 5001}, 422),
    ({"message": "long enough text", "subject": "x" * 201}, 422),
    ({"message": "long enough text", "category": "nope"}, 422),
    ({"message": '{"__type": "location", "name": "x"}'}, 400),
])
async def test_create_validation(as_user, test_user, sent_emails, body, code):
    assert (await as_user(test_user).post("/api/support/requests", json=body)).status_code == code
    assert sent_emails == []


async def test_create_requires_login(unauthenticated_client):
    assert (await unauthenticated_client.post("/api/support/requests", json=BODY)).status_code == 401
    assert (await unauthenticated_client.get("/api/support/requests")).status_code == 401


async def test_create_is_rate_limited_per_user(as_user, test_user, test_pet_seeker):
    codes = [(await as_user(test_user).post("/api/support/requests", json=BODY)).status_code for _ in range(5)]
    assert codes == [201] * 5
    # The older route shares the limit
    assert (await as_user(test_user).post("/api/support/request", json=BODY)).status_code == 429
    assert (await as_user(test_pet_seeker).post("/api/support/requests", json=BODY)).status_code == 201


async def test_legacy_route_creates_the_same_request(as_user, test_user, sent_emails):
    client = as_user(test_user)
    r = await client.post("/api/support/request", json=BODY)
    assert r.status_code == 200
    assert set(r.json()) == {"request_number", "message"}
    [listed] = (await client.get("/api/support/requests")).json()["requests"]
    assert listed["request_number"] == r.json()["request_number"]
    assert len(sent_emails) == 2
    assert (await client.post("/api/support/request", json={"message": BODY["message"]})).status_code == 422


# ── Listing ─────────────────────────────────────────────────────────────────

async def test_list_permissions(as_user, agent, test_user, test_pet_seeker, request_):
    assert (await as_user(test_user).get("/api/support/requests")).json()["total"] == 0
    assert (await as_user(test_pet_seeker).get("/api/support/requests")).json()["total"] == 1

    data = (await as_user(agent).get("/api/support/requests?status=open")).json()
    [row] = data["requests"]
    assert row["user_name"] == test_pet_seeker.name
    assert row["user_id"] == str(test_pet_seeker.id)
    assert row["unread_count"] == 1
    assert row["last_message_from_support"] is False
    assert (await as_user(agent).get("/api/support/requests?status=closed")).json()["total"] == 0
    assert (await as_user(agent).get("/api/support/requests?status=bad")).status_code == 422


async def test_agent_role(as_user, async_session, agent, test_user):
    async def role(user):
        return (await as_user(user).get("/api/support/me")).json()["is_support_agent"]

    assert await role(agent) is True
    assert await role(test_user) is False
    # Listed, but the address was never verified
    impostor = User(email="other@example.com", hashed_password="x", is_active=True,
                    is_verified=False, is_superuser=False)
    async_session.add(impostor)
    await async_session.commit()
    assert await role(impostor) is False
    # A verified account that differs only in case is another person's account
    lookalike = User(email="OWNER@example.com", hashed_password="x", is_active=True,
                     is_verified=True, is_superuser=False)
    async_session.add(lookalike)
    test_user.is_superuser = True
    await async_session.commit()
    assert await role(lookalike) is False
    assert await role(test_user) is True
    # The SQL rule used for notifications agrees
    assert set(await support_service.list_agent_ids(async_session)) == {agent.id, test_user.id}


# ── Replies ─────────────────────────────────────────────────────────────────

async def test_agent_replies_as_breedly_support(
    as_user, async_session, agent, test_pet_seeker, request_, sent_emails
):
    sent_emails.clear()
    thread = request_["conversation_id"]
    client = as_user(agent)
    assert (await client.get("/api/messages/unread-count")).json()["unread_count"] == 1
    [item] = (await client.get("/api/messages/?status=unread")).json()["messages"]
    assert item["sender_name"] == test_pet_seeker.name and item["is_mine"] is False

    data = (await client.get(f"/api/messages/threads/{thread}")).json()
    assert data["support_request"]["id"] == request_["id"]
    assert data["support_request"]["status"] == "open"
    assert (await client.get("/api/messages/unread-count")).json()["unread_count"] == 0

    r = await _reply(client, thread, "We are looking into it")
    assert r.status_code == 201
    assert r.json()["sender_id"] == str(SUPPORT_USER_ID)
    assert r.json()["receiver_id"] == str(test_pet_seeker.id)

    # The user sees Breedly Support, and nothing about the agent
    data = await as_user(test_pet_seeker).get(f"/api/messages/threads/{thread}")
    last = data.json()["messages"][-1]
    assert last["sender_name"] == "Breedly Support" and last["is_mine"] is False
    assert str(agent.id) not in data.text and agent.name not in data.text

    await asyncio.sleep(0.05)  # notification email is sent in a background task
    [email] = sent_emails
    assert email["to"] == test_pet_seeker.email
    assert "Breedly Support" in email["text"] and agent.name not in email["text"]


async def test_respond_endpoint_works_for_both_sides(as_user, agent, test_pet_seeker, request_):
    [first] = (await as_user(agent).get("/api/messages/")).json()["messages"]
    r = await as_user(agent).post(f"/api/messages/{first['id']}/respond", json={"response_text": "Hello"})
    assert r.status_code == 201 and r.json()["sender_id"] == str(SUPPORT_USER_ID)

    await as_user(agent).patch(f"/api/support/requests/{request_['id']}", json={"status": "closed"})
    r = await as_user(test_pet_seeker).post(
        f"/api/messages/{r.json()['id']}/respond", json={"response_text": "Still broken"})
    assert r.status_code == 201 and r.json()["receiver_id"] == str(SUPPORT_USER_ID)
    assert await _status(as_user, agent, request_["id"]) == "open"


async def test_user_reply_notifies_agents(as_user, agent, test_pet_seeker, request_, sent_emails):
    sent_emails.clear()
    await _reply(as_user(test_pet_seeker), request_["conversation_id"])
    await asyncio.sleep(0.05)
    assert [e["to"] for e in sent_emails] == [agent.email]


async def test_non_agent_cannot_reach_someone_elses_request(as_user, async_session, test_user, request_):
    thread = request_["conversation_id"]
    client = as_user(test_user)
    message_id = (await async_session.execute(select(Message.id))).scalar_one()
    assert (await _reply(client, thread)).status_code == 404
    assert (await client.get(f"/api/messages/threads/{thread}")).status_code == 404
    assert (await client.get(f"/api/messages/{message_id}")).status_code == 404
    r = await client.post(f"/api/messages/{message_id}/respond", json={"response_text": "hi"})
    assert r.status_code == 404
    assert (await client.get("/api/messages/")).json()["total"] == 0
    # Nor start a thread with the support account directly
    r = await client.post("/api/messages/direct",
                          json={"receiver_id": str(SUPPORT_USER_ID), "message": "hi"})
    assert r.status_code == 404


async def test_agent_sees_only_support_threads_of_others(
    as_user, agent, test_pet_seeker, test_breeder, request_
):
    r = await as_user(test_pet_seeker).post(
        "/api/messages/direct", json={"receiver_id": str(test_breeder.id), "message": "private"})
    assert r.status_code == 201
    assert (await as_user(agent).get(f"/api/messages/threads/{r.json()['thread_id']}")).status_code == 404
    assert (await as_user(agent).get("/api/messages/")).json()["total"] == 1


async def test_agents_own_request_is_seen_as_the_requester(as_user, agent, sent_emails):
    client = as_user(agent)
    r = (await client.post("/api/support/requests", json=BODY)).json()
    assert (await client.get("/api/messages/unread-count")).json()["unread_count"] == 0
    reply = await _reply(client, r["conversation_id"])
    assert reply.json()["sender_id"] == str(agent.id)
    assert reply.json()["receiver_id"] == str(SUPPORT_USER_ID)


# ── Status ──────────────────────────────────────────────────────────────────

async def test_close_reopen_and_auto_reopen(as_user, agent, test_pet_seeker, request_):
    url = f"/api/support/requests/{request_['id']}"
    r = await as_user(agent).patch(url, json={"status": "closed"})
    assert r.status_code == 200
    assert r.json()["status"] == "closed" and r.json()["closed_at"]
    assert (await as_user(agent).patch(url, json={"status": "open"})).json()["closed_at"] is None
    await as_user(agent).patch(url, json={"status": "closed"})

    # A support reply keeps it closed, a user reply reopens it
    await _reply(as_user(agent), request_["conversation_id"], "Closing note")
    assert await _status(as_user, agent, request_["id"]) == "closed"
    await _reply(as_user(test_pet_seeker), request_["conversation_id"], "It happened again")
    assert await _status(as_user, agent, request_["id"]) == "open"


async def test_status_change_is_agents_only(as_user, agent, test_pet_seeker, request_):
    url = f"/api/support/requests/{request_['id']}"
    assert (await as_user(test_pet_seeker).patch(url, json={"status": "closed"})).status_code == 403
    assert (await as_user(agent).patch(url, json={"status": "pending"})).status_code == 422
    missing = f"/api/support/requests/{SUPPORT_USER_ID}"
    assert (await as_user(agent).patch(missing, json={"status": "closed"})).status_code == 404
    assert await _status(as_user, agent, request_["id"]) == "open"


async def test_reply_racing_with_close_reopens(async_session, as_user, agent, test_pet_seeker, request_):
    """The reply must see a "closed" committed after its session first loaded the request."""
    request_id = uuid.UUID(request_["id"])
    thread_id = uuid.UUID(request_["conversation_id"])
    async with AsyncSession(async_session.bind, expire_on_commit=False) as reply_session:
        stale = await support_service.get_by_thread(reply_session, thread_id)
        assert stale.status == "open"
        await support_service.set_status(async_session, request_id, "closed")

        reply = Message(sender_id=test_pet_seeker.id, receiver_id=SUPPORT_USER_ID, thread_id=thread_id,
                        content="wait", context_type="support", context_id=request_id, is_read=False)
        reply_session.add(reply)
        await support_service.sync_request(reply_session, reply)
        await reply_session.commit()
    await async_session.refresh(await support_service.get_by_thread(async_session, thread_id))
    assert await _status(as_user, agent, request_["id"]) == "open"


async def test_no_transaction_is_open_while_emailing(as_user, async_session, test_user, monkeypatch):
    in_transaction = []

    async def fake_send_email(self, **kwargs):
        in_transaction.append(async_session.in_transaction())
        return True

    monkeypatch.setattr(email_module.EmailService, "send_email", fake_send_email)
    client = as_user(test_user)
    await client.post("/api/support/requests", json=BODY)
    await client.post("/api/support/request", json=BODY)
    assert in_transaction == [False] * 4


@pytest.mark.parametrize("name, shown", [
    ("Breedly Support", "Breedly user"),
    ("  BREEDLY\u00a0 support team", "Breedly user"),
    ("Ann", "Ann"),
])
async def test_other_users_cannot_pose_as_support(name, shown):
    assert display_name(User(id=uuid.uuid4(), name=name)) == shown


async def test_support_account_is_hidden_from_admin_reports(unauthenticated_client, request_, as_user, agent):
    from app.admin_auth import verify_admin_key
    from app.main import app

    await _reply(as_user(agent), request_["conversation_id"])
    app.dependency_overrides[verify_admin_key] = lambda: True
    for path in ("users", "stats/recent-users", "stats/pet-seeker-details"):
        r = await unauthenticated_client.get(f"/api/admin/{path}")
        assert r.status_code == 200, path
        assert "system.invalid" not in r.text, path
    overview = (await unauthenticated_client.get("/api/admin/stats/overview")).json()
    assert overview["users"]["total"] == 2


# ── Regressions ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("message", [
    "[" * 4900,
    '{"__type": "location", "name": "Fake", "n": ' + "[" * 2400 + "]" * 2400 + "}",
])
async def test_deeply_nested_json_is_rejected(as_user, test_user, sent_emails, message):
    """Python's parser gives up on deep nesting (used to be a 500); browsers may render the card."""
    r = await as_user(test_user).post("/api/support/requests", json={"message": message})
    assert r.status_code == 400
    assert sent_emails == []


async def test_nul_characters_are_dropped(as_user, test_user):
    """PostgreSQL can't store them."""
    r = await as_user(test_user).post("/api/support/requests", json={
        "subject": "Can't\x00 upload", "message": "Photo upload\x00 fails"})
    assert r.status_code == 201
    assert r.json()["subject"] == "Can't upload"
    assert r.json()["last_message"] == "Photo upload fails"


async def test_name_cannot_fake_other_fields_of_the_support_email(
    as_user, async_session, test_user, sent_emails
):
    test_user.name = "Bob\nUser ID: 123"
    await async_session.commit()
    await as_user(test_user).post("/api/support/requests", json=BODY)
    ids = [line for line in sent_emails[0]["text"].splitlines() if line.startswith("User ID:")]
    assert ids == [f"User ID: {test_user.id}"]


async def test_only_the_receiving_side_marks_a_message_read(
    as_user, async_session, agent, test_pet_seeker, request_
):
    async def unread(user):
        return (await as_user(user).get("/api/messages/unread-count")).json()["unread_count"]

    # The requester opening their own message must not hide it from the agents
    question = (await async_session.execute(select(Message.id))).scalar_one()
    r = await as_user(test_pet_seeker).patch(f"/api/messages/{question}/read")
    assert r.status_code == 200 and r.json()["is_read"] is False
    assert await unread(agent) == 1
    assert (await as_user(agent).patch(f"/api/messages/{question}/read")).json()["is_read"] is True
    assert await unread(agent) == 0

    # Nor an agent opening a support reply hide it from the requester
    reply = (await _reply(as_user(agent), request_["conversation_id"])).json()["id"]
    assert (await as_user(agent).patch(f"/api/messages/{reply}/read")).json()["is_read"] is False
    assert await unread(test_pet_seeker) == 1


async def test_stored_deeply_nested_json_does_not_break_reading():
    """The parser's depth limit depends on the call stack, so a message accepted near
    the limit can fail when it is read."""
    from app.services.document_access import _card_document_ids

    content = '{"a": ' + "[" * 2400 + "]" * 2400 + "}"
    assert message_preview(content) == content[:100] + "..."
    assert _card_document_ids(content) == []
