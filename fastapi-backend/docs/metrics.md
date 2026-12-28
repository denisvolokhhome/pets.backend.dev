# Prometheus metrics

`GET /metrics` on the API port (8000) returns the metrics in the Prometheus text format. It is meant
for production; nothing scrapes dev, where `METRICS_TOKEN` is unset and the endpoint answers 404.

## Access

The Cloudflare tunnel publishes every path of port 8000 at api.breedly.us, so the app itself guards
the endpoint. It answers **404** when any of these is true:

- `METRICS_TOKEN` is unset or empty;
- the `Authorization: Bearer <METRICS_TOKEN>` header is missing or wrong;
- the request carries `CF-Connecting-IP`, i.e. it came through Cloudflare (even with a valid token).

It is not in the OpenAPI schema.

## Turning it on in production

1. Generate a token (`openssl rand -hex 32`) and add `METRICS_TOKEN=...` to the server's `.env`.
2. Deploy, or recreate the backend container so it reads the new `.env`.
3. Check on the host:
   `curl -H "Authorization: Bearer $METRICS_TOKEN" http://127.0.0.1:8000/metrics`

`docker-compose.prod.yml` binds port 8000 to 127.0.0.1, so a Prometheus on another machine cannot
reach it without a further step on the server (a LAN port binding, or an agent on the host).

```yaml
scrape_configs:
  - job_name: breedly-backend
    metrics_path: /metrics
    authorization:
      type: Bearer
      credentials_file: /etc/prometheus/breedly_metrics_token
    static_configs:
      - targets: ["<host>:8000"]
```

## Metrics

| Name | Type | Labels |
|---|---|---|
| `breedly_http_requests_total` | counter | `method`, `route`, `status` |
| `breedly_http_request_duration_seconds` | histogram | `method`, `route` |
| `breedly_http_requests_in_progress` | gauge | none |
| `breedly_emails_total` | counter | `kind`, `result` |
| `breedly_signups_total` | counter | none |
| `breedly_support_requests_total` | counter | none |
| `breedly_messages_total` | counter | none |

- `route` is the route template, e.g. `/api/pets/{pet_id}`. `unmatched` covers unknown paths, the
  docs pages, and requests refused before routing (the billing rate limiter's 429).
- `status` is the exact code. An unhandled exception counts as `500`.
- `method` is `OTHER` for non-standard methods.
- The duration runs until the response is fully sent; background tasks after it are not included.
  Buckets: 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10 seconds.
- `/metrics`, `/health` and CORS preflight requests are not counted.
- `kind` is `verification`, `support` (both emails of a support request), `message` (new message
  notifications) or `other` (welcome, password reset, other notifications, search alerts).
- `result` is `success` (the SMTP server accepted the email) or `failure` (including SMTP not
  configured). Bounces after acceptance are not visible here.
- `breedly_messages_total` includes the first message of every support request. It counts
  inserts, so a message rolled back afterwards (rare) is still counted.

Labels never hold user ids, emails, IPs or query strings; keep it that way when adding metrics.

## Example queries

```promql
# p95 latency by route
histogram_quantile(0.95, sum by (le, route) (rate(breedly_http_request_duration_seconds_bucket[5m])))
# share of 5xx responses
sum(rate(breedly_http_requests_total{status=~"5.."}[5m])) / sum(rate(breedly_http_requests_total[5m]))
# failed emails in the last hour
sum by (kind) (increase(breedly_emails_total{result="failure"}[1h]))
```

## Several workers

Production runs 2 uvicorn workers. Each writes its numbers to files in `PROMETHEUS_MULTIPROC_DIR`,
and whichever worker gets the scrape adds them up. The directory must exist and be empty when the
container starts, so it is a tmpfs in `docker-compose.prod.yml`. If the variable is set and the
directory is missing, the app does not start. Without the variable a scrape sees one worker only.
Counters restart from 0 with the container; `rate()` and `increase()` handle that.
