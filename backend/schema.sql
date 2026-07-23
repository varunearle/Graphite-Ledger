-- Graphite Ledger — Data Layer Schema
-- Postgres syntax; designed to be Snowflake-compatible (avoid Postgres-only
-- types like JSONB in favor of VARIANT-friendly TEXT/JSON where it matters).

CREATE TABLE entitlement_catalog (
    entitlement_id       VARCHAR(32)   PRIMARY KEY,
    category             VARCHAR(16)   NOT NULL,   -- 'credit' | 'lounge' | 'protection'
    name                 VARCHAR(128)  NOT NULL,
    description          VARCHAR(256),
    dollar_value         NUMERIC(10,2) NOT NULL,
    frequency            VARCHAR(16)   NOT NULL,   -- 'monthly' | 'annual' | 'per_visit' | 'per_incident'
    merchant_match       VARCHAR(64),
    trigger_event        VARCHAR(64),
    max_uses_per_period  INTEGER       DEFAULT 1
);

CREATE TABLE card_members (
    member_id        VARCHAR(16)  PRIMARY KEY,
    name             VARCHAR(128) NOT NULL,
    persona          VARCHAR(32),
    card_anniversary DATE,
    tenure_months    INTEGER
);

CREATE TABLE transactions (
    txn_id      VARCHAR(24)   PRIMARY KEY,
    member_id   VARCHAR(16)   NOT NULL REFERENCES card_members(member_id),
    txn_date    DATE          NOT NULL,
    merchant    VARCHAR(128)  NOT NULL,
    category    VARCHAR(32)   NOT NULL,   -- maps to entitlement_catalog.merchant_match / trigger_event
    amount      NUMERIC(10,2) NOT NULL
);

CREATE INDEX idx_transactions_member_date ON transactions(member_id, txn_date);
CREATE INDEX idx_transactions_category ON transactions(category);

-- Computed/materialized output of the entitlement + valuation engines.
-- In production this is refreshed per billing cycle (batch) plus updated
-- incrementally as the nudge engine processes the live transaction stream.
CREATE TABLE entitlement_status (
    id                BIGSERIAL     PRIMARY KEY,
    member_id         VARCHAR(16)   NOT NULL REFERENCES card_members(member_id),
    entitlement_id    VARCHAR(32)   NOT NULL REFERENCES entitlement_catalog(entitlement_id),
    period_label      VARCHAR(8)    NOT NULL,   -- '2026-03' or '2026'
    status            VARCHAR(16)   NOT NULL,   -- 'used' | 'unclaimed' | 'armed_unused'
    dollar_value      NUMERIC(10,2) NOT NULL,
    use_count         INTEGER       DEFAULT 0,
    linked_txn_id     VARCHAR(24),
    computed_at       TIMESTAMP     DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (member_id, entitlement_id, period_label)
);

CREATE TABLE nudge_log (
    id            BIGSERIAL     PRIMARY KEY,
    member_id     VARCHAR(16)   NOT NULL REFERENCES card_members(member_id),
    txn_id        VARCHAR(24)   NOT NULL,
    entitlement_id VARCHAR(32),
    headline      VARCHAR(256),
    body          VARCHAR(512),
    dollar_value  NUMERIC(10,2),
    urgency       VARCHAR(8),
    fired_at      TIMESTAMP     DEFAULT CURRENT_TIMESTAMP,
    dismissed     BOOLEAN       DEFAULT FALSE,
    acted_on      BOOLEAN       DEFAULT FALSE
);

-- Stakeholder-facing rollup view — the "benefit-program ROI" report
CREATE VIEW portfolio_rollup AS
SELECT
    COUNT(DISTINCT member_id)                                          AS member_count,
    SUM(CASE WHEN status = 'unclaimed' THEN dollar_value ELSE 0 END)   AS total_unclaimed_value,
    SUM(CASE WHEN status = 'used' THEN dollar_value ELSE 0 END)        AS total_used_value,
    SUM(CASE WHEN status = 'armed_unused' THEN dollar_value ELSE 0 END) AS total_armed_protection_value
FROM entitlement_status;
