# British Auction RFQ System — FastAPI Backend

Production-grade FastAPI backend for an RFQ system with British Auction bidding,
backed by Supabase (PostgreSQL). It supports multiple bid options per supplier,
editable bids with immutable revision history, row-locked ranking, automatic
time extensions, and a strict forced-close cap.

## Tech stack

- FastAPI + Pydantic v2
- SQLAlchemy 2.0 (async) + asyncpg, direct PostgreSQL connection to Supabase
- JWT auth with PyJWT, bcrypt password hashing (passlib)
- Configuration from `.env` via pydantic-settings

## Project structure

```text
backend/
├── app/
│   ├── main.py              # FastAPI app, CORS, routers, /health
│   ├── config.py            # Settings from .env
│   ├── database.py          # Async engine, session, Base, get_db
│   ├── core/                # security.py (hash/JWT), deps.py (auth dependencies)
│   ├── models/              # Organization, User, RFQ, AuctionConfig, Bid, BidRevision, AuctionActivityLog
│   ├── schemas/             # Pydantic request/response models
│   ├── services/            # auth_service, rfq_service, auction_service (auction engine)
│   └── routers/             # auth, rfqs, bids
├── sql/schema.sql           # PostgreSQL DDL (enums, tables, constraints, indexes)
├── .env.example
├── requirements.txt
└── README.md
```

## Setup

### 1. Create the database schema

Run `sql/schema.sql` in the Supabase SQL Editor (or with `psql`) to create the
enums, tables, constraints, and indexes.

### 2. Install dependencies

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

### 3. Configure environment

Copy `.env.example` to `.env` and fill in real values. Never commit `.env`.

```env
DATABASE_URL="postgresql+asyncpg://postgres.<PROJECT-REF>:<URL-ENCODED-PASSWORD>@aws-0-<region>.pooler.supabase.com:5432/postgres"
JWT_SECRET_KEY="<long-random-secret>"
JWT_ALGORITHM="HS256"
ACCESS_TOKEN_EXPIRE_MINUTES=1440
CORS_ORIGINS="http://localhost:3000,http://localhost:5173"
```

Notes:

- Use the `postgresql+asyncpg://` prefix. URL-encode special characters in the password
  (for example `@` becomes `%40`).
- TLS is enabled by default for Supabase. Set `DATABASE_SSL_DISABLE=true` only for a
  local PostgreSQL without TLS.
- Keep `JWT_SECRET_KEY` long and random (for example `python -c "import secrets; print(secrets.token_hex(32))"`).

### 4. Run the API

```bash
cd backend
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- Health check: `GET http://127.0.0.1:8000/health` → `{"status":"ok","database":"ok"}`
- Swagger docs: `http://127.0.0.1:8000/docs`

## Authentication in Swagger

All endpoints except `/auth/register`, `/auth/login`, and `/auth/token` need a JWT.

1. Call `POST /api/v1/auth/login` (or `/api/v1/auth/token`) with your credentials.
2. Copy the `access_token` value from the response.
3. Click **Authorize** at the top of `/docs`, paste only the token into **Value**, and click **Authorize**.
4. Swagger now sends `Authorization: Bearer <token>` on every request.

With curl or Postman, send the same header yourself:
`Authorization: Bearer <access_token>`.

## API overview (base prefix `/api/v1`)

### Auth
| Method | Endpoint | Auth | Purpose |
| --- | --- | --- | --- |
| POST | `/auth/register` | Public | Register a BUYER or SUPPLIER with a new or existing organization |
| POST | `/auth/login` | Public | Login (JSON), returns JWT and user |
| POST | `/auth/token` | Public | Login (OAuth2 form: `username` = email, `password`) for form-based OAuth2 clients |
| GET | `/auth/me` | Any user | Current profile with organization |

### RFQs / Auctions
| Method | Endpoint | Auth | Purpose |
| --- | --- | --- | --- |
| POST | `/rfqs` | BUYER / ADMIN | Create RFQ and (if British Auction) its config |
| GET | `/rfqs` | Any user | Auction listing (`?status=`, `?is_british_auction=true`) |
| GET | `/rfqs/{rfq_id}` | Any user | Auction details: config, ranked active bids, activity logs (`?sort_by=price\|transit`) |
| POST | `/rfqs/{rfq_id}/activate` | Buyer owner | Move DRAFT/SCHEDULED auction to ACTIVE |
| POST | `/rfqs/{rfq_id}/close` | Buyer owner | Close active auction (`?force=true` forces FORCE_CLOSED) |
| GET | `/rfqs/{rfq_id}/activity-logs` | Any user | Paginated activity timeline (`?limit=50&offset=0`) |

### Bids
| Method | Endpoint | Auth | Purpose |
| --- | --- | --- | --- |
| POST | `/rfqs/{rfq_id}/bids` | SUPPLIER | Submit a new bid option (multiple options per supplier allowed) |
| GET | `/rfqs/{rfq_id}/bids` | Any user | Active bids with `L1, L2, ...` labels (`?sort_by=price\|transit`) |
| GET | `/rfqs/{rfq_id}/bids/mine` | SUPPLIER | Own bids, active and withdrawn |
| PUT | `/rfqs/{rfq_id}/bids/{bid_id}` | Supplier owner | Edit a bid; creates a new immutable revision |
| POST | `/rfqs/{rfq_id}/bids/{bid_id}/withdraw` | Supplier owner | Withdraw an active bid |
| GET | `/rfqs/{rfq_id}/bids/{bid_id}/revisions` | Any user | Immutable edit history (`version_number DESC`) |

## Core auction rules

- **Multiple bids:** one supplier can submit several distinct active bids per RFQ.
- **Ranking:** active bids are ordered by `total_amount ASC`, then earliest `updated_at`
  (L1 = lowest total). Ties are deterministic.
- **Editable bids:** each edit increments `current_version` and appends an immutable
  snapshot to `bid_revisions` with the previous values preserved.
- **Concurrency:** every bid write locks the `rfqs` row with `SELECT ... FOR UPDATE` in a
  single transaction, so rankings, summary columns, and extension decisions stay consistent.
- **Auto-extension:** inside the last X minutes before `current_bid_close_at`, activity
  can extend the close time by Y minutes:
  - `BID_RECEIVED`: any new bid or bid edit.
  - `ANY_RANK_CHANGE`: any change in the active bid order.
  - `L1_RANK_CHANGE`: only when the L1 bid changes.
  - `max_extensions` caps the total extensions when set.
- **Forced close cap:** `new_close_at = min(current_bid_close_at + Y, forced_close_at)`.
  No extension ever goes past `forced_close_at`.
- **Audit trail:** submissions, edits, withdrawals, extensions, and auction status changes
  are logged in `auction_activity_logs`.
- **Money:** stored as `NUMERIC(14, 2)` and returned as 2-decimal strings. Never floats.
- **Time:** all timestamps are UTC (`TIMESTAMPTZ`).

## Manual schema/data notes

- Email addresses are stored lowercase. Duplicate registration returns `409`.
- `ADMIN` users cannot self-register.
- Only the buyer organization that owns an RFQ can activate or close it.
- Only the supplier organization that owns a bid can edit or withdraw it.
