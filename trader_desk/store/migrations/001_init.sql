-- 001: Phase 0 store and the M1 tables (spec 2). This file and the ones after
-- it are the source for table shapes; spec 2 points here.
-- Every table carries ingested_at and ingest_run_id.

CREATE TABLE IF NOT EXISTS series (
    series_key       VARCHAR PRIMARY KEY,
    source           VARCHAR NOT NULL,          -- fred, manual, derived
    source_id        VARCHAR,
    title            VARCHAR,
    units            VARCHAR,
    frequency        VARCHAR NOT NULL,          -- d, w, m, q
    seasonal_adj     VARCHAR,
    module           VARCHAR,
    history_start    DATE,
    stale_after_days INTEGER,
    notes            VARCHAR,
    last_updated     TIMESTAMP,                 -- FRED metadata
    observation_end  DATE,                      -- FRED metadata
    ingested_at      TIMESTAMP DEFAULT current_timestamp,
    ingest_run_id    VARCHAR
);

-- Point-in-time observations (design 4.2). A revision closes the old row's
-- realtime_end and opens a new row; nothing is overwritten.
CREATE TABLE IF NOT EXISTS observations (
    series_key     VARCHAR NOT NULL,
    obs_date       DATE NOT NULL,
    value          DOUBLE,
    realtime_start DATE NOT NULL,
    realtime_end   DATE NOT NULL DEFAULT DATE '9999-12-31',
    entered_by     VARCHAR NOT NULL,            -- fred, alfred, manual:<name>
    ingested_at    TIMESTAMP DEFAULT current_timestamp,
    ingest_run_id  VARCHAR,
    PRIMARY KEY (series_key, obs_date, realtime_start)
);
CREATE INDEX IF NOT EXISTS observations_latest ON observations (series_key, realtime_end);

CREATE TABLE IF NOT EXISTS ingest_runs (
    ingest_run_id VARCHAR PRIMARY KEY,
    job           VARCHAR NOT NULL,
    started_at    TIMESTAMP NOT NULL,
    finished_at   TIMESTAMP,
    status        VARCHAR,                      -- ok, partial, failed, running
    rows_new      INTEGER DEFAULT 0,
    rows_revised  INTEGER DEFAULT 0,
    errors        JSON,
    ingested_at   TIMESTAMP DEFAULT current_timestamp
);

CREATE TABLE IF NOT EXISTS data_checks (
    check_id      VARCHAR PRIMARY KEY,
    run_id        VARCHAR NOT NULL,
    check_name    VARCHAR NOT NULL,
    series_key    VARCHAR,
    severity      VARCHAR NOT NULL,             -- info, warn, fail
    message       VARCHAR,
    checked_at    TIMESTAMP DEFAULT current_timestamp,
    ingested_at   TIMESTAMP DEFAULT current_timestamp,
    ingest_run_id VARCHAR
);

-- The common verdict record every engine writes.
CREATE TABLE IF NOT EXISTS verdicts (
    verdict_id    VARCHAR PRIMARY KEY,
    module        VARCHAR NOT NULL,
    as_of         DATE NOT NULL,
    run_kind      VARCHAR NOT NULL,             -- monthly, weekly_check, seed, backtest
    run_month     DATE,
    superseded_by VARCHAR,
    variant       VARCHAR,
    headline      VARCHAR,
    label         JSON,
    confidence    JSON,
    provisional   BOOLEAN,
    evidence      JSON,
    note          VARCHAR,
    config_hash   VARCHAR,
    created_at    TIMESTAMP DEFAULT current_timestamp,
    ingested_at   TIMESTAMP DEFAULT current_timestamp,
    ingest_run_id VARCHAR
);

CREATE TABLE IF NOT EXISTS m1_state (
    run_month       DATE NOT NULL,
    as_of           DATE NOT NULL,
    variant         VARCHAR NOT NULL,
    verdict_id      VARCHAR NOT NULL,
    superseded      BOOLEAN NOT NULL DEFAULT false,
    raw_phase       VARCHAR NOT NULL,
    candidate_phase VARCHAR,
    candidate_count INTEGER NOT NULL DEFAULT 0,
    confirmed_phase VARCHAR NOT NULL,
    confirmed_since DATE NOT NULL,
    regime          VARCHAR,
    regime_since    DATE,
    run_kind        VARCHAR NOT NULL,
    ingested_at     TIMESTAMP DEFAULT current_timestamp,
    ingest_run_id   VARCHAR
);

CREATE TABLE IF NOT EXISTS alerts (
    alert_id         VARCHAR PRIMARY KEY,
    rule_id          VARCHAR NOT NULL,
    run_month        DATE NOT NULL,
    verdict_id       VARCHAR,
    fired_at         TIMESTAMP NOT NULL,
    as_of            DATE NOT NULL,
    "before"         JSON,
    "after"          JSON,
    message          VARCHAR,
    m5_impact        VARCHAR,
    delivered_via    VARCHAR,
    delivered_at     TIMESTAMP,
    acknowledged_at  TIMESTAMP,
    retracted_at     TIMESTAMP,
    retracted_reason VARCHAR,
    ingested_at      TIMESTAMP DEFAULT current_timestamp,
    ingest_run_id    VARCHAR
);

-- Jobs-report dates for monthly runs (design 7): the first PAYEMS vintage that
-- holds the prior month, or the first Friday as a fallback.
CREATE TABLE IF NOT EXISTS m1_run_calendar (
    month         DATE PRIMARY KEY,
    as_of         DATE NOT NULL,
    source        VARCHAR NOT NULL,             -- payems_vintage, fallback
    ingested_at   TIMESTAMP DEFAULT current_timestamp,
    ingest_run_id VARCHAR
);

-- Shared foundation tables: columns fixed now, filled by later phases.
CREATE TABLE IF NOT EXISTS universe (
    ticker        VARCHAR NOT NULL,
    cik           VARCHAR,
    name          VARCHAR,
    gics_sector   VARCHAR,
    gics_industry VARCHAR,
    added_date    DATE,
    removed_date  DATE,
    source        VARCHAR,
    as_of         DATE,
    ingested_at   TIMESTAMP DEFAULT current_timestamp,
    ingest_run_id VARCHAR
);

CREATE TABLE IF NOT EXISTS prices_daily (
    ticker        VARCHAR NOT NULL,
    date          DATE NOT NULL,
    close         DOUBLE,
    adj_close     DOUBLE,
    volume        BIGINT,
    source        VARCHAR,
    ingested_at   TIMESTAMP DEFAULT current_timestamp,
    ingest_run_id VARCHAR
);

CREATE TABLE IF NOT EXISTS fundamentals_facts (
    cik           VARCHAR NOT NULL,
    tag           VARCHAR NOT NULL,
    unit          VARCHAR,
    period_start  DATE,
    period_end    DATE,
    fiscal_period VARCHAR,
    form          VARCHAR,
    filed_date    DATE,
    value         DOUBLE,
    accession     VARCHAR,
    ingested_at   TIMESTAMP DEFAULT current_timestamp,
    ingest_run_id VARCHAR
);
