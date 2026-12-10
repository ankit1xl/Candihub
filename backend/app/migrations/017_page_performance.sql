-- featureos:page-performance@1.2.0
-- Page performance: how fast every page of the app opens, measured in the browser of every signed-in company member
-- and shown to the super admin only.
--
-- * perf_loads: one row per page open, stored with the company the person works for. Row-level security keeps a
--   company's members to their own rows (they only ever write them); the super admin's console reads every
--   company's rows (app_scope() = 'platform'), which is the point of the console. Nothing in it is hiring data:
--   a route pattern (/candidates/:id, never an id), timings, the API calls' method, path pattern and status, the
--   database commands as table.command (never a value), a browser family and device class, and a per-day hash of
--   the person (never the account itself).
-- * perf_pages / perf_company_settings: the super admin's per-page and per-company choices (names, page types,
--   monitoring on/off, threshold overrides, whether a company's developers are emailed).
-- * perf_incidents / perf_alerts / perf_monitor_state: the minute check's incidents, the e-mails it sent or held
--   back, and its per company x page counters.
-- * perf_restarts: when the API process started, drawn on the charts (a failure at a restart is not a fault).

CREATE TABLE perf_loads (
    id            BIGSERIAL PRIMARY KEY,
    company_id    BIGINT NOT NULL DEFAULT app_company_id() REFERENCES companies(id) ON DELETE CASCADE,
    at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    route         TEXT NOT NULL CHECK (route ~ '^/[a-z0-9/:_-]{0,120}$'),
    kind          TEXT NOT NULL CHECK (kind IN ('full', 'spa')),
    duration_ms   INTEGER NOT NULL CHECK (duration_ms BETWEEN 0 AND 120000),
    ttfb_ms       INTEGER CHECK (ttfb_ms BETWEEN 0 AND 120000),
    fcp_ms        INTEGER CHECK (fcp_ms BETWEEN 0 AND 120000),
    lcp_ms        INTEGER CHECK (lcp_ms BETWEEN 0 AND 120000),
    cls           REAL CHECK (cls BETWEEN 0 AND 100),
    inp_ms        INTEGER CHECK (inp_ms BETWEEN 0 AND 120000),
    api_calls     INTEGER NOT NULL DEFAULT 0 CHECK (api_calls BETWEEN 0 AND 1000),
    api_failed    INTEGER NOT NULL DEFAULT 0 CHECK (api_failed BETWEEN 0 AND 1000),
    api_wall_ms   INTEGER NOT NULL DEFAULT 0 CHECK (api_wall_ms BETWEEN 0 AND 120000),
    db_ms         INTEGER NOT NULL DEFAULT 0 CHECK (db_ms BETWEEN 0 AND 1000000),
    server_ms     INTEGER NOT NULL DEFAULT 0 CHECK (server_ms BETWEEN 0 AND 1000000),
    calls_ms      INTEGER NOT NULL DEFAULT 0 CHECK (calls_ms BETWEEN 0 AND 1000000),
    user_hash     TEXT NOT NULL CHECK (user_hash ~ '^[0-9a-f]{16}$'),
    device        TEXT NOT NULL CHECK (device IN ('desktop', 'mobile', 'tablet')),
    browser       TEXT NOT NULL CHECK (browser IN ('Chrome', 'Edge', 'Firefox', 'Safari', 'Opera', 'Other')),
    calls         JSONB NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(calls) = 'array')
);
CREATE INDEX perf_loads_company_at_idx ON perf_loads (company_id, at DESC);
CREATE INDEX perf_loads_route_at_idx ON perf_loads (route, at DESC);
CREATE INDEX perf_loads_at_idx ON perf_loads (at);

ALTER TABLE perf_loads ENABLE ROW LEVEL SECURITY;
ALTER TABLE perf_loads FORCE ROW LEVEL SECURITY;
-- Members write and see their own company's rows; the super admin's console reads every company's; background work
-- (the minute check, retention) works across companies. Nobody but a company's own members writes its rows.
CREATE POLICY company_isolation ON perf_loads
    USING (company_id = app_company_id() OR app_scope() IN ('system', 'platform'))
    WITH CHECK (company_id = app_company_id() OR app_scope() = 'system');

CREATE TABLE perf_pages (
    route       TEXT PRIMARY KEY CHECK (route ~ '^/[a-z0-9/:_-]{0,120}$'),
    name        TEXT CHECK (length(name) BETWEEN 1 AND 80),
    kind        TEXT CHECK (kind IN ('dashboard', 'list', 'detail', 'report', 'form', 'settings', 'other')),
    monitored   BOOLEAN NOT NULL DEFAULT true,
    overrides   JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(overrides) = 'object'),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE perf_company_settings (
    company_id     BIGINT PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE,
    monitored      BOOLEAN NOT NULL DEFAULT true,
    owner_emailed  BOOLEAN NOT NULL DEFAULT false,
    overrides      JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(overrides) = 'object'),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE perf_incidents (
    id              BIGSERIAL PRIMARY KEY,
    company_id      BIGINT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    route           TEXT NOT NULL,
    severity        TEXT NOT NULL CHECK (severity IN ('warning', 'slow', 'critical')),
    status          TEXT NOT NULL DEFAULT 'open'
                    CHECK (status IN ('open', 'investigating', 'resolved', 'closed', 'false_positive')),
    started_at      TIMESTAMPTZ NOT NULL,
    resolved_at     TIMESTAMPTZ,
    p95_ms          INTEGER NOT NULL,          -- the P95 when the incident opened
    peak_p95_ms     INTEGER NOT NULL,
    threshold_ms    INTEGER NOT NULL,          -- the limit of its current severity
    affected_loads  INTEGER NOT NULL DEFAULT 0,
    baseline_ms     INTEGER,                   -- the page's average over the 7 days before it opened
    cause           TEXT,
    assignees       TEXT[] NOT NULL DEFAULT '{}',
    notes           TEXT CHECK (length(notes) <= 4000),
    levels_emailed  TEXT[] NOT NULL DEFAULT '{}',
    escalated_at    TIMESTAMPTZ,
    last_email_at   TIMESTAMPTZ,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX perf_incidents_started_idx ON perf_incidents (started_at DESC);
-- At most one incident in progress per company x page.
CREATE UNIQUE INDEX perf_incidents_active_idx ON perf_incidents (company_id, route)
    WHERE status IN ('open', 'investigating');

CREATE TABLE perf_alerts (
    id           BIGSERIAL PRIMARY KEY,
    incident_id  BIGINT REFERENCES perf_incidents(id) ON DELETE CASCADE,
    company_id   BIGINT REFERENCES companies(id) ON DELETE CASCADE,
    route        TEXT,
    kind         TEXT NOT NULL CHECK (kind IN ('warning', 'slow', 'critical', 'escalation', 'recovery', 'test')),
    delivery     TEXT NOT NULL CHECK (delivery IN ('sent', 'failed', 'skipped', 'suppressed')),
    recipients   TEXT[] NOT NULL DEFAULT '{}',
    subject      TEXT NOT NULL,
    error        TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX perf_alerts_created_idx ON perf_alerts (created_at DESC);

CREATE TABLE perf_monitor_state (
    company_id      BIGINT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    route           TEXT NOT NULL,
    minute          TIMESTAMPTZ NOT NULL,      -- the last minute evaluated
    over_critical   INTEGER NOT NULL DEFAULT 0,
    over_slow       INTEGER NOT NULL DEFAULT 0,
    over_warning    INTEGER NOT NULL DEFAULT 0,
    under           INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (company_id, route)
);

CREATE TABLE perf_restarts (
    id    BIGSERIAL PRIMARY KEY,
    at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX perf_restarts_at_idx ON perf_restarts (at);
