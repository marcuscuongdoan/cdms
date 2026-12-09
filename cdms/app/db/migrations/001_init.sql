-- CDMS initial schema. Applied once by app/db/migrate.py (tracked in schema_migrations).

-- Latest known state of every product (one row per Vietful productId).
CREATE TABLE products_current (
    product_id     bigint      PRIMARY KEY,
    content_hash   text        NOT NULL CHECK (length(content_hash) = 64),
    data           jsonb       NOT NULL,            -- normalized ProductDto
    version        integer     NOT NULL CHECK (version >= 1),
    observed_at    timestamptz,                     -- newest source time seen (stale-event guard)
    first_seen_at  timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now()
);

-- The change log: ONLY new products and real modifications. This is the "Change Database".
CREATE TABLE product_changes (
    change_id        bigserial   PRIMARY KEY,
    product_id       bigint      NOT NULL,
    version          integer     NOT NULL CHECK (version >= 1),
    change_type      text        NOT NULL CHECK (change_type IN ('NEW', 'UPDATE')),
    content_hash     text        NOT NULL CHECK (length(content_hash) = 64),
    prev_hash        text,
    data             jsonb       NOT NULL,          -- full normalized snapshot after the change
    diff             jsonb,                         -- {field: {old, new}} for UPDATE
    source           text        NOT NULL CHECK (source IN ('polling', 'webhook', 'excel')),
    source_event_id  text,
    observed_at      timestamptz,
    captured_at      timestamptz NOT NULL DEFAULT now(),
    -- DB-level guarantees (defence in depth on top of the row lock in apply_change):
    CONSTRAINT uq_product_version UNIQUE (product_id, version),
    CONSTRAINT ck_new_is_v1 CHECK ((change_type = 'NEW') = (version = 1)),
    CONSTRAINT ck_new_has_no_prev CHECK ((change_type = 'NEW') = (prev_hash IS NULL)),
    CONSTRAINT ck_update_really_changes CHECK (prev_hash IS NULL OR prev_hash <> content_hash)
);
CREATE INDEX ix_product_changes_captured_at ON product_changes (captured_at);
CREATE INDEX ix_product_changes_source ON product_changes (source, captured_at);

-- Idempotency: every event (webhook eventId, Excel file:row) is processed at most once.
CREATE TABLE ingest_inbox (
    source       text        NOT NULL,
    event_id     text        NOT NULL,
    product_id   bigint,
    outcome      text,
    received_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source, event_id)
);

-- Polling progress (full scan per run; resumable after a crash).
CREATE TABLE sync_checkpoints (
    source        text        PRIMARY KEY,
    run_id        uuid        NOT NULL,
    status        text        NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
    last_page     integer     NOT NULL DEFAULT -1,   -- last fully committed PageIndex
    stats         jsonb       NOT NULL DEFAULT '{}',
    started_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    completed_at  timestamptz
);

-- Excel uploads (same file content is processed only once; resumable by row).
CREATE TABLE upload_jobs (
    job_id       uuid        PRIMARY KEY,
    file_sha256  text        NOT NULL UNIQUE CHECK (length(file_sha256) = 64),
    filename     text,
    stored_path  text        NOT NULL,
    status       text        NOT NULL CHECK (status IN ('pending', 'processing', 'completed', 'failed')),
    total_rows   integer,
    last_row     integer     NOT NULL DEFAULT 0,      -- last fully committed data row
    stats        jsonb       NOT NULL DEFAULT '{}',
    error        text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now()
);
