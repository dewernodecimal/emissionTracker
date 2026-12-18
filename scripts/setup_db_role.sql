-- Least-Privilege PostgreSQL Role & Database Setup
-- Run once as a PostgreSQL admin (or mounted into /docker-entrypoint-initdb.d/ in Docker):
--   psql -U postgres -f scripts/setup_db_role.sql

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'carbon_app') THEN
        CREATE ROLE carbon_app WITH LOGIN PASSWORD 'CHANGE_ME_STRONG_DB_PASSWORD'
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
    END IF;
END $$;

SELECT 'CREATE DATABASE carbon_tracker OWNER carbon_app'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'carbon_tracker')\gexec

SELECT 'CREATE DATABASE carbon_tracker_test OWNER carbon_app'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'carbon_tracker_test')\gexec

\connect carbon_tracker
GRANT USAGE, CREATE ON SCHEMA public TO carbon_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO carbon_app;
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO carbon_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO carbon_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO carbon_app;

\connect carbon_tracker_test
GRANT USAGE, CREATE ON SCHEMA public TO carbon_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO carbon_app;
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO carbon_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO carbon_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO carbon_app;
