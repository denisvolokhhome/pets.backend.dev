# Contact support — API contract

A support request is a conversation in Messages between the user and the **"Breedly Support"**
system account, plus an `open` / `closed` status. All routes need a signed-in user (401 otherwise).
Errors are `{"detail": ..., "error_code": ...}`.

## Rules

- A new request is `open`. Submitting it emails `SUPPORT_EMAIL` (name, user id, email, account type,
  category, subject, message, time) and a confirmation to the user. Emails go out after the
  response; if SMTP fails the request is still saved and the failure is logged.
- Every submission starts its own conversation.
- Support agents can close and reopen a request. A message from the **user** in a closed request
  reopens it; a message from support does not.
- Agents answer in the normal Messages endpoints. Their messages are stored as sent by the support
  account: the user never sees the agent's name, id or email. Which agent replied is only in the
  server log.
- A support reply notifies the user (in-app + email, per their "messages" preference). A user reply
  notifies every active agent the same way. A new request does not: it arrives by `SUPPORT_EMAIL`.
- Read status is shared: a thread opened by one agent is read for all agents.
  `PATCH /api/messages/{message_id}/read` works for the receiving side only; for a message sent by
  the viewer's side it returns 200 and changes nothing.
- An agent's own request is shown to them as the requester; another agent has to answer it.

## Making an account a support agent

Add the account's email to `SUPPORT_AGENT_EMAILS` in the server's `.env` (comma-separated, spelled
exactly as stored for the account, including case) and recreate the backend container.

- The account must have a **verified email**; unverified accounts are ignored.
- Add an email only after its owner has registered and can sign in. Listing an unregistered address
  would let whoever registers it first try to get it verified.
- Users with `users.is_superuser = true` are agents too (no API or UI sets that flag).
- Removing the email removes the access.

## Endpoints

### `GET /api/support/me`

```json
{ "is_support_agent": true, "support_user_id": "b4eed175-0000-4000-8000-000000000001" }
```

Use it to decide whether to show the support view (all requests, close / reopen buttons).

### `GET /api/support/categories`

`[{ "value": "bug_report", "label": "Bug Report" }, ...]` — values: `account_conversion`,
`account_issue`, `billing`, `bug_report`, `feature_request`, `verification`, `other`.

### `POST /api/support/requests` → 201

```json
{ "message": "Photo upload fails every time", "subject": "Can't upload", "category": "bug_report" }
```

| Field | Rules |
|---|---|
| `message` | required, 10–5000 characters after trimming; 400 if it is a JSON "card" or JSON nested too deep to check |
| `subject` | optional, up to 200 |
| `category` | optional, one of the values above |

Returns a **SupportRequest**:

```json
{
  "id": "uuid",
  "request_number": "BR-20261227-A1B2C3",
  "conversation_id": "uuid",
  "subject": "Can't upload",
  "category": "bug_report",
  "status": "open",
  "user_id": "uuid",
  "user_name": "Test Seeker",
  "user_email": "seeker@example.com",
  "last_message": "Photo upload fails every time",
  "last_message_from_support": false,
  "unread_count": 0,
  "created_at": "2026-12-27T10:00:00Z",
  "updated_at": "2026-12-27T10:00:00Z",
  "closed_at": null
}
```

`conversation_id` is the `thread_id` of the messages API. `last_message` is a preview of up to 100
characters. `unread_count` is for the viewer. `updated_at` is the last message or status change.

Errors: 422 validation · 429 more than 5 requests per hour per user (shared with the older route).

### `GET /api/support/requests?status=open|closed&skip=0&limit=20`

Agents get all requests, everyone else their own; latest activity first. `limit` is 1–100.

```json
{ "requests": [SupportRequest], "total": 1, "limit": 20, "offset": 0 }
```

### `PATCH /api/support/requests/{id}` — agents only

`{ "status": "closed" }` or `{ "status": "open" }` → 200 SupportRequest. Idempotent.
Errors: 403 not an agent · 404 unknown id · 422 other status.

### `POST /api/support/request` (older route)

Used by the current frontend and kept as is: `category` and `subject` (3–200) are required, returns
200 `{ "request_number", "message" }`. It creates the same conversation as `POST /requests`; new
code should use `/requests`.

## Messages endpoints

Support messages have `context_type: "support"` and `context_id` = support request id.

- **Reply (both sides):** `POST /api/messages/direct` with
  `{ "thread_id": conversation_id, "receiver_id": <any uuid, ignored>, "message": "..." }`
  (1–2000 characters), or `POST /api/messages/{message_id}/respond`.
- **Thread:** `GET /api/messages/threads/{conversation_id}` adds
  `support_request: { id, request_number, subject, category, status }` (`null` for other threads).
- **Inbox and unread count:** `GET /api/messages/` and `/unread-count` include all support
  conversations for agents.
- **`is_mine`** (inbox items and thread messages): sent by the viewer's side. For an agent it is
  true on "Breedly Support" messages, whose `sender_id` is **not** the agent's own id. Use
  `is_mine` instead of `sender_id === currentUser.id`; the other party is
  `is_mine ? receiver_name : sender_name`.
- Other accounts whose name contains "Breedly Support" are shown as "Breedly user" in Messages. To mark
  official support in the UI, check `sender_id === support_user_id`, not the name.
- The support account is not a breeder and has no public profile. It can only be written to inside
  an existing support thread.

## Storage

Table `support_requests` (migration `w0x1y2z3a4b5`). The support account is a row in `users` with the
fixed id above, created with the first request: inactive, random password, address on
`system.invalid`. It is left out of the admin user list and user statistics.
