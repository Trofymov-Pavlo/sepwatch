-- migrate:up
CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE state_vectors (
    t timestamptz NOT NULL,
    run_id uuid NOT NULL,
    batch_t timestamptz NOT NULL,
    icao24 text NOT NULL,
    callsign text,
    lat double precision NOT NULL,
    lon double precision NOT NULL,
    baro_alt_m double precision,
    geo_alt_m double precision,
    gs_ms double precision,
    track_deg double precision,
    vrate_ms double precision,
    on_ground boolean NOT NULL,
    squawk text,
    last_contact timestamptz
);
SELECT create_hypertable('state_vectors', 't', chunk_time_interval => INTERVAL '1 day');
CREATE INDEX ON state_vectors (icao24, t DESC);
ALTER TABLE state_vectors SET (
    timescaledb.compress,
    timescaledb.compress_segmentby = 'icao24',
    timescaledb.compress_orderby = 't DESC'
);
SELECT add_compression_policy('state_vectors', INTERVAL '7 days');
SELECT add_retention_policy('state_vectors', INTERVAL '90 days');

CREATE TABLE tracks (
    run_id uuid NOT NULL,
    icao24 text NOT NULL,
    first_seen timestamptz NOT NULL,
    last_seen timestamptz NOT NULL,
    callsign text,
    phase text NOT NULL,
    PRIMARY KEY (run_id, icao24, first_seen)
);

CREATE TABLE alerts (
    run_id uuid NOT NULL,
    alert_id bigint NOT NULL,
    a text NOT NULL,
    b text NOT NULL,
    first_seen timestamptz NOT NULL,
    last_seen timestamptz NOT NULL,
    status text NOT NULL,
    max_level text NOT NULL,
    outcome text,
    predictor text NOT NULL,
    PRIMARY KEY (run_id, alert_id)
);
CREATE TABLE alert_events (
    t timestamptz NOT NULL,
    run_id uuid NOT NULL,
    alert_id bigint NOT NULL,
    payload jsonb NOT NULL,
    FOREIGN KEY (run_id, alert_id) REFERENCES alerts (run_id, alert_id)
);
SELECT create_hypertable('alert_events', 't', chunk_time_interval => INTERVAL '1 day');
CREATE INDEX ON alert_events (run_id, alert_id, t DESC);
ALTER TABLE alert_events SET (
    timescaledb.compress,
    timescaledb.compress_segmentby = 'run_id',
    timescaledb.compress_orderby = 't DESC'
);
SELECT add_compression_policy('alert_events', INTERVAL '7 days');
SELECT add_retention_policy('alert_events', INTERVAL '90 days');

CREATE TABLE model_runs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    trained_at timestamptz NOT NULL DEFAULT now(),
    model text NOT NULL,
    metrics jsonb NOT NULL,
    artifact_path text NOT NULL
);

GRANT USAGE ON SCHEMA public TO sepwatch_writer;
GRANT INSERT, SELECT ON state_vectors, alert_events TO sepwatch_writer;
GRANT SELECT, INSERT, UPDATE ON tracks, alerts TO sepwatch_writer;

-- migrate:down
DROP TABLE model_runs, alert_events, alerts, tracks, state_vectors;
