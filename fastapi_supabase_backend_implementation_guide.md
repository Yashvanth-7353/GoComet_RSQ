# British Auction in RFQ System — FastAPI + Supabase Backend Implementation Guide

> **Instructions for the Coding Agent:**
> Follow this guide step-by-step to build a clean, maintainable, production-ready FastAPI backend connected to Supabase (PostgreSQL). Prioritize simplicity and core functionality first. Do **not** over-engineer with unnecessary abstractions, message queues, or microservices. Build and verify each phase in order.

---

## 1. Tech Stack & Core Principles

### Tech Stack
- **Framework:** FastAPI (Python 3.11+)
- **Database:** Supabase (managed PostgreSQL)
- **Database Driver:** `asyncpg` + `SQLAlchemy 2.0` (async) — connects directly to Supabase's PostgreSQL connection string (`DATABASE_URL`).
  - *Why direct PostgreSQL connection instead of only the Supabase JS/REST client?* We need **real ACID transactions** with `SELECT ... FOR UPDATE` row-level locking during last-second bidding wars.
- **Validation & Schemas:** Pydantic v2
- **Authentication:** Simple JWT (`python-jose` or `PyJWT`) + `passlib[bcrypt]` (can use Supabase Auth later if desired, but keep a clean `users` table + JWT auth dependency first for simplicity).
- **Config Management:** `pydantic-settings` (`.env` file)

### Coding Principles
1. **Layered Architecture (Keep it simple):**
   - `routers/` — HTTP request/response handling only (no SQL or business logic here).
   - `services/` — All business logic, auction extension rules, transactions, and ranking calculations.
   - `models/` — SQLAlchemy ORM models matching `database_design.md`.
   - `schemas/` — Pydantic request & response DTOs.
2. **UTC Everywhere:** All timestamps are timezone-aware (`TIMESTAMPTZ` / `datetime.now(timezone.utc)`).
3. **Exact Money Math:** Use Python `Decimal` (never `float`) for all charges and totals.
4. **Single Transaction for Bids:** Creating or editing a bid **must** lock the `rfqs` row (`FOR UPDATE`), compute rank changes, evaluate extensions, write `bid_revisions`, and log to `auction_activity_logs` inside **one** atomic DB transaction.
5. **Explicit Error Handling:** Use clear HTTP status codes (`400`, `401`, `403`, `404`, `409`) with descriptive JSON messages.

---

## 2. Project Directory Structure

```text
backend/
├── app/
│   ├── __init__.py
│   ├── main.py                  # FastAPI app init, CORS, router registration, /health
│   ├── config.py                # Settings via pydantic-settings (.env)
│   ├── database.py              # Async SQLAlchemy engine & get_db session dependency
│   ├── models/
│   │   ├── __init__.py
│   │   ├── user.py              # Organization, User
│   │   ├── rfq.py               # RFQ, AuctionConfig
│   │   ├── bid.py               # Bid, BidRevision
│   │   └── activity_log.py      # AuctionActivityLog
│   ├── schemas/
│   │   ├── __init__.py
│   │   ├── auth.py              # Register, Login, Token, UserOut
│   │   ├── rfq.py               # RFQCreate, RFQListOut, RFQDetailOut, AuctionConfigOut
│   │   ├── bid.py               # BidCreate, BidUpdate, BidOut, BidRevisionOut
│   │   └── activity_log.py      # ActivityLogOut
│   ├── core/
│   │   ├── __init__.py
│   │   ├── security.py          # Password hashing & JWT create/verify
│   │   └── deps.py              # get_current_user, require_buyer, require_supplier
│   ├── services/
│   │   ├── __init__.py
│   │   ├── auth_service.py      # Register/login logic
│   │   ├── rfq_service.py       # Create RFQ, list RFQs, get details, auto-close helper
│   │   └── auction_service.py   # CORE: submit bid, edit bid, withdraw, rank & extend logic
│   └── routers/
│       ├── __init__.py
│       ├── auth.py              # /api/v1/auth/*
│       ├── rfqs.py              # /api/v1/rfqs/*
│       └── bids.py              # /api/v1/rfqs/{rfq_id}/bids/*
├── .env.example
├── requirements.txt
└── README.md
```

---

## 3. Environment & Dependencies

### `requirements.txt`
```text
fastapi>=0.115.0
uvicorn[standard]>=0.30.0
sqlalchemy[asyncio]>=2.0.35
asyncpg>=0.29.0
pydantic>=2.9.0
pydantic-settings>=2.5.0
pyjwt>=2.9.0
passlib[bcrypt]>=1.7.4
python-dotenv>=1.0.1
```

### `.env.example`
```env
APP_NAME="British Auction RFQ API"
ENVIRONMENT="development"

# Supabase PostgreSQL connection string (use Transaction or Direct pooler URL)
# Note: Use postgresql+asyncpg:// prefix
DATABASE_URL="postgresql+asyncpg://postgres:<PASSWORD>@db.<PROJECT-REF>.supabase.co:5432/postgres"

# JWT Settings
JWT_SECRET_KEY="change-this-to-a-long-random-secret"
JWT_ALGORITHM="HS256"
ACCESS_TOKEN_EXPIRE_MINUTES=1440

# CORS (Frontend URL)
CORS_ORIGINS="http://localhost:3000,http://localhost:5173"
```

---

## 4. Database Setup (Supabase)

1. Run the complete SQL DDL from `database_design.md` in the **Supabase SQL Editor** to create:
   - Enums: `user_role`, `auction_status`, `extension_trigger_type`, `bid_status`, `activity_event_type`
   - Tables: `organizations`, `users`, `rfqs`, `auction_configs`, `bids`, `bid_revisions`, `auction_activity_logs`
   - All `CHECK` constraints, `GENERATED ALWAYS AS ... STORED` columns, and indexes.
2. In `app/database.py`, configure the async SQLAlchemy engine:
   - Set `pool_pre_ping=True` (important for Supabase idle connections).
   - Provide `async def get_db() -> AsyncGenerator[AsyncSession, None]:` dependency.
   - Note: On `Bid` and `BidRevision` ORM models, mark `total_amount` as computed/read-only (`Computed("freight_charges + origin_charges + destination_charges", persisted=True)`).

---

## 5. Complete API Specification

Base prefix: **`/api/v1`**

### 5.1 Health Check
| Method | Endpoint | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Public | Returns `{"status": "ok"}` and verifies DB connectivity. |

### 5.2 Authentication & Organizations (`/api/v1/auth`)
| Method | Endpoint | Auth | Description |
| :--- | :--- | :--- | :--- |
| `POST` | `/auth/register` | Public | Creates a new organization (if `organization_name` is provided) and user (`BUYER` or `SUPPLIER`). Returns user + JWT. |
| `POST` | `/auth/login` | Public | Authenticates via email & password. Returns `access_token` and user info. |
| `GET` | `/auth/me` | Authenticated | Returns the logged-in user's profile, role, and organization details. |

### 5.3 RFQs / Auctions (`/api/v1/rfqs`)
| Method | Endpoint | Auth | Description |
| :--- | :--- | :--- | :--- |
| `POST` | `/rfqs` | `BUYER` / `ADMIN` | Creates an RFQ and (if `is_british_auction = true`) its `auction_configs` record. Logs `AUCTION_CREATED`. |
| `GET` | `/rfqs` | Authenticated | **Auction Listing Page.** Query params: `status` (optional), `is_british_auction` (default `true`). Returns list sorted by status priority & `current_bid_close_at ASC`. |
| `GET` | `/rfqs/{rfq_id}` | Authenticated | **Auction Details Page.** Returns RFQ info, `auction_configs`, all active bids ranked (`L1, L2, L3...`) with sort option (`?sort_by=price|transit`), and activity logs. |
| `POST` | `/rfqs/{rfq_id}/activate` | `BUYER` (owner) | Manually moves an RFQ from `DRAFT`/`SCHEDULED` to `ACTIVE`. Logs `AUCTION_STARTED`. |
| `POST` | `/rfqs/{rfq_id}/close` | `BUYER` (owner) | Manually closes an active RFQ (`CLOSED` or `FORCE_CLOSED`). Logs event. |
| `GET` | `/rfqs/{rfq_id}/activity-logs` | Authenticated | Paginated timeline of bid submissions, edits, withdrawals, and time extensions (`?limit=50&offset=0`). |

### 5.4 Bids & Revisions (`/api/v1/rfqs/{rfq_id}/bids`)
| Method | Endpoint | Auth | Description |
| :--- | :--- | :--- | :--- |
| `POST` | `/rfqs/{rfq_id}/bids` | `SUPPLIER` | **Submit a new bid option** (suppliers can submit multiple distinct bids per RFQ, e.g., Economy 7-day vs. Express 2-day). Runs full ranking + extension engine inside a DB transaction. |
| `GET` | `/rfqs/{rfq_id}/bids` | Authenticated | List all active bids for the RFQ with live rank labels (`L1, L2, L3...`). Query param: `sort_by=price` (default) or `transit`. |
| `GET` | `/rfqs/{rfq_id}/bids/mine` | `SUPPLIER` | Returns only the logged-in supplier's bids (active & withdrawn) on this RFQ. |
| `PUT` | `/rfqs/{rfq_id}/bids/{bid_id}` | `SUPPLIER` (owner) | **Edit an existing bid.** Updates live row, increments `current_version`, appends a snapshot to `bid_revisions`, recalculates rankings, and evaluates auction extension triggers. |
| `POST` | `/rfqs/{rfq_id}/bids/{bid_id}/withdraw` | `SUPPLIER` (owner) | Marks a bid option as `WITHDRAWN`, updates `rfqs` summary (`current_lowest_bid_amt`, `total_bids_count`), and logs `BID_WITHDRAWN`. |
| `GET` | `/rfqs/{rfq_id}/bids/{bid_id}/revisions` | Authenticated | Returns the immutable edit history (`version_number DESC`) for a specific bid. |

---

## 6. Key Request / Response Schemas (Pydantic v2)

### `POST /api/v1/rfqs` (Request)
```json
{
  "reference_id": "RFQ-2026-0042",
  "title": "Mumbai to Bengaluru FTL Shipment",
  "is_british_auction": true,
  "bid_start_at": "2026-12-23T10:00:00Z",
  "initial_bid_close_at": "2026-12-23T12:00:00Z",
  "forced_close_at": "2026-12-23T13:00:00Z",
  "pickup_service_date": "2026-12-28",
  "currency": "INR",
  "config": {
    "trigger_window_minutes": 10,
    "extension_duration_mins": 5,
    "trigger_type": "L1_RANK_CHANGE",
    "max_extensions": 6
  }
}
```
**Validation:**
- `bid_start_at < initial_bid_close_at`
- `forced_close_at > initial_bid_close_at`
- If `is_british_auction = true`, `config` is required.

### `POST /api/v1/rfqs/{rfq_id}/bids` (Request)
```json
{
  "option_label": "Economy 7-Day",
  "carrier_name": "BlueDart Surface",
  "freight_charges": "45000.00",
  "origin_charges": "3500.00",
  "destination_charges": "2500.00",
  "transit_time_days": 7,
  "quote_valid_until": "2027-01-15",
  "change_reason": "Initial economy quote"
}
```

### `PUT /api/v1/rfqs/{rfq_id}/bids/{bid_id}` (Request)
Same fields as `POST` (all optional or full replace), plus optional `change_reason` (e.g., `"Lowered freight charges to compete for L1"`).

### `BidOut` (Response Item in Ranked Leaderboard)
```json
{
  "id": "uuid",
  "rank_label": "L1",
  "rank": 1,
  "supplier_org_id": "uuid",
  "supplier_name": "FastTrack Logistics",
  "option_label": "Economy 7-Day",
  "status": "ACTIVE",
  "current_version": 2,
  "carrier_name": "BlueDart Surface",
  "freight_charges": "42000.00",
  "origin_charges": "3500.00",
  "destination_charges": "2500.00",
  "total_amount": "48000.00",
  "transit_time_days": 7,
  "quote_valid_until": "2027-01-15",
  "submitted_at": "2026-12-23T11:20:00Z",
  "updated_at": "2026-12-23T11:55:12Z"
}
```

---

## 7. Core Auction Engine Logic (`app/services/auction_service.py`)

This is the heart of the system. Implement a single clean helper function `_evaluate_and_extend_auction(...)` shared by both **submit bid** and **edit bid**.

### Step-by-Step Transaction Algorithm

1. **Lock the RFQ row:**
   ```python
   rfq = await db.scalar(
       select(RFQ).where(RFQ.id == rfq_id).with_for_update()
   )
   ```
   Raise `404` if not found.

2. **Lazy Auto-Close Check & Window Validation:**
   Let `now = datetime.now(timezone.utc)`.
   - If `rfq.status == ACTIVE` and `now >= rfq.forced_close_at`:
     - Update `rfq.status = FORCE_CLOSED`, log `AUCTION_FORCE_CLOSED`, commit, and raise `400 ("Auction has reached its forced close time")`.
   - If `rfq.status == ACTIVE` and `now >= rfq.current_bid_close_at`:
     - Update `rfq.status = CLOSED`, log `AUCTION_CLOSED`, commit, and raise `400 ("Auction is closed")`.
   - Reject with `400` if `rfq.status != ACTIVE` or `now < rfq.bid_start_at`.

3. **Snapshot Previous Active Ranking:**
   Query all `ACTIVE` bids for `rfq_id` ordered by `(total_amount ASC, updated_at ASC)`:
   ```python
   prev_order = [b.id for b in active_bids]
   prev_l1_id = prev_order[0] if prev_order else None
   ```

4. **Apply Write Operation:**
   - **On Create (`submit_bid`):**
     - Insert into `bids` with `current_version = 1`, `status = ACTIVE`.
     - `flush()` to get `bid.id` and DB-computed `total_amount`.
   - **On Edit (`update_bid`):**
     - Fetch `bid` by `bid_id`. Verify `bid.rfq_id == rfq_id`, `bid.status == ACTIVE`, and `bid.supplier_org_id == current_user.organization_id` (else `403`).
     - Update quote fields, increment `bid.current_version += 1`, set `last_updated_by = current_user.id`, `updated_at = now`.
     - `flush()`.

5. **Recompute New Ranking:**
   Re-query all `ACTIVE` bids ordered by `(total_amount ASC, updated_at ASC)`:
   ```python
   new_order = [b.id for b in updated_active_bids]
   new_l1_id = new_order[0] if new_order else None
   new_l1_bid = updated_active_bids[0] if updated_active_bids else None
   bid_rank = new_order.index(bid.id) + 1
   ```
   Compute flags:
   - `any_rank_changed = (new_order != prev_order)`
   - `l1_changed = (new_l1_id != prev_l1_id)`

6. **Insert Immutable `BidRevision`:**
   Create a `bid_revisions` row mirroring the current state of `bid` with `version_number = bid.current_version` and `rank_after_action = bid_rank`. `flush()` to get `revision.id`.

7. **Evaluate Extension Trigger (if `rfq.is_british_auction` and `config` exists):**
   Check if `now >= rfq.current_bid_close_at - timedelta(minutes=config.trigger_window_minutes)`.
   Check extension cap: `config.max_extensions is None or rfq.extension_count < config.max_extensions`.
   Determine `should_extend`:
   - `BID_RECEIVED` → `True`
   - `ANY_RANK_CHANGE` → `any_rank_changed`
   - `L1_RANK_CHANGE` → `l1_changed`

   If inside window, under cap, and `should_extend` is `True`:
   ```python
   previous_close = rfq.current_bid_close_at
   candidate_close = previous_close + timedelta(minutes=config.extension_duration_mins)
   new_close = min(candidate_close, rfq.forced_close_at)

   if new_close > previous_close:
       rfq.current_bid_close_at = new_close
       rfq.extension_count += 1
       # Insert TIME_EXTENDED into auction_activity_logs with explicit reason string
   ```

8. **Update Denormalized `rfqs` Summary & Log Bid Event:**
   - `rfq.current_lowest_bid_amt = new_l1_bid.total_amount if new_l1_bid else None`
   - `rfq.current_l1_supplier_id = new_l1_bid.supplier_org_id if new_l1_bid else None`
   - `rfq.total_bids_count = len(updated_active_bids)`
   - `rfq.total_revisions_count += 1`
   - Insert `BID_SUBMITTED` or `BID_UPDATED` row into `auction_activity_logs` linking `bid_id` and `bid_revision_id`.

9. **Commit** the transaction and return the updated bid + current rank + extension info (`extended: bool`, `new_close_at`).

---

## 8. Incremental Build Order (Follow Step-by-Step)

Build and test each phase before moving to the next:

- **Phase 1: Foundation**
  - Create project structure, `requirements.txt`, `config.py`, `database.py`, `main.py`.
  - Verify `GET /health` connects to Supabase PostgreSQL successfully.
- **Phase 2: Auth & Users**
  - Implement `Organization` & `User` models, `security.py`, `deps.py`, `auth_service.py`, `routers/auth.py`.
  - Verify register (1 Buyer, 2 Suppliers), login, and `GET /auth/me`.
- **Phase 3: RFQ Management**
  - Implement `RFQ`, `AuctionConfig`, and `AuctionActivityLog` models + `rfq_service.py` + `routers/rfqs.py`.
  - Verify creating an RFQ with British Auction config, listing RFQs, and activating an RFQ.
- **Phase 4: Multi-Bid Submission & Ranking**
  - Implement `Bid` & `BidRevision` models + `submit_bid` + `GET /bids` (sorted by price and transit time).
  - Verify a single supplier can submit **multiple bids** (e.g., 7-day Economy and 2-day Express) and see accurate `L1, L2, L3` rankings.
- **Phase 5: Bid Editing & Extension Engine**
  - Implement `update_bid`, `withdraw_bid`, `GET /revisions`, and `_evaluate_and_extend_auction`.
  - Test all 3 triggers (`BID_RECEIVED`, `ANY_RANK_CHANGE`, `L1_RANK_CHANGE`) inside the Trigger Window and confirm `current_bid_close_at` **never exceeds** `forced_close_at`.