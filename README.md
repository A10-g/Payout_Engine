# Playto Payout Engine

A Django + DRF payout service with a React + Tailwind merchant dashboard, integer-paise ledger accounting, idempotent payout creation, and background payout processing via Django-Q.

## What is built

- Merchant ledger with `BigIntegerField` paise amounts only
- Payout creation API at `POST /api/v1/payouts`
- Merchant-scoped idempotency keys with a 24 hour window
- Background payout processor with simulated settlement outcomes
- Retry loop for payouts stuck in `processing` for more than 30 seconds
- React + Tailwind dashboard served by Django
- Seed command with 3 merchants and credit history
- Tests for idempotency and concurrent payout creation

## Stack

- Backend: Django 5, Django REST Framework
- Queue: Django-Q2 with ORM broker
- Database: PostgreSQL preferred, SQLite fallback for quick local boot
- Frontend: React 18 + Tailwind via CDN, served from Django templates/static assets

## Quick start

### 1. Install dependencies

```bash
py -m pip install -r requirements.txt
```

### 2. Configure environment

Copy `.env.example` to `.env` and set PostgreSQL values.

### 3. Run migrations and seed data

```bash
py manage.py migrate
py manage.py seed_data
```

### 4. Start the web server

```bash
py manage.py runserver
```

### 5. Start the background worker

In a second terminal:

```bash
py manage.py qcluster
```

The seed command also ensures the retry schedule exists.

## API usage

### List merchants

```http
GET /api/v1/merchants
```

### Merchant dashboard

```http
GET /api/v1/dashboard?merchant_id=1
```

### Create payout

```http
POST /api/v1/payouts
Idempotency-Key: 2c76b572-1f67-4f3f-8cc6-74a6bb4939f7
X-Merchant-Id: 1
Content-Type: application/json

{
  "amount_paise": 6000,
  "bank_account_id": 1
}
```

Response shape:

```json
{
  "payout": {
    "id": 1,
    "reference": "...",
    "merchant_id": 1,
    "bank_account_id": 1,
    "amount_paise": 6000,
    "status": "pending",
    "failure_reason": "",
    "attempt_count": 0,
    "created_at": "...",
    "updated_at": "..."
  }
}
```

## Settlement simulation

Each processing attempt simulates bank behavior:

- 70% `completed`
- 20% `failed`
- 10% stays in `processing`

If a payout remains in `processing`, the scheduled retry task checks it every minute. Once the payout has exceeded its current backoff threshold, it is retried. Backoff is 30s, 60s, 120s. After 3 attempts it moves to `failed` and the held funds are returned atomically.

## PostgreSQL note

The overdraft-prevention lock uses `SELECT ... FOR UPDATE` on the merchant row. That is the intended production path and the concurrency test is written for PostgreSQL. SQLite is supported only as a local fallback so the project can boot easily.

## Tests

```bash
py manage.py test payouts
```

- Idempotency test runs on SQLite and PostgreSQL.
- Concurrency test is skipped on SQLite because row-level lock semantics are not equivalent.

## Docker Compose

Optional local stack:

```bash
docker compose up --build
```

This starts PostgreSQL, Django web, and a Django-Q worker.

## Files worth reading

- `payouts/models.py`
- `payouts/services.py`
- `payouts/tasks.py`
- `payouts/tests.py`
- `EXPLAINER.md`
