-- Inspect policies as the migration owner, independently of the application's privileges.
DO $$
DECLARE
    tab text;
BEGIN
    FOREACH tab IN ARRAY ARRAY['state_vectors', 'alert_events'] LOOP
        IF (SELECT count(DISTINCT proc_name)
            FROM timescaledb_information.jobs
            WHERE hypertable_schema = 'public' AND hypertable_name = tab
              AND proc_name IN ('policy_compression', 'policy_retention')) <> 2 THEN
            RAISE EXCEPTION 'Missing storage policy for %', tab;
        END IF;
    END LOOP;
    IF (SELECT count(*) FROM schema_migrations WHERE version = '202612180001') <> 1 THEN
        RAISE EXCEPTION 'Expected the storage migration exactly once';
    END IF;
END $$;
