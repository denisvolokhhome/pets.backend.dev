# Saved search alerts ("Notify me when pets are available")

When the pet search comes back empty, a **pet seeker** can save the search; Breedly
emails them a "New Pet Alert" digest when offspring matching it are listed.

Flag: `ENABLE_SEARCH_ALERTS` (default off; must match the frontend's
`environment.enableSearchAlerts`). While off, every route below except
`POST /api/search-alerts/unsubscribe` answers 404 and the sweep does not run.

## Rules

- Only accounts with `account_type == "pet_seeker"` can create/list/delete alerts.
- At most `10` active alerts per user. Saving the same search again returns the existing alert.
- An alert announces offspring that become **Available + published** *after* the alert was
  created (`offsprings.listed_at`, stamped by the Offspring mapper events and by
  `release_offspring`), from breeders whose nearest published breeding location lies within
  the radius, filtered by breed / animal kind.
- A background sweep (`services/search_alert_service.py`, every `SEARCH_ALERT_INTERVAL_SECONDS`,
  default 900 s, skipped when SMTP is not configured) sends **at most one digest per alert per
  24 h**, with up to 6 pets ("…and N more" links to the search). Pets not shown lead the next digest.
- `search_alert_deliveries` (unique user + offspring): a user is told about a given pet once,
  however many of their alerts match it — also if the pet is later reserved and released again
  (a release re-announces it only to users who have not heard about it yet).
- Known gap: pets that become visible because their breeder publishes a new location (or is
  reactivated) keep their old `listed_at` and are not announced.
- Unsubscribe tokens are HMAC-signed with `SECRET_KEY` and never expire; rotating `SECRET_KEY`
  invalidates the links in emails already sent.
- If sending fails, the claim and deliveries are rolled back and the next sweep retries.
- Emails need `PUBLIC_API_URL` (e.g. `https://api.breedly.us`) for photos and the RFC 8058
  one-click `List-Unsubscribe` header; without it they go out without both.

## API

All errors are `{"detail": ..., "error_code": ...}`.

### `POST /api/search-alerts` — save a search (pet seeker)

```json
{
  "latitude": 39.14, "longitude": -77.2,
  "radius": 60,
  "zip_code": "20850",
  "location_label": "Rockville, MD",
  "breed_id": 12,
  "animal_kind": "dog"
}
```

`latitude`, `longitude`, `radius` (1–100 miles, integer) are required; `zip_code` (5 digits),
`location_label` (≤120 chars), `breed_id`, `animal_kind` (`dog` | `cat`) are optional.

`201` (created) or `200` (same search already saved):

```json
{
  "id": "6d1f…", "latitude": 39.14, "longitude": -77.2, "radius": 60,
  "zip_code": "20850", "location_label": "Rockville, MD",
  "breed_id": 12, "breed_name": "Australian Shepherd", "animal_kind": "dog",
  "description": "Dogs: Australian Shepherd — within 60 miles of ZIP 20850",
  "is_active": true, "created_at": "2026-12-20T18:00:00Z", "last_notified_at": null
}
```

Errors: `401` not logged in · `403 {"detail": "PET_SEEKER_REQUIRED", "error_code": "FORBIDDEN"}`
(breeder / service account) · `409 {"detail": "SEARCH_ALERT_LIMIT_REACHED", "error_code": "HTTP_409"}` ·
`422` validation (bad radius/ZIP/kind, unknown breed, breed not of `animal_kind`) · `404` flag off.

### `GET /api/search-alerts` — my active alerts (pet seeker)

```json
{ "alerts": [ { …as above… } ], "limit": 10 }
```

### `DELETE /api/search-alerts/{id}` — delete my alert (pet seeker)

`204`; `404` if it is not yours or does not exist.

### `POST /api/search-alerts/unsubscribe?token=…` — cancel from the email (no login)

`200 {"unsubscribed": true, "description": "Dogs: … within 60 miles of ZIP 20850"}`; idempotent.
`404` for an invalid token or an alert that was deleted. Works while the flag is off.

## Email links (frontend routes)

- Pet: `{FRONTEND_URL}/offspring/{offspring_id}`
- Change criteria / see all matches: `{FRONTEND_URL}/search-pets?view=offspring&radius=60&zip=20850&kind=dog&breed_id=12`
  (`zip`, `kind`, `breed_id` only when set)
- Cancel: `{FRONTEND_URL}/search-alerts/unsubscribe?token=…` — the page should POST the token to
  the unsubscribe endpoint (a GET that cancels would be triggered by mail link scanners).
