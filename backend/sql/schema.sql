-- Enable UUID generation
CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- ==========================================
-- 1. ENUMS
-- ==========================================

CREATE TYPE user_role AS ENUM ('BUYER', 'SUPPLIER', 'ADMIN');

CREATE TYPE auction_status AS ENUM (
    'DRAFT',
    'SCHEDULED',
    'ACTIVE',
    'CLOSED',
    'FORCE_CLOSED',
    'CANCELLED'
);

CREATE TYPE extension_trigger_type AS ENUM (
    'BID_RECEIVED',       -- Any new bid or bid edit in last X minutes
    'ANY_RANK_CHANGE',    -- Any ranking change in last X minutes
    'L1_RANK_CHANGE'      -- Lowest bidder (L1) rank change in last X minutes
);

CREATE TYPE bid_status AS ENUM (
    'ACTIVE',
    'WITHDRAWN'
);

CREATE TYPE activity_event_type AS ENUM (
    'AUCTION_CREATED',
    'AUCTION_STARTED',
    'BID_SUBMITTED',
    'BID_UPDATED',
    'BID_WITHDRAWN',
    'TIME_EXTENDED',
    'AUCTION_CLOSED',
    'AUCTION_FORCE_CLOSED'
);

-- ==========================================
-- 2. ORGANIZATIONS & USERS
-- ==========================================

CREATE TABLE organizations (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            VARCHAR(255) NOT NULL,
    org_type        VARCHAR(20) NOT NULL CHECK (org_type IN ('BUYER', 'SUPPLIER')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE users (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
    full_name       VARCHAR(150) NOT NULL,
    email           VARCHAR(255) NOT NULL UNIQUE,
    password_hash   TEXT NOT NULL,
    role            user_role NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ==========================================
-- 3. RFQs (Core Auction Entity)
-- ==========================================

CREATE TABLE rfqs (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    reference_id            VARCHAR(64) NOT NULL UNIQUE,  -- e.g., 'RFQ-2026-0042'
    title                   VARCHAR(255) NOT NULL,
    buyer_org_id            UUID NOT NULL REFERENCES organizations(id),
    created_by              UUID NOT NULL REFERENCES users(id),

    is_british_auction      BOOLEAN NOT NULL DEFAULT TRUE,
    status                  auction_status NOT NULL DEFAULT 'DRAFT',

    -- Schedule & Extension Boundaries (UTC)
    bid_start_at            TIMESTAMPTZ NOT NULL,
    initial_bid_close_at    TIMESTAMPTZ NOT NULL,
    current_bid_close_at    TIMESTAMPTZ NOT NULL,
    forced_close_at         TIMESTAMPTZ NOT NULL,
    pickup_service_date     DATE NOT NULL,

    -- Currency & Denormalized Listing Summary
    currency                CHAR(3) NOT NULL DEFAULT 'INR',
    current_lowest_bid_amt  NUMERIC(14, 2),
    current_l1_supplier_id  UUID REFERENCES organizations(id),
    total_bids_count        INT NOT NULL DEFAULT 0,
    total_revisions_count   INT NOT NULL DEFAULT 0,
    extension_count         INT NOT NULL DEFAULT 0,

    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- Validation Rules
    CONSTRAINT chk_start_before_close
        CHECK (bid_start_at < initial_bid_close_at),
    CONSTRAINT chk_forced_after_initial_close
        CHECK (forced_close_at > initial_bid_close_at),
    CONSTRAINT chk_current_close_within_forced
        CHECK (current_bid_close_at >= initial_bid_close_at
               AND current_bid_close_at <= forced_close_at),
    CONSTRAINT chk_non_negative_counts
        CHECK (total_bids_count >= 0 AND total_revisions_count >= 0 AND extension_count >= 0)
);

-- ==========================================
-- 4. BRITISH AUCTION CONFIGURATION (1:1 with RFQ)
-- ==========================================

CREATE TABLE auction_configs (
    rfq_id                  UUID PRIMARY KEY REFERENCES rfqs(id) ON DELETE CASCADE,
    trigger_window_minutes  INT NOT NULL CHECK (trigger_window_minutes > 0),   -- X minutes
    extension_duration_mins INT NOT NULL CHECK (extension_duration_mins > 0),  -- Y minutes
    trigger_type            extension_trigger_type NOT NULL,
    max_extensions          INT CHECK (max_extensions IS NULL OR max_extensions > 0),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ==========================================
-- 5. BIDS (Live State — Multiple Allowed per Supplier per RFQ)
-- ==========================================

CREATE TABLE bids (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    rfq_id                  UUID NOT NULL REFERENCES rfqs(id) ON DELETE CASCADE,
    supplier_org_id         UUID NOT NULL REFERENCES organizations(id),
    created_by              UUID NOT NULL REFERENCES users(id),
    last_updated_by         UUID NOT NULL REFERENCES users(id),

    option_label            VARCHAR(100),
    status                  bid_status NOT NULL DEFAULT 'ACTIVE',
    current_version         INT NOT NULL DEFAULT 1 CHECK (current_version >= 1),

    -- Quote / Charge Breakdown
    carrier_name            VARCHAR(255) NOT NULL,
    freight_charges         NUMERIC(14, 2) NOT NULL CHECK (freight_charges >= 0),
    origin_charges          NUMERIC(14, 2) NOT NULL CHECK (origin_charges >= 0),
    destination_charges     NUMERIC(14, 2) NOT NULL CHECK (destination_charges >= 0),

    -- Automatically computed & stored total
    total_amount            NUMERIC(14, 2) GENERATED ALWAYS AS (
                                freight_charges + origin_charges + destination_charges
                            ) STORED,

    transit_time_days       INT NOT NULL CHECK (transit_time_days > 0),
    quote_valid_until       DATE NOT NULL,

    submitted_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ==========================================
-- 6. BID REVISIONS (Immutable Edit & Submission History)
-- ==========================================

CREATE TABLE bid_revisions (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    bid_id                  UUID NOT NULL REFERENCES bids(id) ON DELETE CASCADE,
    version_number          INT NOT NULL CHECK (version_number >= 1),
    edited_by               UUID NOT NULL REFERENCES users(id),

    option_label            VARCHAR(100),
    carrier_name            VARCHAR(255) NOT NULL,
    freight_charges         NUMERIC(14, 2) NOT NULL CHECK (freight_charges >= 0),
    origin_charges          NUMERIC(14, 2) NOT NULL CHECK (origin_charges >= 0),
    destination_charges     NUMERIC(14, 2) NOT NULL CHECK (destination_charges >= 0),
    total_amount            NUMERIC(14, 2) GENERATED ALWAYS AS (
                                freight_charges + origin_charges + destination_charges
                            ) STORED,
    transit_time_days       INT NOT NULL CHECK (transit_time_days > 0),
    quote_valid_until       DATE NOT NULL,

    rank_after_action       INT CHECK (rank_after_action > 0),
    change_reason           TEXT,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT uq_bid_version UNIQUE (bid_id, version_number)
);

-- ==========================================
-- 7. ACTIVITY & EXTENSION LOG (Unified Audit Trail)
-- ==========================================

CREATE TABLE auction_activity_logs (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    rfq_id              UUID NOT NULL REFERENCES rfqs(id) ON DELETE CASCADE,
    event_type          activity_event_type NOT NULL,
    actor_user_id       UUID REFERENCES users(id),
    bid_id              UUID REFERENCES bids(id) ON DELETE SET NULL,
    bid_revision_id     UUID REFERENCES bid_revisions(id) ON DELETE SET NULL,

    trigger_type        extension_trigger_type,
    previous_close_at   TIMESTAMPTZ,
    new_close_at        TIMESTAMPTZ,

    description         TEXT NOT NULL,
    metadata            JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT chk_extension_timestamps
        CHECK (
            event_type <> 'TIME_EXTENDED'
            OR (previous_close_at IS NOT NULL AND new_close_at IS NOT NULL AND new_close_at > previous_close_at)
        )
);

-- ==========================================
-- 8. INDEXES
-- ==========================================

CREATE INDEX idx_rfqs_listing
    ON rfqs (is_british_auction, status, current_bid_close_at ASC);

CREATE INDEX idx_bids_rfq_active_price
    ON bids (rfq_id, total_amount ASC, updated_at ASC)
    WHERE status = 'ACTIVE';

CREATE INDEX idx_bids_rfq_active_transit
    ON bids (rfq_id, transit_time_days ASC, total_amount ASC)
    WHERE status = 'ACTIVE';

CREATE INDEX idx_bids_rfq_supplier
    ON bids (rfq_id, supplier_org_id, status, updated_at DESC);

CREATE INDEX idx_bid_revisions_bid_version
    ON bid_revisions (bid_id, version_number DESC);

CREATE INDEX idx_activity_logs_rfq_time
    ON auction_activity_logs (rfq_id, created_at DESC);
