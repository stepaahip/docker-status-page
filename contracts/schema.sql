-- Generated from collector/app/db.py, do not edit: see README.md

CREATE TABLE app_status (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,      -- JSON
    updated_at  TEXT NOT NULL
);

CREATE TABLE containers (
    id               TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    image            TEXT,
    status           TEXT,
    created_at       TEXT,
    started_at       TEXT,
    labels           TEXT NOT NULL,   -- JSON object
    networks         TEXT NOT NULL,   -- JSON array
    is_compose       INTEGER NOT NULL,
    compose_project  TEXT,
    compose_service  TEXT,
    cpu_percent      REAL,            -- NULL = unavailable, not 0
    mem_usage_bytes  INTEGER,
    mem_limit_bytes  INTEGER,
    mem_percent      REAL,
    last_seen_at     TEXT NOT NULL,   -- ISO 8601 UTC
    mounts              TEXT NOT NULL DEFAULT '[]',  -- JSON array
    size_rw_bytes       INTEGER,
    size_root_fs_bytes  INTEGER,
    health          TEXT,
    exit_code       INTEGER,
    finished_at     TEXT,
    restart_count   INTEGER NOT NULL DEFAULT 0,
    oom_killed      INTEGER NOT NULL DEFAULT 0,
    ports           TEXT NOT NULL DEFAULT '[]',  -- JSON array
    image_id        TEXT,            -- "sha256:...", links to images.id
    health_log      TEXT NOT NULL DEFAULT '[]',  -- JSON array, last healthcheck results
    health_failing_streak INTEGER NOT NULL DEFAULT 0,
    net_rx_bytes      INTEGER,        -- totals since start; NULL = unknown
    net_tx_bytes      INTEGER,
    block_read_bytes  INTEGER,
    block_write_bytes INTEGER,
    pids              INTEGER,
    pids_limit        INTEGER         -- NULL = no limit
);

CREATE TABLE events (
    id               INTEGER PRIMARY KEY,
    time_nano        INTEGER NOT NULL,  -- Docker's timeNano
    time             TEXT NOT NULL,     -- ISO 8601 UTC
    container_id     TEXT NOT NULL,
    container_name   TEXT,
    image            TEXT,
    compose_project  TEXT,
    action           TEXT NOT NULL,     -- create, start, die, oom, kill, restart, health_status, destroy
    exit_code        INTEGER,           -- die
    signal           TEXT,              -- kill
    health           TEXT,              -- health_status
    -- The stream is resumed from the last stored event, which arrives again: ignore it
    UNIQUE (time_nano, container_id, action)
);

CREATE TABLE host_usage (
    key          TEXT PRIMARY KEY,
    value        INTEGER,
    measured_at  TEXT NOT NULL
);

CREATE TABLE images (
    id            TEXT PRIMARY KEY,  -- "sha256:..."
    tags          TEXT NOT NULL,     -- JSON array, empty = dangling
    digests       TEXT NOT NULL,     -- JSON array
    created_at    TEXT,
    size_bytes    INTEGER,
    labels        TEXT NOT NULL,     -- JSON object
    architecture  TEXT,
    os            TEXT,
    last_seen_at  TEXT NOT NULL,
    command       TEXT,              -- ENTRYPOINT + CMD; NULL = not inspected yet
    working_dir   TEXT
);

CREATE TABLE metrics_history (
    container_id       TEXT NOT NULL,
    time_ms            INTEGER NOT NULL,  -- start of the pass, Unix time in milliseconds
    running            INTEGER NOT NULL,  -- 0 = stopped: the charts show 0, not "unknown"
    started_at         TEXT,
    cpu_percent        REAL,              -- NULL = unknown
    mem_usage_bytes    INTEGER,
    net_rx_bytes       INTEGER,
    net_tx_bytes       INTEGER,
    block_read_bytes   INTEGER,
    block_write_bytes  INTEGER,
    pids               INTEGER,
    PRIMARY KEY (container_id, time_ms)
) WITHOUT ROWID
;

CREATE TABLE networks (
    id               TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    driver           TEXT,
    scope            TEXT,
    created_at       TEXT,
    internal         INTEGER NOT NULL,
    attachable       INTEGER NOT NULL,
    ingress          INTEGER NOT NULL,
    enable_ipv4      INTEGER NOT NULL,
    enable_ipv6      INTEGER NOT NULL,
    ipam_driver      TEXT,
    subnets          TEXT NOT NULL,     -- JSON array of subnet objects
    options          TEXT NOT NULL,     -- JSON object, secrets masked
    labels           TEXT NOT NULL,     -- JSON object
    containers       TEXT NOT NULL,     -- JSON array: endpoints of running containers
    compose_project  TEXT,
    last_seen_at     TEXT NOT NULL
);

CREATE TABLE ui_settings (
    key         TEXT PRIMARY KEY,   -- environment variable name, e.g. COLLECTOR_INTERVAL_SECONDS
    value       TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE volumes (
    name             TEXT PRIMARY KEY,
    driver           TEXT,
    scope            TEXT,
    created_at       TEXT,
    labels           TEXT NOT NULL,     -- JSON object
    options          TEXT NOT NULL,     -- JSON object, secrets masked
    anonymous        INTEGER NOT NULL,
    compose_project  TEXT,
    last_seen_at     TEXT NOT NULL,
    size_bytes       INTEGER,           -- from `docker system df`, NULL = not measured
    size_measured_at TEXT
);

CREATE INDEX events_by_container ON events (container_id, time_nano);

CREATE INDEX events_by_time ON events (time_nano);

CREATE INDEX metrics_history_by_time ON metrics_history (time_ms);
